"""Private, single-owner CafeLauncher Home Remote dashboard for Tailscale Serve."""
import hashlib
import hmac
import http.client
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ACTIONS = {
    "open-steam": "Open Steam", "open-nvidia": "Open NVIDIA Control Panel",
    "open-cafe": "Open Cafe", "detect-pc": "Detect PC",
}
RESULTS = {"launch_requested", "detected", "not_found", "failed", "not_ready",
           "detected_steam", "detected_no_steam", "blocked_cs2"}


# These names mirror validation.PROFILE_CFG_FILES. This dashboard is
# deployed as a standalone module without the public API's imports.
PLAY_PROFILES = ("FabMode", "ArliMode", "BrileMode", "ArmlMode", "OliMode", "Provmode")
PLAY_ACTIONS = {
    "apply-profile": "Apply profile",
    "apply-graphics": "Apply game graphics",
    "play-exec": "Play + Exec",
    "do-all": "Do All",
    "logfc": "logFc",
    "rdyrepeek": "rdyrepeek",
}
PLAY_RESULTS = {"completed", "partial", "skipped", "interrupted", "blocked_cs2", "not_ready", "failed"}
DO_ALL_REASONS = {
    "faceit_setup": "Set up the FACEIT account in Cafe on Windows, then retry.",
    "faceit_website_unverified": "Cafe could not verify the FACEIT website session. Finish signing in on Windows, then retry.",
    "faceit_wrong_account": "The FACEIT website is signed into a different account. Switch to the configured account on Windows, then retry.",
    "faceit_ac_unverified": "Cafe could not verify FACEIT Anti-Cheat. Open the client on Windows and confirm it is using the FACEIT account configured for this profile, then retry.",
    "faceit_ac_not_connected": "FACEIT Anti-Cheat was not connected. Connect it on Windows, then retry.",
    "faceit_manual_timeout": "Cafe stopped waiting for manual FACEIT sign-in. Finish signing in on Windows, then retry.",
}
PLAY_ENABLED = PLAY_ACTIONS.keys()
DO_ALL_REQUIRED = {"logfc", "apply-profile", "apply-graphics", "play-exec"}
DO_ALL_STAGES = ("Checking Steam", "Verifying FACEIT session", "Applying profile", "Applying game graphics", "Starting CS2")
V2_ACTIONS = ACTIONS.keys() | PLAY_ACTIONS.keys()
PLAY_JOB_ID = re.compile(r"[A-Za-z0-9_-]{43}")
PLAY_CLAIM_TTL = {"logfc": 240, "do-all": 390}


def published_profile_revision(profile):
    if not isinstance(profile, str) or profile not in PLAY_PROFILES:
        raise ValueError("Choose an available CafeLauncher profile.")
    # Fixed, same-host public API endpoint. No caller-supplied host/path,
    # environment proxy, redirects, or user's credentials.
    con = http.client.HTTPConnection("127.0.0.1", 8090, timeout=1.5)
    try:
        con.request("GET", f"/v1/profiles/{profile}/bundle")
        with con.getresponse() as response:
            headers = response.headers.get_all("X-Profile-Revision", [])
            if (response.status != 200 or len(headers) != 1
                    or not re.fullmatch(r"[1-9][0-9]{0,18}", headers[0])):
                raise ValueError("Published profile revision is unavailable.")
            return int(headers[0])
    except (OSError, http.client.HTTPException):
        raise ValueError("Published profile revision is unavailable.") from None
    finally:
        con.close()


WAITING_FOR_CHECKIN = "Waiting for PC check-in"
WAKE_CHECKING = "Power-on sent; checking Tailscale reachability"
WAKE_REACHABLE = "PC reachable over Tailscale; Cafe not ready"
WAKE_UNCONFIRMED = "Power-on sent; PC reachability not confirmed"
WAKE_STATUSES = {WAITING_FOR_CHECKIN, WAKE_CHECKING, WAKE_REACHABLE, WAKE_UNCONFIRMED}


def parse_probe_peer(value):
    if not value:
        return None
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise ValueError("Set a literal Windows Tailscale IPv4 in CAFE_HOME_WINDOWS_TAILSCALE_IP.") from None
    if address not in ipaddress.IPv4Network("100.64.0.0/10"):
        raise ValueError("Windows Tailscale IPv4 must be within 100.64.0.0/10.")
    return str(address)


