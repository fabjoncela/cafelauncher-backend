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
import subprocess
import threading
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


WAITING_FOR_CHECKIN = "Waiting for PC check-in"
WAKE_CHECKING = "Power-on sent; checking Tailscale reachability"
WAKE_REACHABLE = "PC reachable over Tailscale; Café not ready"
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
    def __init__(self, db, wake, clock=time.time, confirmation=None):
        self.db = sqlite3.connect(db)
        self.wake = wake
        self.clock = clock
        self.confirmation = confirmation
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
          CREATE TABLE IF NOT EXISTS wake_check (
            id INTEGER PRIMARY KEY CHECK(id=1),
            requested_at REAL NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('checking','reachable','unconfirmed','not_configured')));
        """)
        # A previous process may have handed work to an agent. Never replay it.
        with self.db:
            self.db.execute("UPDATE job SET state='interrupted' WHERE state IN ('queued','claimed')")
            self.db.execute("UPDATE device SET ready=0")
            # A process restart cannot resume an in-memory probe.
            self.db.execute("UPDATE wake_check SET status='unconfirmed' WHERE status='checking'")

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
        if self.confirmation:
            self.confirmation.cancel()
        with self.db:
            self.db.execute("DELETE FROM device")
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
            return "Café ready" if d[3] else "Agent not ready"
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
        if status == "Café ready":
            raise ValueError("The PC is already ready.")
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
            if self.confirmation:
                # Snapshot a completed peer reply before cancellation makes it unavailable.
                self.confirmation.cancel(lambda state: self._record_wake_probe(state, ended=True))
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



# Kept in this module so the existing dashboard-only updater stages and rolls
# back the preview together with the owner gate. The prototype remains separate.
PREVIEW_STYLE = """
:root{color-scheme:dark;--bg:#111310;--panel:#1a1d18;--border:#333a30;--ink:#f0f4e9;--muted:#aeb6a6;--accent:#c9f47d;font:16px system-ui,sans-serif}
*{box-sizing:border-box}body{background:var(--bg);color:var(--ink);margin:0}a{color:var(--accent);text-underline-offset:.2em}
.shell{max-width:1500px;min-height:100vh;margin:auto;display:grid;grid-template-columns:190px minmax(0,1fr) 275px;gap:24px;padding:24px}
.sidebar,.rail{position:sticky;top:24px;align-self:start;min-width:0}.sidebar{display:grid;gap:12px}.sidebar strong{font-size:20px}
main{min-width:0}h1,h2,p,dl,dd{margin:0}h1{font-size:clamp(29px,4vw,42px);letter-spacing:-.04em;margin:13px 0 4px}h2{font-size:18px}
.muted,dt{color:var(--muted);font-size:13px}.eyebrow{font-size:11px;font-weight:750;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}time{white-space:nowrap}
.top,.runner-title,.links{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}.links{justify-content:flex-start}
.links a,.sidebar a,.mobile-nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 10px;border:1px solid var(--border);border-radius:10px}
a[aria-current="page"]{background:#283223}.hero,.card{padding:17px;border:1px solid var(--border);border-radius:18px;background:var(--panel);min-width:0}
.hero{background:linear-gradient(110deg,#252d1f,#171b15);margin:18px 0 12px}.hero p{margin-top:8px}.hero h2{font-size:25px}
.metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;margin-bottom:16px}
dd{margin:7px 0 4px;font-weight:680;overflow-wrap:anywhere}.time-note{color:var(--muted);font-size:12px;margin-top:6px}
.section+.section{margin-top:16px}.actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
button{font:inherit;min-height:44px;border:1px solid #465140;border-radius:10px;padding:8px 11px}button:disabled{color:#a4ad9e;background:#232820}
.actions form{margin:0}.actions button:not(:disabled){border-color:#718858;color:var(--ink);background:#293921;cursor:pointer}
.actions button:not(:disabled):hover{background:#3b502c}.actions .power-button:not(:disabled){background:var(--accent);color:#1d2912}
.notice{padding:12px;border:1px solid #a0784e;border-radius:12px;background:#30271b;margin:12px 0}
.jobs{list-style:none;margin:10px 0 0;padding:0}.jobs li{padding:10px 0;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:6px}
.jobs li+li{border-top:1px solid var(--border)}.job-state{font-size:13px;font-weight:680}.runner-title{margin-bottom:8px}.rail p{margin:8px 0}.runner-mobile,.mobile-nav{display:none}
details summary{cursor:pointer;font-weight:700;padding:8px 0}footer{font-size:12px;color:var(--muted);padding-top:16px}
@media(max-width:1100px){.shell{grid-template-columns:155px minmax(0,1fr);max-width:970px}.rail{display:none}.runner-mobile{display:block}}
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
    "failed": "Failed",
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
    for action, state, made, expires in remote.db.execute(
        "SELECT action,state,made,expires FROM job ORDER BY made DESC, rowid DESC LIMIT 8"
    ):
        if expires <= now and state in ("queued", "claimed"):
            state = "expired" if state == "queued" else "unknown_result"
        jobs.append((ACTIONS.get(action, "Desktop action"), PREVIEW_JOB_STATES.get(state, "Status unavailable"), made))
    return {"paired": paired, "enrolled": enrolled, "agent": agent, "seen": seen, "wake": wake, "jobs": jobs, "now": now}


def preview_time(value):
    if value is None:
        return "Not recorded"
    stamp = time.gmtime(value)
    return f'<time datetime="{time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp)}">{time.strftime("%b %d · %H:%M UTC", stamp)}</time>'


def render_preview(remote, view, *, controls=False, notice=""):
    route = "/controls" if controls else "/preview"
    data = preview_snapshot(remote)
    esc = html.escape
    nav = "".join(
        f'<a href="{route}?view={key}"' + (' aria-current="page"' if key == view else '') + f'>{label}</a>'
        for key, label in PREVIEW_VIEWS.items()
    )
    wake = data["wake"]
    ready = data["agent"] == "Ready"
    busy = any(state in ("Queued", "Claimed") for _, state, _ in data["jobs"])
    allowed = remote.allowed_actions() if controls and ready else ()
    now = data["now"]
    wake_age = now - wake["at"] if wake else None
    waiting_wake = wake_age is not None and 0 <= wake_age < 120 and not ready
    wake_disabled = (
        not data["enrolled"] or data["seen"] is None or ready
        or (wake_age is not None and wake_age < 20)
        or (waiting_wake and data["seen"] < wake["at"] and wake["status"] in ("checking", "reachable"))
    )
    refresh_seconds = 2 if view == "activity" and busy else 4 if view == "home" and waiting_wake else 0
    refresh = (
        f'<meta http-equiv="refresh" content="{refresh_seconds};url={route}?view={view}">'
        if controls and refresh_seconds else ""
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
        if not controls:
            return disabled(label)
        return (
            f'<form method="post" action="/controls/{kind}">'
            f'<input type="hidden" name="action" value="{esc(value)}">'
            f'<input type="hidden" name="id" value="{secrets.token_urlsafe(24)}">'
            f'<button class="{kind}-button" {"disabled" if inactive else ""}>{esc(label)}</button></form>'
        )

    def metric(label, title, detail):
        return f'<div class="card"><dt>{esc(label)}</dt><dd>{esc(title)}</dd><p class="time-note">{detail}</p></div>'
    runner = """<p class="muted">Runner status: not checked from Home Remote. The public Web Runner is separate from the home agent.</p>
      <p class="time-note">Web app reference snapshot: v0.1.0 · updated Dec 17, 2026.</p>
      <div class="links"><a href="https://fabjon-hp.tail681ec9.ts.net:10000/status" target="_blank" rel="noopener noreferrer">Backend status (public Café)</a>
      <a href="https://github.com/fabjoncela/Cs-script/releases/latest/download/CafeLauncherWebRunner.exe" target="_blank" rel="noopener noreferrer">Download Web Runner (Windows)</a></div>"""
    if view == "home":
        quick = disabled("Open Steam", "NVIDIA Control Panel", "Open Café", "Check Steam")
        hint = "Not wired in this preview."
        if controls:
            quick = '<div class="actions">' + "".join(
                control_form("action", "Check Steam" if action == "detect-pc" else label,
                             value=action, inactive=busy or action not in allowed)
                for action, label in ACTIONS.items()
            ) + "</div>"
            if busy:
                hint = "One job is pending. See Activity for its outcome."
            elif not ready:
                hint = "Sign in on Windows and start or resume Café Home Agent to use desktop controls."
            else:
                hint = "Only actions allowed on the gaming PC are enabled. Check Steam does not open it."
        power = ('<div class="actions">' + control_form("wake", "Power on", inactive=wake_disabled) + '</div>'
                 if controls else disabled("Power on"))
        main = f"""<div class="hero"><p class="eyebrow">Gaming PC · live status</p><h2>{esc(data["agent"])}</h2>
          <p class="muted">A Tailscale reply, a Windows sign-in and Café readiness are separate.</p>{power}</div>
          <dl class="metrics">
          {metric("PC reachability", reach_label, esc(reach_info))}
          {metric("Café agent", data["agent"], "Last check-in: " + preview_time(data["seen"]))}
          {metric("Last power-on check", wake_label, "Request sent: " + wake_time if wake else wake_time)}</dl>
          <section class="card section"><h2>Quick actions</h2><p class="muted">{esc(hint)}</p>{quick}</section>
          <details class="card section runner-mobile"><summary>Public Café · Web Runner</summary>{runner}</details>"""
    elif view == "activity":
        jobs = "".join(
            f'<li><strong>{esc(action)}</strong><span class="job-state">{esc(state)}</span><span class="muted">{preview_time(made)}</span></li>'
            for action, state, made in data["jobs"]
        )
        main = f"""<section class="card section"><h2>Recent jobs</h2><p class="muted">Live outcomes from this private dashboard. Times are when jobs were queued.</p>
          {('<ol class="jobs">' + jobs + '</ol>') if jobs else '<p class="time-note">No recent jobs recorded.</p>'}</section>"""
    elif view == "play":
        main = f"""<section class="card section"><h2>Profile actions</h2><p class="muted">No profile is selected or applied from this preview.</p>
          {disabled("Do All", "Apply profile", "Apply game graphics", "Play + Exec")}</section>
          <details class="card section"><summary>FACEIT tools</summary>{disabled("logFc", "rdyrepeek")}</details>"""
    else:
        label = ("Paired PC" if data["enrolled"] else "Pairing pending") if data["paired"] else "No active pairing"
        main = f"""<section class="card section"><h2>{label}</h2><p>{esc(data["agent"])}</p>
          <p class="muted">Last check-in: {preview_time(data["seen"])}</p>
          {disabled("Replace pairing", "Unpair PC") if data["paired"] else disabled("Pair a PC")}
          <p class="time-note">Pairing remains available only on the existing dashboard.</p></section>"""
    heading = "Gaming PC" if view == "home" else PREVIEW_VIEWS[view]
    mode = "Private · Home Remote controls" if controls else "Private · read-only preview"
    footer = "Play and pairing controls are not enabled here." if controls else "No PC controls are enabled here."
    notice_view = f'<p class="notice" role="status">{esc(notice)}</p>' if notice else ""
    preview_link = '<a href="/preview">Read-only preview</a>' if controls else ""
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
    <title>Café Home Remote · {"Controls" if controls else "Read-only preview"}</title>{refresh}<style>{PREVIEW_STYLE}</style>
    <div class="shell"><nav class="sidebar" aria-label="Preview navigation"><strong>Café Home Remote</strong>{nav}</nav>
    <main><div class="top"><span class="eyebrow">{mode}</span>
    <div class="links"><a href="{route}?view={view}">Refresh status</a><a href="/">Existing dashboard</a>{preview_link}</div></div>
    <h1>{heading}</h1>{notice_view}{main}<footer>Snapshot at {preview_time(data["now"])}. {footer}</footer></main>
    <aside class="rail card" aria-labelledby="runner-title"><h2 class="runner-title" id="runner-title">Public Café · Web Runner</h2>{runner}</aside>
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

    def send(self, status, body, content_type="text/plain; charset=utf-8", *, read_only=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        form_rule = "'none'" if read_only else "'self'"
        self.send_header("Content-Security-Policy", f"default-src 'none'; style-src 'unsafe-inline'; form-action {form_rule}; frame-ancestors 'none'; base-uri 'none'")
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
        refresh_seconds = (1 if active else (4 if label in WAKE_STATUSES else 0)) if self.command == "GET" else 0
        power_hint = ""
        if label == WAKE_REACHABLE:
            power_hint = "<p>The peer replied. This does not confirm Windows is signed in.</p>"
        elif label == WAKE_UNCONFIRMED:
            power_hint = "<p>No peer reply yet. Windows may still be starting or Tailscale may not be connected.</p>"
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
<section><h2>Power</h2>{power_hint}{form("/wake", "Power on", disabled=not device or device[2] is None or label in ("Café ready", "Not paired", WAKE_CHECKING, WAKE_REACHABLE))}</section>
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
        elif self.path.partition("?")[0] in ("/preview", "/controls"):
            controls = self.path.partition("?")[0] == "/controls"
            query = urlsplit(self.path).query
            view = next((key for key in PREVIEW_VIEWS if query == "view=" + key), None)
            if query and view is None:
                return self.send(404, "Not found.", read_only=True)
            self.send(200, render_preview(self.server.remote, view or "home", controls=controls),
                      "text/html; charset=utf-8", read_only=not controls)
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
            last_wake = remote.last_wake()
            if last_wake is not None:
                payload["last_wake"] = last_wake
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
        if self.path == "/preview" or self.path.startswith("/preview?"):
            if not self.owner():
                return self.send(403, "Owner access required.", read_only=True)
            return self.send(405, "The preview is read-only.", read_only=True)
        if self.path.startswith("/device/"):
            try:
                self.device_request()
            except (ValueError, TimeoutError):
                self.send(400, "Invalid or expired device request.")
            return
        if not self.owner() or self.headers.get_all("Origin", []) != [self.server.origin]:
            self.send(403, "Owner access and same-origin request required.")
            return
        controls = self.path in ("/controls/wake", "/controls/action")
        try:
            if self.headers.get_content_type() != "application/x-www-form-urlencoded":
                raise ValueError("Invalid form.")
            data = parse_qs(self.read_body(), keep_blank_values=True, max_num_fields=2, strict_parsing=True)
            if set(data) != {"action", "id"} or any(len(v) != 1 for v in data.values()):
                raise ValueError("Invalid form.")
            remote = self.server.remote
            if self.path == "/controls/action":
                remote.queue(data["action"][0], data["id"][0])
                return self.redirect("/controls?view=activity")
            if self.path == "/controls/wake":
                if data["action"][0]:
                    raise ValueError("Invalid power-on request.")
                remote.once(data["id"][0])
                remote.mark_wake()
                return self.redirect("/controls")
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
            if controls:
                self.send(400, render_preview(self.server.remote, "home", controls=True, notice=str(exc)),
                          "text/html; charset=utf-8")
            else:
                self.page(str(exc), status=400)
        except OSError:
            notice = "Power-on could not be sent. Check the ProDesk network configuration."
            if controls:
                self.send(502, render_preview(self.server.remote, "home", controls=True, notice=notice),
                          "text/html; charset=utf-8")
            else:
                self.page(notice, status=502)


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
