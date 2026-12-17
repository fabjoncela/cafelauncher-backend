"""Private, single-owner CafeLauncher Home Remote dashboard for Tailscale Serve."""
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ACTIONS = {
    "open-steam": "Open Steam", "open-nvidia": "Open NVIDIA Control Panel",
    "open-cafe": "Open Café", "detect-pc": "Detect PC",
}
RESULTS = {"launch_requested", "detected", "not_found", "failed", "not_ready",
           "detected_steam", "detected_no_steam", "blocked_cs2"}


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def send_wake(mac, broadcast):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.sendto(b"\xff" * 6 + mac * 16, (broadcast, 9))


class Remote:
    def __init__(self, db, wake, clock=time.time):
        self.db = sqlite3.connect(db)
        self.wake = wake
        self.clock = clock
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS device (
            id INTEGER PRIMARY KEY CHECK(id=1), digest TEXT NOT NULL,
            deadline REAL NOT NULL, seen REAL, ready INTEGER NOT NULL DEFAULT 0,
            enrolled INTEGER NOT NULL DEFAULT 0, allowed TEXT NOT NULL DEFAULT '[]');
          CREATE TABLE IF NOT EXISTS job (
            id TEXT PRIMARY KEY, action TEXT NOT NULL, made REAL NOT NULL,
            state TEXT NOT NULL, expires REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS event (key TEXT PRIMARY KEY, value REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS used_form (id TEXT PRIMARY KEY, used REAL NOT NULL);
        """)
        # A previous process may have handed work to an agent. Never replay it.
        with self.db:
            self.db.execute("UPDATE job SET state='interrupted' WHERE state IN ('queued','claimed')")
            self.db.execute("UPDATE device SET ready=0")

    def cleanup(self):
        now = self.clock()
        with self.db:
            self.db.execute("UPDATE job SET state='expired' WHERE state='queued' AND expires<=?", (now,))
            self.db.execute("UPDATE job SET state='unknown_result' WHERE state='claimed' AND expires<=?", (now,))
            self.db.execute("DELETE FROM job WHERE id NOT IN (SELECT id FROM job ORDER BY made DESC LIMIT 30)")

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
        with self.db:
            self.db.execute("DELETE FROM device")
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

    def status(self):
        d = self.device()
        if not d or d[1] <= self.clock():
            return "Not paired"
        if d[2] is None:
            return "Waiting for first pairing"
        if self.clock() - d[2] > 15:
            wake = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
            return "Waiting for PC check-in" if wake and self.clock() - wake[0] < 120 else "Offline or signed out"
        return "Café ready" if d[3] else "Agent not ready"

    def mark_wake(self):
        d = self.device()
        if not d or d[2] is None or d[1] <= self.clock():
            raise ValueError("Pair the Windows PC before using power-on.")
        if self.status() == "Café ready":
            raise ValueError("The PC is already ready.")
        previous = self.db.execute("SELECT value FROM event WHERE key='wake'").fetchone()
        if previous and self.clock() - previous[0] < 20:
            raise ValueError("Power-on already requested; wait before retrying.")
        self.wake()
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO event VALUES('wake',?)", (self.clock(),))

    def queue(self, action, job_id):
        self.cleanup()
        if action not in ACTIONS or not re.fullmatch(r"[A-Za-z0-9_-]{24,64}", job_id):
            raise ValueError("Invalid action request.")
        existing = self.db.execute("SELECT action FROM job WHERE id=?", (job_id,)).fetchone()
        if existing:
            if existing[0] != action:
                raise ValueError("Request already used.")
            return
        if self.status() != "Café ready":
            raise ValueError("The Windows agent is not ready. Nothing was queued.")
        if action not in self.allowed_actions():
            raise ValueError("This action is not enabled on the Windows PC.")
        if self.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed')").fetchone():
            raise ValueError("Wait for the pending action.")
        with self.db:
            self.db.execute("INSERT INTO job VALUES(?,?,?,'queued',?)",
                            (job_id, action, self.clock(), self.clock() + 12))

    def poll(self, ready, allowed):
        self.cleanup()
        with self.db:
            self.db.execute("UPDATE device SET seen=?,ready=?,deadline=?,allowed=? WHERE id=1",
                            (self.clock(), ready, self.clock() + 90 * 86400, json.dumps(allowed)))
            if not ready:
                self.db.execute("UPDATE job SET state='canceled' WHERE state='queued'")
                return None
            job = self.db.execute("SELECT id,action FROM job WHERE state='queued' LIMIT 1").fetchone()
            if not job:
                return None
            if job[1] not in allowed:
                self.db.execute("UPDATE job SET state='canceled' WHERE id=?", (job[0],))
                return None
            self.db.execute("UPDATE job SET state='claimed',expires=? WHERE id=?",
                            (self.clock() + 60, job[0]))
            return {"id": job[0], "action": job[1]}

    def result(self, job_id, result):
        self.cleanup()
        if result not in RESULTS:
            raise ValueError("Invalid result.")
        with self.db:
            if not self.db.execute("UPDATE job SET state=? WHERE id=? AND state='claimed'",
                                   (result, job_id)).rowcount:
                raise ValueError("Request is no longer active.")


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

    def redirect(self):
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def page(self, notice="", token="", status=200):
        remote = self.server.remote
        remote.cleanup()
        label = remote.status()
        device = remote.device()
        def form(route, title, action="", disabled=False):
            return (f'<form method="post" action="{route}"><input type="hidden" name="action" value="{action}">'
                    f'<input type="hidden" name="id" value="{secrets.token_urlsafe(24)}">'
                    f'<button {"disabled" if disabled else ""}>{title}</button></form>')
        def title_for(action):
            return ACTIONS.get(action, action)
        def result_for(state):
            if state == "blocked_cs2":
                return "blocked while CS2 is running"
            return state.replace("_", " ")
        jobs = "".join(f'<li>{html.escape(title_for(a))}: {html.escape(result_for(s))}</li>'
                       for a, s in remote.db.execute("SELECT action,state FROM job ORDER BY made DESC LIMIT 8"))
        token_view = f'<p>Paste this one-time pairing secret at the PC within ten minutes: <code>{html.escape(token)}</code></p>' if token else ""
        actions = "".join(form("/action", title, action, label != "Café ready" or action not in remote.allowed_actions())
                          for action, title in ACTIONS.items())
        desktop_hint = ('<p>Sign in to Windows to use the desktop controls.</p>'
                        if label != "Café ready" else "")
        controls = (form("/pair", "Pair PC" if not device else "Replace pairing") +
                    (form("/revoke", "Unpair PC") if device else ""))
        active = remote.db.execute("SELECT 1 FROM job WHERE state IN ('queued','claimed')").fetchone()
        # Refresh action results promptly, but use a slower rate while the PC boots.
        refresh_seconds = (1 if active else (4 if label == "Waiting for PC check-in" else 0)) if self.command == "GET" else 0
        refresh = f'<meta http-equiv="refresh" content="{refresh_seconds};url=/">' if refresh_seconds else ""
        text = f"""<!doctype html><html lang="en"><meta charset="utf-8">{refresh}
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Café Home Remote</title><style>
:root{{color-scheme:dark;font:16px system-ui;background:#111825;color:#f6f8fb}}
main{{max-width:34rem;margin:auto;padding:1.25rem}}section{{padding:1rem;background:#1b2839;margin:1rem 0;border-radius:1rem}}
button,a{{font:inherit}}button{{width:100%;height:3rem;margin:.3rem 0;background:#28476a;color:inherit;border:1px solid #6785a7;border-radius:.6rem}}
button:disabled{{opacity:.45}}a{{color:#a8d5ff}}code{{overflow-wrap:anywhere}}h2{{font-size:1.15rem}}
</style><main><h1>Café Home Remote</h1><p role="status"><strong>{label}</strong></p>
<p>{html.escape(notice)}</p>{token_view}<p><a href="/">Refresh status</a></p>
<section><h2>Power</h2>{form("/wake", "Power on", disabled=not device or device[2] is None or label in ("Café ready", "Not paired"))}</section>
<section><h2>Desktop actions</h2>{desktop_hint}{actions}</section>
<section><h2>Recent actions</h2><ul>{jobs}</ul></section>
<section><h2>Device pairing</h2>{controls}</section></main></html>"""
        self.send(status, text, "text/html; charset=utf-8")

    def do_GET(self):
        if not self.owner():
            self.send(403, "Owner access required.")
        elif self.path == "/healthz":
            self.server.remote.db.execute("SELECT 1").fetchone()
            self.send(200, '{"status":"ok"}', "application/json")
        elif self.path != "/":
            self.send(404, "Not found.")
        else:
            self.page()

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
        elif (self.path == "/device/poll" and set(data) == {"ready", "allowed"}
              and type(data["ready"]) is bool and isinstance(data["allowed"], list)
              and len(data["allowed"]) <= len(ACTIONS)
              and all(isinstance(a, str) and a in ACTIONS for a in data["allowed"])):
            payload = {"job": remote.poll(data["ready"], data["allowed"])}
        elif self.path == "/device/result" and set(data) == {"id", "result"} and all(isinstance(v, str) for v in data.values()):
            remote.result(data["id"], data["result"])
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
        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Invalid form.")
            data = parse_qs(self.read_body(), keep_blank_values=True, max_num_fields=2, strict_parsing=True)
            if set(data) != {"action", "id"} or any(len(v) != 1 for v in data.values()):
                raise ValueError("Invalid form.")
            remote = self.server.remote
            if self.path in ("/pair", "/revoke", "/wake"):
                remote.once(data["id"][0])
            if self.path == "/pair":
                self.page("Copy this pairing secret now. Any old pairing has been revoked.", remote.pair())
            elif self.path == "/revoke":
                remote.revoke()
                self.redirect()
            elif self.path == "/wake":
                remote.mark_wake()
                self.redirect()
            elif self.path == "/action":
                remote.queue(data["action"][0], data["id"][0])
                self.redirect()
            else:
                self.send(404, "Not found.")
        except ValueError as exc:
            self.page(str(exc), status=400)
        except OSError:
            self.page("Power-on could not be sent. Check the ProDesk network configuration.", status=502)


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
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.owner, server.origin = owner, origin
        server.remote = Remote(db, lambda: send_wake(mac, broadcast))
        server.serve_forever()


if __name__ == "__main__":
    main()
