"""Private Home Remote notification outbox. No network without explicit sender."""
import argparse
import base64
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import stat
import socket
import time
import uuid
from urllib.parse import urlsplit

NOTIFICATION_API_VERSION = 1
KINDS = frozenset(("action_success", "action_failure", "action_unknown", "health", "test"))
MODES = frozenset(("all", "action-failures"))
URLS = frozenset(("/?view=activity", "/?view=settings"))
PUSH_HOSTS = frozenset(("fcm.googleapis.com", "updates.push.services.mozilla.com",
                        "web.push.apple.com"))
MAX_DEVICES = 16
MAX_EVENTS = 4096
MAX_ATTEMPTS = 4
EVENT_TTL = 3600
PROVIDER_TTL = 300
DEDUP_TTL = 7 * 86400
LEASE = 120


def validate_endpoint(endpoint):
    if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048 or any(
        ord(c) < 33 or ord(c) > 126 or c == "\\" for c in endpoint
    ):
        raise ValueError("Invalid push endpoint")
    try:
        p = urlsplit(endpoint)
        host = p.hostname
        valid = (p.scheme == "https" and host in PUSH_HOSTS and
                 p.netloc in (host, host + ":443") and p.path.startswith("/") and
                 p.path != "/" and not p.fragment and p.username is None and
                 p.password is None and p.port in (None, 443))
    except (TypeError, ValueError):
        valid = False
    if not valid:
        raise ValueError("Invalid push endpoint")
    return endpoint


def _key(value, size):
    if not isinstance(value, str) or len(value) != (size * 8 + 5) // 6 or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError("Invalid subscription key")
    try:
        b = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError:
        raise ValueError("Invalid subscription key") from None
    if len(b) != size or base64.urlsafe_b64encode(b).decode().rstrip("=") != value:
        raise ValueError("Invalid subscription key")
    if size == 65 and b[0] != 4:
        raise ValueError("Invalid subscription key")
    return value


def _text(value, limit):
    if not isinstance(value, str) or not 0 < len(value) <= limit or any(
        ord(c) < 32 or ord(c) == 127 or ord(c) in range(0x202a, 0x202f) for c in value
    ):
        raise ValueError("Invalid notification text")
    return value