def ping_tailscale(peer):
    try:
        result = subprocess.run(
            ["/usr/bin/tailscale", "ping", "--tsmp", "--c", "1", "--timeout", "2s",
             "--until-direct=false", peer],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # The CLI may exit zero for a local address without a peer reply.
    reply = rf"^pong from .* \({re.escape(peer)}(?:, [0-9]+)?\) via "
    return result.returncode == 0 and re.search(reply, result.stdout, re.MULTILINE) is not None


class WakeConfirmation:
    """One bounded, cancellable wake check; no network or SQLite work on the request thread."""

    def __init__(self, peer, ping=ping_tailscale, *, window=90, interval=3):
        self.peer = parse_probe_peer(peer)
        if self.peer is None:
            raise ValueError("A private peer address is required for wake confirmation.")
        self.ping = ping
        self.window = window
        self.interval = interval
        self._lock = threading.Lock()
        self._cancel = None
        self._state = "idle"

    @property
    def state(self):
        with self._lock:
            return self._state

    def start(self):
        with self._lock:
            if self._state == "checking":
                return
            cancel = threading.Event()
            self._cancel = cancel
            self._state = "checking"
        worker = threading.Thread(target=self._probe, args=(cancel,), daemon=True, name="home-wake-check")
        try:
            worker.start()
        except RuntimeError:
            self._finish(cancel, "unconfirmed")

    def cancel(self, report=None):
        with self._lock:
            if report is not None:
                report(self._state)
            if self._cancel is not None:
                self._cancel.set()
            self._cancel = None
            self._state = "idle"

    def _finish(self, cancel, state):
        with self._lock:
            # A heartbeat, revocation, or newer wake invalidates old results.
            if self._cancel is cancel:
                self._cancel = None
                self._state = state

    def _probe(self, cancel):
        deadline = time.monotonic() + self.window
        while not cancel.is_set() and time.monotonic() < deadline:
            if self.ping(self.peer):
                self._finish(cancel, "reachable")
                return
            cancel.wait(min(self.interval, max(0, deadline - time.monotonic())))
        self._finish(cancel, "unconfirmed")


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def send_wake(mac, broadcast):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(b"\xff" * 6 + mac * 16, (broadcast, 9))


class Remote:
    def __init__(self, db, wake, clock=time.time, confirmation=None, revision_source=published_profile_revision):
        self.db = sqlite3.connect(db)
        self.wake = wake
        self.clock = clock
        self.confirmation = confirmation
        self.revision_source = revision_source
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS device (
            id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL,
            deadline REAL NOT NULL, seen REAL, ready INTEGER NOT NULL DEFAULT 0,
            enrolled INTEGER NOT NULL DEFAULT 0, allowed TEXT NOT NULL DEFAULT '[]');
          CREATE TABLE IF NOT EXISTS job (
            id TEXT PRIMARY KEY, action TEXT NOT NULL, made REAL NOT NULL,
            state TEXT NOT NULL, expires REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS job_play (
            id TEXT PRIMARY KEY, profile TEXT, revision INTEGER);
          CREATE TABLE IF NOT EXISTS job_do_all (
            id TEXT PRIMARY KEY, stage INTEGER NOT NULL DEFAULT 0,
            cancel INTEGER NOT NULL DEFAULT 0);
          CREATE TABLE IF NOT EXISTS job_do_all_reason (
            id TEXT PRIMARY KEY, reason TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS device_play (
            id INTEGER PRIMARY KEY CHECK(id=1), allowed TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS event (key TEXT PRIMARY KEY, value REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS used_form (id TEXT PRIMARY KEY, used REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS wake_check (
            id INTEGER PRIMARY KEY CHECK(id=1),
            requested_at REAL NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('checking','reachable','unconfirmed','not_configured')));
        """)
        # A previous process may have handed work to an agent. Never replay it.
        with self.db:
            self.db.execute("UPDATE job SET state='interrupted' WHERE state IN ('queued','claimed')")
            self.db.execute("UPDATE device SET ready=0")
            self.db.execute("DELETE FROM device_play")
            # A process restart cannot resume an in-memory probe.
            self.db.execute("UPDATE wake_check SET status='unconfirmed' WHERE status='checking'")

    def cleanup(self):
        now = self.clock()
        with self.db:
            self.db.execute("UPDATE job SET state='expired' WHERE state='queued' AND expires<=?", (now,))
            self.db.execute("UPDATE job SET state='unknown_result' WHERE state='claimed' AND expires<=?", (now,))
            self.db.execute("DELETE FROM job WHERE id NOT IN (SELECT id FROM job ORDER BY made DESC LIMIT 30)")
            self.db.execute("DELETE FROM job_play WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all WHERE id NOT IN (SELECT id FROM job)")
            self.db.execute("DELETE FROM job_do_all_reason WHERE id NOT IN (SELECT id FROM job)")

    def once(self, key):
        if not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", key):
            raise ValueError("Invalid form identifier.")
        with self.db:
            self.db.execute("DELETE FROM used_form WHERE used<?", (self.clock() - 86400,))
            if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)",
                                   (key, self.clock())).rowcount:
                raise ValueError("This form has already been used. Refresh the dashboard.")

    def pair(self):
        token = secrets.token_urlsafe(32)
        self.revoke()
        with self.db:
            self.db.execute("INSERT INTO device(id,digest,deadline) VALUES(1,?,?)",
                            (fingerprint(token), self.clock() + 600))
        return token

    def revoke(self):
        if self.confirmation:
            self.confirmation.cancel()
        with self.db:
            self.db.execute("DELETE FROM device")
            self.db.execute("DELETE FROM device_play")
            self.db.execute("DELETE FROM event WHERE key='wake'")
            self.db.execute("DELETE FROM wake_check")
            self.db.execute("UPDATE job SET state='canceled' WHERE state='queued'")
            self.db.execute("UPDATE job SET state='unknown_result' WHERE state='claimed'")

    def device(self):
        return self.db.execute("SELECT digest,deadline,seen,ready,enrolled,allowed FROM device").fetchone()

    def authorized(self, token, enrollment=False):
        device = self.device()
        return bool(device and bool(device[4]) != enrollment and device[1] > self.clock() and
                    re.fullmatch(r"[A-Za-z0-9_-]{43}", token) and
                    hmac.compare_digest(device[0], fingerprint(token)))

    def enroll(self):
        token = secrets.token_urlsafe(32)
        with self.db:
            self.db.execute("UPDATE device SET digest=?, deadline=?, enrolled=1 WHERE id=1 AND enrolled=0",
                            (fingerprint(token), self.clock() + 90 * 86400))
        return token

    def allowed_actions(self):
        device = self.device()
        return json.loads(device[5]) if device else []

    def allowed_play(self):
        row = self.db.execute("SELECT allowed FROM device_play WHERE id=1").fetchone()
        return json.loads(row[0]) if row else None

    def busy(self):
        return bool(self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed') AND expires>?",
                                    (self.clock(),)).fetchone())

    def _record_wake_probe(self, state, ended=False):
        if state == "reachable":
            outcome = "reachable"
        elif state == "unconfirmed" or ended:
            outcome = "unconfirmed"
        else:
            return
        self.db.execute("UPDATE wake_check SET status=? WHERE id=1 AND status='checking'", (outcome,))

    def last_wake(self):
        # Read only the latest summary, associated with the same successful wake.
        # The join also hides stale history if an older version replaced or cleared that event.
        row = self.db.execute(
            "SELECT requested_at, status FROM wake_check "
            "JOIN event ON event.key='wake' AND event.value=wake_check.requested_at WHERE id=1"
        ).fetchone()
        return {"at": int(row[0]), "status": row[1]} if row else None

    def status(self):
        d = self.device()
        now = self.clock()
        if not d or d[1] <= now:
            return "Not paired"
        if d[2] is None:
            return "Waiting for first pairing"
        if now - d[2] <= 15:
            return "Cafe ready" if d[3] else "Agent not ready"
        wake = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
        if not wake or now - wake[0] >= 120 or d[2] >= wake[0]:
            return "Offline or signed out"
        if self.confirmation:
            state = self.confirmation.state
            if state in ("reachable", "unconfirmed"):
                with self.db:
                    self._record_wake_probe(state)
            return {
                "checking": WAKE_CHECKING,
                "reachable": WAKE_REACHABLE,
                "unconfirmed": WAKE_UNCONFIRMED,
            }.get(state, WAITING_FOR_CHECKIN)
        return WAITING_FOR_CHECKIN

    def mark_wake(self):
        d = self.device()
        if not d or d[2] is None or d[1] <= self.clock():
            raise ValueError("Pair the Windows PC before using power-on.")
        status = self.status()
        if status == "Cafe ready":
            raise ValueError("The PC is already ready.")
        if self.busy():
            raise ValueError("Wait for the pending action.")
        if status in (WAKE_CHECKING, WAKE_REACHABLE):
            raise ValueError("Power-on already requested; waiting for the Windows agent.")
        previous = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
        if previous and self.clock() - previous[0] < 20:
            raise ValueError("Power-on already requested; wait before retrying.")
        self.wake()
        requested_at = self.clock()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO event VALUES('wake',?)", (requested_at,))
            self.db.execute(
                "INSERT OR REPLACE INTO wake_check VALUES(1, ?, ?)",
                (requested_at, "checking" if self.confirmation else "not_configured"),
            )
        if self.confirmation:
            self.confirmation.start()

    def queue(self, action, job_id):
        self.cleanup()
        if action not in ACTIONS or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", job_id):
            raise ValueError("Invalid action request.")
        existing = self.db.execute("SELECT action FROM job WHERE id=?", (job_id,)).fetchone()
        if existing:
            if existing[0] != action:
                raise ValueError("Request already used.")
            return
        if self.status() != "Cafe ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        if action not in self.allowed_actions():
            raise ValueError("This action is not enabled on the Windows PC.")
        if self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed')").fetchone():
            raise ValueError("Wait for the pending action.")
        with self.db:
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)",
                            (job_id, action, self.clock(), self.clock() + 12))

    def queue_play(self, action, job_id, profile=None):
        self.cleanup()
        if action not in PLAY_ENABLED or not PLAY_JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid or unavailable Play action.")
        if action == "rdyrepeek":
            if profile is not None:
                raise ValueError("rdyrepeek does not use a profile.")
        elif profile not in PLAY_PROFILES:
            raise ValueError("Choose an available CafeLauncher profile.")
        existing = self.db.execute(
            "SELECT j.action,p.id,p.profile FROM job j LEFT JOIN job_play p ON p.id=j.id WHERE j.id=?",
            (job_id,),
        ).fetchone()
        if existing is not None:
            if existing != (action, job_id, profile):
                raise ValueError("Request already used.")
            return
        if self.status() != "Cafe ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        device = self.device()
        if device is None or device[2] is None or not 0 <= self.clock() - device[2] <= 15:
            raise ValueError("Wait for a fresh Home Agent check-in.")
        allowed = set(self.allowed_play() or ())
        if action not in allowed or (action == "do-all" and not DO_ALL_REQUIRED <= allowed):
            raise ValueError("Update the Home Agent and enable this action in its Windows settings.")
        if self.busy():
            raise ValueError("Wait for the pending action.")
        revision = self.revision_source(profile) if profile is not None else None
        if profile is not None and (type(revision) is not int or not 0 < revision <= (1 << 63) - 1):
            raise ValueError("Published profile revision is unavailable.")
        now = self.clock()
        with self.db:
            self.db.execute("DELETE FROM used_form WHERE used<?", (now - 86400,))
            if not self.db.execute("INSERT OR IGNORE INTO used_form VALUES(?,?)", (job_id, now)).rowcount:
                raise ValueError("This form has already been used. Refresh the dashboard.")
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)", (job_id, action, now, now + 12))
            self.db.execute("INSERT INTO job_play VALUES(?,?,?)", (job_id, profile, revision))
            if action == "do-all":
                self.db.execute("INSERT INTO job_do_all(id) VALUES(?)", (job_id,))

    def poll(self, ready, allowed, *, v2=False):
        self.cleanup()
        with self.db:
            if self.confirmation:
                # Snapshot a completed peer reply before cancellation makes it unavailable.
                self.confirmation.cancel(lambda state: self._record_wake_probe(state, ended=True))
            basic = [action for action in allowed if action in ACTIONS]
            self.db.execute("UPDATE device SET seen=?,ready=?,deadline=?,allowed=? WHERE id=1",
                            (self.clock(), ready, self.clock() + 90 * 86400, json.dumps(basic)))
            if v2:
                play = [action for action in allowed if action in PLAY_ENABLED]
                if "do-all" in play and not DO_ALL_REQUIRED <= set(play):
                    play.remove("do-all")
                self.db.execute("INSERT OR REPLACE INTO device_play VALUES(1,?)", (json.dumps(play),))
            else:
                self.db.execute("DELETE FROM device_play")
            if not ready:
                self.db.execute("UPDATE job SET state='canceled' WHERE state='queued'")
                return None
            job = self.db.execute(
                "SELECT j.id,j.action,p.id,p.profile,p.revision FROM job j LEFT JOIN job_play p ON p.id=j.id "
                "WHERE j.state='queued' LIMIT 1"
            ).fetchone()
            if not job:
                return None
            job_id, action, context_id, profile, revision = job
            advanced = action in PLAY_ACTIONS
            if (action not in allowed
                    or (advanced and (not v2 or context_id is None or action not in PLAY_ENABLED))
                    or (not advanced and action not in ACTIONS)):
                self.db.execute("UPDATE job SET state='canceled' WHERE id=?", (job_id,))
                return None
            lease = PLAY_CLAIM_TTL.get(action, 180) if advanced else 60
            self.db.execute("UPDATE job SET state='claimed',expires=? WHERE id=?",
                            (self.clock() + lease, job_id))
            payload = {"id": job_id, "action": action}
            if v2:
                payload.update(profile=profile, revision=revision)
            return payload

    def do_all_progress(self, job_id, stage):
        if not PLAY_JOB_ID.fullmatch(job_id) or type(stage) is not int or not 0 <= stage < len(DO_ALL_STAGES):
            raise ValueError("Invalid Do All progress.")
        self.cleanup()
        row = self.db.execute(
            "SELECT d.cancel FROM job_do_all d JOIN job j ON j.id=d.id WHERE j.id=? AND j.state='claimed'",
            (job_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Do All job is no longer active.")
        with self.db:
            self.db.execute("UPDATE job_do_all SET stage=MAX(stage,?) WHERE id=?", (stage, job_id))
        return bool(row[0])

    def stop_do_all(self, job_id):
        if not PLAY_JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid Do All job.")
        self.cleanup()
        with self.db:
            self.db.execute("UPDATE job SET state='canceled' WHERE id=? AND action='do-all' AND state='queued'", (job_id,))
            self.db.execute(
                "UPDATE job_do_all SET cancel=1 WHERE id=? AND EXISTS "
                "(SELECT 1 FROM job WHERE id=? AND state='claimed')", (job_id, job_id)
            )

    def active_do_all(self):
        return self.db.execute(
            "SELECT d.id,d.stage,d.cancel FROM job_do_all d JOIN job j ON j.id=d.id "
            "WHERE j.state IN ('queued','claimed') AND j.expires>? LIMIT 1", (self.clock(),),
        ).fetchone()

    def result(self, job_id, result, *, v2=False, reason=None):
        self.cleanup()
        row = self.db.execute("SELECT action FROM job WHERE id=? AND state='claimed'", (job_id,)).fetchone()
        if row is None:
            raise ValueError("Request is no longer active.")
        advanced = row[0] in PLAY_ACTIONS
        if ((advanced and not v2) or result not in (PLAY_RESULTS if advanced else RESULTS)):
            raise ValueError("Invalid result.")
        if reason is not None and (not v2 or row[0] != "do-all" or
                                   not isinstance(reason, str) or reason not in DO_ALL_REASONS):
            raise ValueError("Invalid Do All result reason.")
        with self.db:
            self.db.execute("UPDATE job SET state=? WHERE id=? AND state='claimed'", (result, job_id))
            if reason is not None:
                self.db.execute("INSERT INTO job_do_all_reason VALUES(?, ?)", (job_id, reason))



# Kept in this module so the existing dashboard-only updater stages and rolls
# back the preview together with the owner gate. The prototype remains separate.
PREVIEW_STYLE = """
:root{color-scheme:dark;--bg:#111310;--panel:#1a1d18;--border:#333a30;--ink:#f0f4e9;--muted:#aeb6a6;--accent:#c9f47d;font:16px system-ui,sans-serif}
*{box-sizing:border-box}body{background:var(--bg);color:var(--ink);margin:0}a{color:var(--accent);text-underline-offset:.2em}
.shell{max-width:1500px;min-height:100vh;margin:auto;display:grid;grid-template-columns:190px minmax(0,1fr) 275px;gap:24px;padding:24px}
.sidebar,.rail{position:sticky;top:24px;align-self:start;min-width:0}.sidebar{display:grid;gap:12px}.sidebar strong{font-size:20px}
main{min-width:0}h1,h2,p,dl,dd{margin:0}h1{font-size:clamp(29px,4vw,42px);letter-spacing:-.04em;margin:13px 0 4px}h2{font-size:18px}
.muted,dt{color:var(--muted);font-size:13px}.eyebrow{font-size:11px;font-weight:750;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}time{white-space:nowrap}
.top,.links{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.links{justify-content:flex-start}
.links a,.sidebar a,.mobile-nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 10px;border:1px solid var(--border);border-radius:10px}
a[aria-current="page"]{background:#283223}.hero,.card{padding:17px;border:1px solid var(--border);border-radius:18px;background:var(--panel);min-width:0}
.hero{background:linear-gradient(110deg,#252d1f,#171b15);margin:18px 0 12px}.hero p{margin-top:8px}.hero h2{font-size:25px}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:16px}
dd{margin:7px 0 4px;font-weight:680;overflow-wrap:anywhere}.time-note{color:var(--muted);font-size:12px;margin-top:6px}
.section+.section{margin-top:16px}.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
button{font:inherit;min-height:44px;border:1px solid #465140;border-radius:10px;padding:8px 11px}button:disabled{color:#a4ad9e;background:#232820}
.actions form{margin:0}select{font:inherit;max-width:100%;margin-left:.6rem;padding:.45rem;background:var(--panel);color:var(--ink);border:1px solid var(--border);border-radius:8px}.actions button:not(:disabled){border-color:#718858;color:var(--ink);background:#293921;cursor:pointer}
.actions button:not(:disabled):hover{background:#3b502c}.actions .power-button:not(:disabled){background:var(--accent);color:#1d2912}
.notice{padding:12px;border:1px solid #a0784e;border-radius:12px;background:#30271b;margin:12px 0}
.jobs{list-style:none;margin:10px 0 0;padding:0}.jobs li{padding:10px 0;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px}
.jobs li+li{border-top:1px solid var(--border)}.job-state{font-size:13px;font-weight:680}.agent-title{margin-bottom:12px}.rail dt:not(:first-child){margin-top:12px}.mobile-nav{display:none}
details summary{cursor:pointer;font-weight:700;padding:8px 0}footer{font-size:12px;color:var(--muted);padding-top:16px}
@media(max-width:1100px){.shell{grid-template-columns:155px minmax(0,1fr);max-width:970px}.rail{display:none}}
@media(max-width:610px){.shell{display:block;padding:15px 15px calc(80px + env(safe-area-inset-bottom))}.sidebar{display:none}.mobile-nav{display:flex;position:fixed;z-index:2;bottom:0;left:0;right:0;justify-content:space-around;gap:4px;padding:6px 6px calc(6px + env(safe-area-inset-bottom));background:#171a15;border-top:1px solid var(--border)}.mobile-nav a{border-color:transparent;font-size:13px;padding:0 7px}.metrics{gap:6px}.metrics .card{padding:9px}.metrics dt{font-size:11px}.metrics dd{font-size:13px}.metrics time{white-space:normal}.top .links a{font-size:13px}}
"""

PREVIEW_VIEWS = {"home": "Home", "play": "Play", "activity": "Activity", "settings": "Settings"}
PREVIEW_WAKE = {
    "checking": "Request sent · checking",
    "reachable": "Peer replied",
    "unconfirmed": "No Tailscale reply confirmed",
    "not_configured": "Request sent · reachability check unavailable",
}
PREVIEW_JOB_STATES = {
    "queued": "Queued", "claimed": "Claimed", "expired": "Expired before start",
    "unknown_result": "Outcome unknown", "interrupted": "Interrupted · check the PC",
    "canceled": "Canceled before start", "launch_requested": "Launch requested",
    "detected": "Detected", "detected_steam": "Steam found",
    "detected_no_steam": "Steam not found", "not_found": "Not found",
    "not_ready": "Agent not ready", "blocked_cs2": "Blocked while CS2 is running",
    "failed": "Failed", "completed": "Completed", "partial": "Partially completed",
    "skipped": "Skipped on Windows",
}


def preview_snapshot(remote):
    """Read existing telemetry without sending a probe, cleaning up jobs or writing state."""
    now = remote.clock()
    device = remote.db.execute("SELECT deadline, seen, ready, enrolled FROM device WHERE id=1").fetchone()
    paired = bool(device and device[0] > now)
    enrolled = paired and bool(device[3])
    seen = device[1] if enrolled else None
    fresh = seen is not None and 0 <= now - seen <= 15
    if not paired:
        agent = "Not paired"
    elif not enrolled or seen is None:
        agent = "Waiting for first check-in"
    elif not fresh:
        agent = "No recent check-in"
    else:
        agent = "Ready" if device[2] else "Connected · not ready"
    wake = remote.last_wake() if enrolled else None
    if wake and wake["status"] == "checking":
        state = remote.confirmation.state if remote.confirmation else None
        if state in ("reachable", "unconfirmed"):
            wake["status"] = state
    jobs = []
    for action, state, made, expires, profile, revision, stage, reason in remote.db.execute(
        "SELECT j.action,j.state,j.made,j.expires,p.profile,p.revision,d.stage,r.reason FROM job j "
        "LEFT JOIN job_play p ON p.id=j.id LEFT JOIN job_do_all d ON d.id=j.id "
        "LEFT JOIN job_do_all_reason r ON r.id=j.id ORDER BY j.made DESC, j.rowid DESC LIMIT 8"
    ):
        if expires <= now and state in ("queued", "claimed"):
            state = "expired" if state == "queued" else "unknown_result"
        label = ACTIONS.get(action, PLAY_ACTIONS.get(action, "Desktop action"))
        if action in PLAY_ACTIONS and profile in PLAY_PROFILES and type(revision) is int:
            label = f"{label} - {profile}, revision {revision}"
        if action == "do-all" and type(stage) is int and 0 <= stage < len(DO_ALL_STAGES) and state in {
            "skipped", "failed", "partial", "interrupted", "unknown_result"
        }:
            label = f"{label} · Last step: {DO_ALL_STAGES[stage]}"
        outcome = PREVIEW_JOB_STATES.get(state, "Status unavailable")
        if action == "do-all" and reason in DO_ALL_REASONS:
            outcome = f"{outcome} · {DO_ALL_REASONS[reason]}"
        jobs.append((label, outcome, made))
    return {"paired": paired, "enrolled": enrolled, "agent": agent, "seen": seen, "wake": wake, "jobs": jobs, "now": now}


def preview_time(value):
    if value is None:
        return "Not recorded"
    stamp = time.gmtime(value)
    return f'<time datetime="{time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp)}">{time.strftime("%b %d · %H:%M UTC", stamp)}</time>'


def render_dashboard(remote, view, *, notice="", token="", confirm=""):
    route = "/"
    data = preview_snapshot(remote)
    esc = html.escape
    nav = "".join(
        f'<a href="{route}?view={key}"' + (' aria-current="page"' if key == view else '') + f'>{label}</a>'
        for key, label in PREVIEW_VIEWS.items()
    )
    wake = data["wake"]
    ready = data["agent"] == "Ready"
    busy = remote.busy()
    allowed = remote.allowed_actions() if ready else ()
    now = data["now"]
    wake_age = now - wake["at"] if wake else None
    waiting_wake = wake_age is not None and 0 <= wake_age < 120 and not ready
    wake_disabled = (
        not data["enrolled"] or data["seen"] is None or ready or busy
        or (wake_age is not None and wake_age < 20)
        or (waiting_wake and data["seen"] < wake["at"] and wake["status"] in ("checking", "reachable"))
    )
    refresh_seconds = 2 if view == "activity" and busy else 4 if view == "home" and waiting_wake else 0
    refresh = (
        f'<meta http-equiv="refresh" content="{refresh_seconds};url={route}?view={view}">'
        if refresh_seconds and not notice and not token and not confirm else ""
    )
    reach_label = "Not recently verified"
    reach_info = "Reachability is checked after a wake request, not continuously."
    wake_label = "No wake check recorded"
    wake_time = "No request time recorded"
    if wake:
        wake_label = PREVIEW_WAKE.get(wake["status"], "Status unavailable")
        wake_time = preview_time(wake["at"])
        if wake["status"] == "checking":
            reach_label, reach_info = "Checking after wake", "Waiting for the configured Tailscale peer to reply."
        elif wake["status"] == "reachable":
            reach_label, reach_info = "Peer replied at last check", "A past reply does not prove the PC is still online."
        elif wake["status"] == "unconfirmed":
            reach_label, reach_info = "Not confirmed", "No reply does not prove the PC is off."
    def disabled(*labels):
        return '<div class="actions">' + ''.join(f'<button type="button" disabled>{esc(label)}</button>' for label in labels) + '</div>'
    def control_form(kind, label, value="", inactive=False):
        return (
            f'<form method="post" action="/{kind}">'
            f'<input type="hidden" name="action" value="{esc(value)}">'
            f'<input type="hidden" name="id" value="{secrets.token_urlsafe(24)}">'
            f'<button class="{kind}-button" {"disabled" if inactive else ""}>{esc(label)}</button></form>'
        )

    def metric(label, title, detail):
        return f'<div class="card"><dt>{esc(label)}</dt><dd>{esc(title)}</dd><p class="time-note">{detail}</p></div>'
    agent_card = f"""<h2 class="agent-title" id="agent-title">Cafe Home Agent</h2>
      <dl><dt>Status</dt><dd>{esc(data["agent"])}</dd>
      <dt>Last check-in</dt><dd>{preview_time(data["seen"])}</dd></dl>"""
    if view == "home":
        quick = '<div class="actions">' + "".join(
            control_form("action", "Check Steam" if action == "detect-pc" else label,
                         value=action, inactive=busy or action not in allowed)
            for action, label in ACTIONS.items()
        ) + "</div>"
        if busy:
            hint = "One job is pending. See Activity for its outcome."
        elif not ready:
            hint = "Sign in on Windows and start or resume Cafe Home Agent to use desktop controls."
        else:
            hint = "Only actions allowed on the gaming PC are enabled. Check Steam does not open it."
        power = '<div class="actions">' + control_form("wake", "Power on", inactive=wake_disabled) + '</div>'
        main = f"""<div class="hero"><p class="eyebrow">Gaming PC · live status</p><h2>{esc(data["agent"])}</h2>
          <p class="muted">A Tailscale reply, a Windows sign-in and Cafe readiness are separate.</p>{power}</div>
          <dl class="metrics">
          {metric("PC reachability", reach_label, esc(reach_info))}
          {metric("Cafe Home Agent", data["agent"], "Last check-in: " + preview_time(data["seen"]))}
          {metric("Last power-on check", wake_label, "Request sent: " + wake_time if wake else wake_time)}</dl>
          <section class="card section"><h2>Quick actions</h2><p class="muted">{esc(hint)}</p>{quick}</section>"""
    elif view == "activity":
        active = remote.active_do_all()
        progress = ""
        if active:
            job_id, stage, stopping = active
            hint = "Stop requested. Steps already applied may remain." if stopping else DO_ALL_STAGES[stage]
            stop = "" if stopping else (
                '<form method="post" action="/do-all-stop"><input type="hidden" name="action" value="">'
                f'<input type="hidden" name="id" value="{esc(job_id)}">'
                '<button type="submit">Stop Do All</button></form>'
            )
            progress = f'<p class="time-note">Do All: {esc(hint)}</p>{stop}'
        jobs = "".join(
            f'<li><strong>{esc(action)}</strong><span class="job-state">{esc(state)}</span><span class="muted">{preview_time(made)}</span></li>'
            for action, state, made in data["jobs"]
        )
        main = f"""<section class="card section"><h2>Recent jobs</h2><p class="muted">Live outcomes from this private dashboard. Times are when jobs were queued.</p>{progress}
          {('<ol class="jobs">' + jobs + '</ol>') if jobs else '<p class="time-note">No recent jobs recorded.</p>'}</section>"""
    elif view == "play":
        play_advert = remote.allowed_play() if ready else None
        playable = (set(play_advert or ()) & PLAY_ENABLED) if ready and not busy else set()
        options = '<option value="">Choose a profile</option>' + "".join(
            f'<option value="{esc(name)}">{esc(name)}</option>' for name in PLAY_PROFILES
        )
        profile_ready = bool(playable - {"rdyrepeek"})

        def play_button(action):
            return (f'<button type="submit" form="play-profile" name="action" value="{esc(action)}"'
                    f'{" disabled" if action not in playable else ""}>{esc(PLAY_ACTIONS[action])}</button>')

        hint = "Actions run on the paired Windows PC using its published profile revision."
        if busy:
            hint = "One job is pending. See Activity for its outcome."
        elif not ready:
            hint = "Sign in on Windows, start or resume Cafe Home Agent, and wait for a fresh check-in."
        elif play_advert is None:
            hint = ("Update the Cafe launcher and Home Agent on Windows. Then open Home PC Remote Control "
                    "on the Windows PC and opt in to individual Play or FACEIT actions.")
        elif not playable:
            hint = "Open Home PC Remote Control on Windows and opt in to individual Play or FACEIT actions."
        buttons = "".join(play_button(action) for action in ("apply-profile", "apply-graphics", "play-exec", "do-all"))
        main = f"""<section class="card section"><h2>Profile actions</h2><p class="muted">{hint}</p>
          <form method="post" action="/play-action" id="play-profile" class="section">
            <input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">
            <label for="play-profile-name">Profile</label>
            <select name="profile" id="play-profile-name" required{" disabled" if not profile_ready else ""}>{options}</select>
            <div class="actions">{buttons}</div>
          </form><p class="time-note">Do All opens Steam if closed and allowed and waits for its signed-in session. It reuses verified FACEIT sessions when possible and runs logFc when verification is needed. Finish any manual FACEIT sign-in on the Windows PC before Do All applies the profile and graphics and starts CS2. Enable Do All, logFc, and all three Play actions on Windows.</p></section>
          <details class="card section"><summary>FACEIT tools</summary>
            <p class="muted">logFc uses the selected profile. Readiness checks run only on the PC.</p>
            <div class="actions">{play_button("logfc")}
              <form method="post" action="/play-action">
                <input type="hidden" name="id" value="{secrets.token_urlsafe(32)}">
                <button type="submit" name="action" value="rdyrepeek"{" disabled" if "rdyrepeek" not in playable else ""}>rdyrepeek</button>
              </form>
            </div></details>"""
    else:
        label = ("Paired PC" if data["enrolled"] else "Pairing pending") if data["paired"] else "No active pairing"
        pairing = ""
        if token:
            pairing = f"""<p class="time-note">On the Windows PC, open Home PC Remote Control in Cafe and enter this secret within ten minutes.</p>
                <p class="notice"><code>{esc(token)}</code></p><div class="links"><a href="/?view=settings">Done</a></div>"""
        elif confirm == "pair":
            replacing = data["paired"]
            label = "Replace pairing?" if replacing else "Pair a PC"
            info = ("This revokes the existing pairing immediately. The PC must be paired again."
                    if replacing else "Generate a one-time secret to enter in Cafe on the Windows PC.")
            pairing = f'<p class="time-note">{info}</p><div class="actions">'
            pairing += control_form("pair", "Confirm replacement" if replacing else "Generate pairing secret")
            pairing += '</div><div class="links"><a href="/?view=settings">Cancel</a></div>'
        elif confirm == "revoke" and data["paired"]:
            label = "Unpair this PC?"
            pairing = '<p class="time-note">This removes remote access. It does not undo an action already started.</p>'
            pairing += '<div class="actions">' + control_form("revoke", "Confirm unpair") + '</div>'
            pairing += '<div class="links"><a href="/?view=settings">Cancel</a></div>'
        else:
            pairing = ('<div class="links"><a href="/?view=settings&amp;confirm=pair">Replace pairing</a>'
                       '<a href="/?view=settings&amp;confirm=revoke">Unpair PC</a></div>'
                       if data["paired"] else '<div class="links"><a href="/?view=settings&amp;confirm=pair">Pair a PC</a></div>')
        main = f"""<section class="card section"><h2>{label}</h2><p>{esc(data["agent"])}</p>
          <p class="muted">Last check-in: {preview_time(data["seen"])}</p>{pairing}</section>"""
    heading = "Gaming PC" if view == "home" else PREVIEW_VIEWS[view]
    mode = "Private · Home Remote controls"
    footer = "Play and FACEIT actions need a current Home Agent and permission on the Windows PC."
    notice_view = f'<p class="notice" role="status">{esc(notice)}</p>' if notice else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
    <title>Cafe Home Remote · Controls</title>{refresh}<style>{PREVIEW_STYLE}</style>
    <div class="shell"><nav class="sidebar" aria-label="Preview navigation"><strong>Cafe Home Remote</strong>{nav}</nav>
    <main><div class="top"><span class="eyebrow">{mode}</span>
    <div class="links"><a href="/?view={view}">Refresh status</a></div></div>
    <h1>{heading}</h1>{notice_view}{main}<footer>Snapshot at {preview_time(data["now"])}. {footer}</footer></main>
    <aside class="rail card" aria-labelledby="agent-title">{agent_card}</aside>
    </div><nav class="mobile-nav" aria-label="Preview navigation">{nav}</nav></html>"""


class Handler(BaseHTTPRequestHandler):
    # Loopback-only origin behind Serve. Tailscale itself injects this identity header.
    server_version = "CafeHome"
    sys_version = ""
    timeout = 5

    def log_message(self, *_):
        pass

    def owner(self):
        return self.headers.get_all("Tailscale-User-Login", []) == [self.server.owner]

    def send(self, status, body, content_type="text/plain; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Cache-Control", "no-store")
        # no-referrer can send Origin: null on same-origin HTML form POSTs.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        data = body.encode("utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, destination="/"):
        self.send_response(303)
        self.send_header("Location", destination)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page(self, notice="", token="", status=200, *, view="home", confirm=""):
        remote = self.server.remote
        remote.cleanup()
        remote.status()  # Persist a completed wake check as the original owner page did.
        self.send(status, render_dashboard(remote, view, notice=notice, token=token, confirm=confirm),
                  "text/html; charset=utf-8")

    def do_GET(self):
        if not self.owner():
            return self.send(403, "Owner access required.")
        if self.path == "/healthz":
            self.server.remote.db.execute("SELECT 1").fetchone()
            return self.send(200, '{"status":"ok"}', "application/json")
        path, _, query = self.path.partition("?")
        if path != "/":
            return self.send(404, "Not found.")
        view = "home" if not query else next((key for key in PREVIEW_VIEWS if query == "view=" + key), None)
        if query in ("view=settings&confirm=pair", "view=settings&confirm=revoke"):
            return self.page(view="settings", confirm=query.split("=")[-1])
        if view is None:
            return self.send(404, "Not found.")
        return self.page(view=view)

    def read_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= 2048 or self.headers.get("Transfer-Encoding"):
            raise ValueError("Invalid request body.")
        return self.rfile.read(length).decode("utf-8")

    def device_request(self):
        auth = self.headers.get("Authorization", "")
        enrollment = self.path == "/device/enroll"
        if not auth.startswith("Bearer ") or not self.server.remote.authorized(auth[7:], enrollment):
            self.send(401, "Device pairing is invalid.")
            return
        if self.headers.get_content_type() != "application/json":
            raise ValueError("JSON required.")
        data = json.loads(self.read_body())
        if not isinstance(data, dict):
            raise ValueError("Invalid request body.")
        remote = self.server.remote
        if enrollment and not data:
            payload = {"token": remote.enroll()}
        elif self.path in ("/device/poll", "/device/v2/poll"):
            v2 = self.path == "/device/v2/poll"
            names = V2_ACTIONS if v2 else ACTIONS
            if (set(data) != {"ready", "allowed"} or type(data["ready"]) is not bool
                    or not isinstance(data["allowed"], list) or len(data["allowed"]) > len(names)
                    or not all(isinstance(a, str) and a in names for a in data["allowed"])):
                raise ValueError("Invalid device poll.")
            if v2 and len(set(data["allowed"])) != len(data["allowed"]):
                raise ValueError("Duplicate capabilities.")
            payload = {"job": remote.poll(data["ready"], data["allowed"], v2=v2)}
            last_wake = remote.last_wake()
            if last_wake is not None:
                payload["last_wake"] = last_wake
        elif self.path == "/device/v2/do-all-progress":
            if set(data) != {"id", "stage"} or not isinstance(data["id"], str):
                raise ValueError("Invalid Do All progress.")
            payload = {"stop": remote.do_all_progress(data["id"], data["stage"]), "do_all_reason_v1": True}
        elif self.path in ("/device/result", "/device/v2/result"):
            v2 = self.path == "/device/v2/result"
            keys = set(data)
            if ((keys != {"id", "result"} and not (v2 and keys == {"id", "result", "reason"}))
                    or not all(isinstance(v, str) for v in data.values())):
                raise ValueError("Invalid device result.")
            remote.result(data["id"], data["result"], v2=v2, reason=data.get("reason"))
            payload = {"ok": True}
        elif self.path == "/device/revoke" and not data:
            remote.revoke()
            payload = {"ok": True}
        else:
            raise ValueError("Unknown device request.")
        self.send(200, json.dumps(payload), "application/json")

    def do_POST(self):
        if self.path.startswith("/device/"):
            try:
                self.device_request()
            except (ValueError, TimeoutError):
                self.send(400, "Invalid or expired device request.")
            return
        if not self.owner() or self.headers.get_all("Origin", []) != [self.server.origin]:
            self.send(403, "Owner access and same-origin request required.")
            return
        route = self.path
        if route not in ("/pair", "/revoke", "/wake", "/action", "/play-action", "/do-all-stop"):
            return self.send(404, "Not found.")
        view = "settings" if route in ("/pair", "/revoke") else "play" if route == "/play-action" else "home"
        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Invalid form.")
            max_fields = 3 if route == "/play-action" else 2
            data = parse_qs(self.read_body(), keep_blank_values=True, max_num_fields=max_fields, strict_parsing=True)
            expected = {"action", "id"}
            if route == "/play-action" and data.get("action") != ["rdyrepeek"]:
                expected.add("profile")
            if set(data) != expected or any(len(v) != 1 for v in data.values()):
                raise ValueError("Invalid form.")
            remote = self.server.remote
            action, request_id = data["action"][0], data["id"][0]
            if route == "/play-action":
                remote.queue_play(action, request_id, data["profile"][0] if "profile" in data else None)
                return self.redirect("/?view=activity")
            if route == "/do-all-stop":
                if action:
                    raise ValueError("Invalid stop action.")
                remote.stop_do_all(request_id)
                return self.redirect("/?view=activity")
            if route != "/action":
                if action:
                    raise ValueError("Invalid form action.")
                remote.once(request_id)
            if route == "/pair":
                self.page("Copy this one-time pairing secret now. Any old pairing has been revoked.",
                          remote.pair(), view="settings")
            elif route == "/revoke":
                remote.revoke()
                self.redirect("/?view=settings")
            elif route == "/wake":
                remote.mark_wake()
                self.redirect("/")
            elif route == "/action":
                remote.queue(action, request_id)
                self.redirect("/?view=activity")
        except ValueError as exc:
            self.page(str(exc), status=400, view=view)
        except OSError:
            self.page("Power-on could not be sent. Check the ProDesk network configuration.", status=502, view=view)


def main():
    os.umask(0o077)
    origin = os.environ["CAFE_HOME_ORIGIN"]
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".ts.net")
            or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
            or parsed.netloc != (parsed.hostname + (f":{parsed.port}" if parsed.port else ""))
            or (parsed.port is not None and not 1 <= parsed.port <= 65535)):
        raise ValueError("Set the exact HTTPS Tailscale Serve origin, without a trailing slash.")
    owner = os.environ["CAFE_HOME_OWNER"].strip()
    if not owner or len(owner) > 254:
        raise ValueError("Set the owner's Tailscale login.")
    mac_text = re.sub(r"[:-]", "", os.environ["CAFE_HOME_MAC"])
    if not re.fullmatch(r"[0-9a-fA-F]{12}", mac_text):
        raise ValueError("Set the wired Windows PC MAC address.")
    mac = bytes.fromhex(mac_text)
    if not any(mac) or mac[0] & 1:
        raise ValueError("The target must be a unicast MAC address.")
    broadcast = str(ipaddress.IPv4Address(os.environ["CAFE_HOME_BROADCAST"]))
    db = Path(os.environ.get("CAFE_HOME_DB", "cafe-home.sqlite3"))
    port = int(os.environ.get("CAFE_HOME_PORT", "8765"))
    peer = parse_probe_peer(os.environ.get("CAFE_HOME_WINDOWS_TAILSCALE_IP"))
    confirmation = WakeConfirmation(peer) if peer is not None else None
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.owner, server.origin = owner, origin
        server.remote = Remote(db, lambda: send_wake(mac, broadcast), confirmation=confirmation)
        server.serve_forever()


if __name__ == "__main__":
    main()