class NotificationStore:
    def __init__(self, path, clock=time.time, *, timeout=2.0):
        self.path = os.fspath(path)
        self.clock = clock
        if type(timeout) not in (int, float) or not 0 <= timeout <= 2:
            raise ValueError("Invalid notification database timeout")
        self.timeout = timeout
        # Create only a regular, owner-private DB in independently protected directory.
        # No production path inferred. Tests may use a shared in-memory connection.
        self._mem = sqlite3.connect(":memory:") if self.path == ":memory:" else None
        if self._mem is None:
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            try:
                s = os.fstat(fd)
                d = os.stat(os.path.dirname(os.path.abspath(self.path)))
                if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or
                    s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600 or
                    d.st_uid != os.getuid() or d.st_mode & 0o077):
                    raise PermissionError("Notification DB is not private")
            finally:
                os.close(fd)
        with self._db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id TEXT PRIMARY KEY, endpoint TEXT NOT NULL UNIQUE,
                    p256dh TEXT NOT NULL, auth TEXT NOT NULL,
                    enabled INTEGER NOT NULL, mode TEXT NOT NULL,
                    health INTEGER NOT NULL, generation INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_key TEXT PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL,
                    created INTEGER NOT NULL, target_id TEXT
                );
                CREATE TABLE IF NOT EXISTS deliveries (
                    event_key TEXT NOT NULL REFERENCES events(event_key) ON DELETE CASCADE,
                    sub_id TEXT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
                    generation INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL,
                    claim TEXT, PRIMARY KEY(event_key,sub_id)
                );
                CREATE INDEX IF NOT EXISTS delivery_due ON deliveries(state,due);
            """)

    @contextlib.contextmanager
    def _db(self):
        c = self._mem or sqlite3.connect(self.path, timeout=self.timeout)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            if self._mem is None:
                c.close()

    @staticmethod
    def _prefs(mode, health):
        if not isinstance(mode,str) or mode not in MODES or type(health) is not bool:
            raise ValueError("Invalid notification preferences")

    def subscribe(self, endpoint, p256dh, auth, mode="all", health=False):
        validate_endpoint(endpoint)
        _key(p256dh, 65)
        _key(auth, 16)
        self._prefs(mode, health)
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            old = c.execute("SELECT * FROM subscriptions WHERE endpoint=?", (endpoint,)).fetchone()
            if old:
                sid = old["id"]
                if (old["p256dh"],old["auth"],old["enabled"],old["mode"],old["health"]) == (
                    p256dh,auth,1,mode,int(health)):
                    return sid
                c.execute("UPDATE subscriptions SET p256dh=?,auth=?,enabled=1,mode=?,health=?,"
                          "generation=generation+1 WHERE id=?", (p256dh,auth,mode,int(health),sid))
                c.execute("UPDATE deliveries SET state='cancelled',claim=NULL WHERE sub_id=? AND "
                          "state IN ('pending','sending')", (sid,))
                return sid
            if c.execute("SELECT COUNT(*) FROM subscriptions").fetchone()[0] >= MAX_DEVICES:
                raise ValueError("Notification device limit reached")
            sid = uuid.uuid4().hex
            c.execute("INSERT INTO subscriptions(id,endpoint,p256dh,auth,enabled,mode,health)"
                      " VALUES (?,?,?,?,1,?,?)", (sid,endpoint,p256dh,auth,mode,int(health)))
            return sid

    def get_subscription(self, sid):
        with self._db() as c:
            row = c.execute("SELECT id,enabled,mode,health FROM subscriptions WHERE id=?", (sid,)).fetchone()
            return dict(row) if row else None

    def _change(self, sid, fields, values):
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            result = c.execute("UPDATE subscriptions SET " + fields +
                               ",generation=generation+1 WHERE id=?", (*values,sid))
            if result.rowcount:
                c.execute("UPDATE deliveries SET state='cancelled',claim=NULL WHERE sub_id=? AND "
                          "state IN ('pending','sending')", (sid,))
            return bool(result.rowcount)

    def set_enabled(self, sid, enabled):
        if type(enabled) is not bool:
            raise ValueError("Invalid notification preference")
        return self._change(sid,"enabled=?", (int(enabled),))

    def set_preferences(self, sid, mode, health):
        self._prefs(mode, health)
        return self._change(sid,"mode=?,health=?", (mode,int(health)))

    def unsubscribe(self, sid):
        with self._db() as c:
            return bool(c.execute("DELETE FROM subscriptions WHERE id=?", (sid,)).rowcount)

    def enqueue(self, event_key, kind, title, body, url="/?view=activity", target_id=None):
        if not isinstance(event_key,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}",event_key):
            raise ValueError("Invalid notification event")
        if kind not in KINDS or url not in URLS or (kind=="test") != (target_id is not None):
            raise ValueError("Invalid notification event")
        if target_id is not None and not re.fullmatch(r"[a-f0-9]{32}",target_id):
            raise ValueError("Invalid notification device")
        tag=hashlib.sha256(event_key.encode()).hexdigest()[:32]
        payload=json.dumps({"title":_text(title,80),"body":_text(body,240),"url":url,"tag":tag},
                           ensure_ascii=True,separators=(",",":"))
        if len(payload)>1900:
            raise ValueError("Notification payload too large")
        now=int(self.clock())
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM events WHERE created<?",(now-DEDUP_TTL,))
            old=c.execute("SELECT kind,payload,target_id FROM events WHERE event_key=?",(event_key,)).fetchone()
            if old:
                if tuple(old)!=(kind,payload,target_id):
                    raise ValueError("Conflicting notification event")
                return 0
            if c.execute("SELECT COUNT(*) FROM events").fetchone()[0]>=MAX_EVENTS:
                raise ValueError("Notification event limit reached")
            c.execute("INSERT INTO events VALUES(?,?,?,?,?)",(event_key,kind,payload,now,target_id))
            return c.execute("""
                INSERT INTO deliveries(event_key,sub_id,generation,due)
                SELECT ?,id,generation,? FROM subscriptions
                WHERE enabled=1 AND (
                    (?='test' AND id=?) OR
                    (?='health' AND health=1) OR
                    (?='action_success' AND mode='all') OR
                    (? IN ('action_failure','action_unknown'))
                )
            """,(event_key,now,kind,target_id,kind,kind,kind)).rowcount

    def _claim(self):
        now=int(self.clock())
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE deliveries SET state='expired',claim=NULL WHERE state IN ('pending','sending') "
                      "AND event_key IN (SELECT event_key FROM events WHERE created<?)",(now-EVENT_TTL+PROVIDER_TTL,))
            c.execute("UPDATE deliveries SET state='unknown',claim=NULL WHERE state='sending' "
                      "AND due<=?",(now,))
            # Ambiguous in-flight delivery is terminal unknown, not replayed on process crash.
            row=c.execute("""
                SELECT d.event_key,d.sub_id,d.generation,d.attempts,s.endpoint,s.p256dh,s.auth,e.payload
                FROM deliveries d JOIN subscriptions s ON s.id=d.sub_id JOIN events e ON e.event_key=d.event_key
                WHERE d.state='pending' AND d.due<=? AND s.enabled=1 AND s.generation=d.generation
                ORDER BY d.due,d.event_key,d.sub_id LIMIT 1
            """,(now,)).fetchone()
            if row is None:
                return None
            data=dict(row)
            token=uuid.uuid4().hex
            c.execute("UPDATE deliveries SET state='sending',attempts=attempts+1,due=?,claim=? "
                      "WHERE event_key=? AND sub_id=?",(now+LEASE,token,data["event_key"],data["sub_id"]))
            data["claim"]=token
            return data

    def _finish(self, item, status):
        now=int(self.clock())
        with self._db() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT state,attempts FROM deliveries WHERE event_key=? AND sub_id=? AND claim=?",
                          (item["event_key"],item["sub_id"],item["claim"])).fetchone()
            if not row or row["state"]!="sending":
                return
            if status in (404,410):
                # Definitively expired endpoint. Remove its subscription to free device capacity;
                # related deliveries cascade, but event deduplication records remain.
                c.execute("DELETE FROM subscriptions WHERE id=? AND generation=?",
                          (item["sub_id"],item["generation"]))
                return
            elif type(status) is int and 200<=status<300:
                state="sent"
            elif status == 429 and row["attempts"]<MAX_ATTEMPTS:
                state="pending"
            elif status is None or status in (502,503,504):
                state="unknown"
            else:
                state="failed"
            delay=30*2**(row["attempts"]-1) if state=="pending" else 0
            c.execute("UPDATE deliveries SET state=?,due=?,claim=NULL WHERE event_key=? AND sub_id=? AND claim=?",
                      (state,now+delay,item["event_key"],item["sub_id"],item["claim"]))

    def run_once(self, sender, limit=8):
        if type(limit) is not int or not 1<=limit<=16:
            raise ValueError("Invalid delivery limit")
        n=0
        for _ in range(limit):
            item=self._claim()
            if item is None:
                break
            try:
                # Revalidate every destination before sending; no action information in errors.
                validate_endpoint(item["endpoint"])
                _key(item["p256dh"],65)
                _key(item["auth"],16)
                with self._db() as c:
                    current=c.execute("SELECT 1 FROM subscriptions s JOIN deliveries d ON s.id=d.sub_id "
                                      "WHERE s.id=? AND s.enabled=1 AND s.generation=? AND d.claim=?",
                                      (item["sub_id"],item["generation"],item["claim"])).fetchone()
                if not current:
                    continue
                status=sender({"endpoint":item["endpoint"],"keys":{"p256dh":item["p256dh"],
                               "auth":item["auth"]}},item["payload"])
            except Exception:
                status=None
            self._finish(item,status)
            n+=1
        return n


def webpush_sender(vapid_key, vapid_subject):
    """Optional dependency. A new, constrained session per independent attempted send."""
    import requests
    from pywebpush import webpush, WebPushException
    # Validate external PEM file's owner/mode; never include contents in exceptions.
    fd=os.open(vapid_key,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        s=os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1:
            raise PermissionError("VAPID key is not private")
    finally:
        os.close(fd)
    if not isinstance(vapid_subject,str) or not re.fullmatch(r"mailto:[^@\s]+@[^@\s]+",vapid_subject):
        raise ValueError("Invalid VAPID subject")

    class NoRedirectSession(requests.Session):
        def request(self, method, url, **kwargs):
            validate_endpoint(url)
            host=urlsplit(url).hostname
            addresses=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
            if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
                raise ValueError("Push provider address is not public")
            kwargs.update(allow_redirects=False,timeout=(5,8),verify=True,proxies={})
            return super().request(method,url,**kwargs)

    def send(subscription,payload):
        try:
            with NoRedirectSession() as session:
                session.trust_env=False
                response=webpush(subscription_info=subscription,data=payload,
                                 vapid_private_key=vapid_key,
                                 vapid_claims={"sub":vapid_subject},ttl=PROVIDER_TTL,
                                 requests_session=session,timeout=8)
            return response.status_code
        except WebPushException as exc:
            return exc.response.status_code if exc.response is not None else None
        except Exception:
            return None
    return send


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",required=True)
    p.add_argument("--vapid-key",required=True)
    p.add_argument("--vapid-subject",required=True)
    args=p.parse_args()
    try:
        sender=webpush_sender(args.vapid_key,args.vapid_subject)
        NotificationStore(args.db).run_once(sender)
    except Exception:
        # Never print vendor URLs, encrypted payload or SQLite rows.
        print("Notification sender unavailable",flush=True)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
