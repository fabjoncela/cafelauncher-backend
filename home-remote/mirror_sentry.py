"""Opt-in, transport-only Sentry log for genuine committed mirror transitions.

Reads only closed mirror health events from the existing private phone outbox.
Own private ledger provides at-most-one outbound attempt, even after crashes.
No SDK, public route, profile/config access, or phone/collector mutation.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import sqlite3
import stat
import sys
import time
import types
import urllib.error
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ENABLED = "CAFE_HOME_MIRROR_SENTRY_ENABLED"
TRANSPORT_SHA = "127b00d4c966b99df0c7c500933f0db5e7cebe333ec1f494e4e98206c4106d89"
MAX_AGE = 300
MAX_GAP = 120
RETENTION = 8 * 86400  # Longer than the existing outbox dedup horizon (7 days).
DAILY_LIMIT = 24
MINUTE_LIMIT = 4
MAX_ATTEMPTS = 4096
MAX_SCAN = 64
EVENT_KEY = re.compile(r"health:mirror:[a-f0-9]{32}\Z")
EVENT_ID = re.compile(r"[a-f0-9]{32}\Z")
LITERALS = {
    "GitHub fallback behind": ("lag", "At last check, the backend recorded a persistent mirror generation gap."),
    "GitHub fallback caught up": ("recovered", "At last check, the recorded mirror generation matched the backend."),
}
META_SQL = "CREATE TABLE meta(singleton INTEGER PRIMARY KEY CHECK(singleton=1),floor INTEGER NOT NULL,last_scan INTEGER NOT NULL)"
ATTEMPTS_SQL = "CREATE TABLE attempts(event_id TEXT PRIMARY KEY,event_stamp INTEGER NOT NULL,attempted_at INTEGER NOT NULL,outcome TEXT NOT NULL CHECK(outcome IN ('attempted','accepted','unknown')))"


def _private_owner() -> int:
    if not hasattr(os, "getuid") or os.getuid() <= 0 or os.geteuid() != os.getuid():
        raise ValueError("nonroot owner required")
    return os.getuid()


def _private_parent(path: Path) -> None:
    parent = path.parent
    p = parent.lstat()
    if (not path.is_absolute() or path.resolve() != path or not stat.S_ISDIR(p.st_mode)
            or p.st_uid != _private_owner() or p.st_mode & 0o077):
        raise ValueError("private state parent required")


def _private_identity(path: Path) -> tuple[int, int]:
    _private_parent(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        s = os.fstat(f.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != _private_owner() or s.st_nlink != 1
                or stat.S_IMODE(s.st_mode) != 0o600):
            raise ValueError("private file required")
        actual = path.lstat()
        if (s.st_dev, s.st_ino) != (actual.st_dev, actual.st_ino):
            raise ValueError("private file changed")
        return s.st_dev, s.st_ino


def _read_records(outbox: Path, floor: int, now: int, expected_identity: tuple[int, int]) -> list[tuple[str, int, str]]:
    """Only committed mirror event rows; never load raw payload or subscriptions."""
    identity = _private_identity(outbox)
    if identity != expected_identity:
        raise ValueError("outbox changed before observation")
    with closing(sqlite3.connect(outbox.as_uri() + "?mode=ro", uri=True, timeout=1)) as c:
        c.execute("PRAGMA query_only=ON")
        # json_valid gates malformed JSON without returning raw content.
        # Exact four fields and expected title/body/tag/URL are checked below.
        rows = c.execute("""
            SELECT event_key,created,
              CASE WHEN json_valid(payload) THEN json_extract(payload,'$.title') END,
              CASE WHEN json_valid(payload) THEN json_extract(payload,'$.body') END,
              CASE WHEN json_valid(payload) THEN json_extract(payload,'$.url') END,
              CASE WHEN json_valid(payload) THEN json_extract(payload,'$.tag') END,
              CASE WHEN json_valid(payload) THEN (SELECT count(*) FROM json_each(payload)) END
            FROM events
            WHERE kind='health' AND event_key GLOB 'health:mirror:*'
                AND target_id IS NULL AND typeof(payload)='text' AND length(payload)<=1900
                AND created>? AND created>? AND created<=?
            ORDER BY created,event_key LIMIT ?
        """, (floor, now - MAX_AGE, now, MAX_SCAN)).fetchall()
    if _private_identity(outbox) != identity:
        raise ValueError("outbox changed")
    records = []
    for key, created, title, body, url, tag, fields in rows:
        if (not isinstance(key, str) or not EVENT_KEY.fullmatch(key)
                or type(created) is not int or not max(floor, now - MAX_AGE) < created <= now
                or not isinstance(title, str) or title not in LITERALS or fields != 4
                or url != "/?view=activity" or tag != hashlib.sha256(key.encode("ascii")).hexdigest()[:32]):
            continue
        transition, expected_body = LITERALS[title]
        if body != expected_body:
            continue
        # Do not forward the local outbox key, payload or derived phone tag.
        identifier = hashlib.sha256(("cafe-mirror-sentry:" + key).encode("ascii")).hexdigest()[:32]
        records.append((identifier, created, transition))
    return records


def _valid_record(record: tuple[str, int, str], now: int) -> bool:
    identifier, stamp, transition = record
    return (isinstance(identifier, str) and EVENT_ID.fullmatch(identifier) is not None
            and type(stamp) is int and 0 <= now - stamp < MAX_AGE
            and transition in ("lag", "recovered"))


def build_envelope(record: tuple[str, int, str], now: int) -> bytes:
    """Build fixed internal schema; the browser relay schema remains untouched."""
    if type(now) is not int or not _valid_record(record, now):
        raise ValueError("invalid mirror incident")
    identifier, stamp, transition = record
    def timestamp(t):
        return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    event = {
        "event_id": identifier, "timestamp": timestamp(stamp),
        "platform": "other", "environment": "production",
        "level": "warning" if transition == "lag" else "info",
        "logger": "CafeLauncher.MirrorHealth",
        "message": "Cafe GitHub fallback mirror behind" if transition == "lag" else "Cafe GitHub fallback mirror recovered",
        "tags": {"component": "backend-mirror-health", "transition": transition},
        "fingerprint": ["cafe-mirror-health", transition],
    }
    def packed(v):
        return json.dumps(v, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    body = packed(event)
    return b"\n".join((packed({"event_id": identifier, "sent_at": timestamp(now)}),
                       packed({"type": "event", "length": len(body), "content_type": "application/json"}),
                       body, b""))


class Ledger:
    """One private file exclusively created; unknown existing schema fails closed."""
    def __init__(self, path: Path, now: int):
        if type(now) is not int or now < 0:
            raise ValueError("invalid observation time")
        _private_parent(path)
        self.path = path
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            self.created = False
        else:
            os.close(fd)
            self.created = True
        self.identity = _private_identity(path)
        if self.created:
            with closing(self._connect()) as c, c:
                c.execute("BEGIN IMMEDIATE")
                c.execute(META_SQL)
                c.execute(ATTEMPTS_SQL)
                c.execute("INSERT INTO meta VALUES(1,?,?)", (now, now))
                c.execute("PRAGMA user_version=1")

    def _connect(self):
        if _private_identity(self.path) != self.identity:
            raise ValueError("observer ledger changed")
        return sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=2)

    @staticmethod
    def _meta(c):
        if c.execute("PRAGMA user_version").fetchone() != (1,):
            raise ValueError("observer ledger version differs")
        schema = dict(c.execute("SELECT name,sql FROM sqlite_master WHERE type IN ('table','view','trigger')"))
        if schema != {"meta": META_SQL, "attempts": ATTEMPTS_SQL}:
            raise ValueError("observer ledger schema differs")
        rows = c.execute("SELECT singleton,floor,last_scan FROM meta").fetchall()
        if len(rows) != 1 or rows[0][0] != 1:
            raise ValueError("observer ledger metadata differs")
        _, floor, last = rows[0]
        if type(floor) is not int or type(last) is not int or not 0 <= floor <= last:
            raise ValueError("observer ledger time differs")
        return floor, last

    def floor(self, now: int) -> int | None:
        if self.created:
            return None  # A first activation never backfills prior events.
        with closing(self._connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            floor, last = self._meta(c)
            if now < last:
                return None  # Clock rollback must not replay historical events.
            if now - last > MAX_GAP:
                c.execute("UPDATE meta SET floor=?,last_scan=? WHERE singleton=1", (now, now))
                return None  # No backfill after stopped/unavailable monitoring.
            return floor

    def claim(self, records: list[tuple[str, int, str]], floor: int, now: int):
        """Commit at most one attempt before any transport call."""
        with closing(self._connect()) as c, c:
            c.execute("BEGIN IMMEDIATE")
            actual_floor, last = self._meta(c)
            if actual_floor != floor or now < last or now - last > MAX_GAP:
                return None
            c.execute("UPDATE meta SET last_scan=? WHERE singleton=1", (now,))
            c.execute("DELETE FROM attempts WHERE attempted_at<?", (now - RETENTION,))
            count, day, minute = c.execute(
                "SELECT COUNT(*), COALESCE(SUM(attempted_at>?),0), COALESCE(SUM(attempted_at>?),0) FROM attempts",
                (now - 86400, now - 60),
            ).fetchone()
            if count >= MAX_ATTEMPTS or day >= DAILY_LIMIT or minute >= MINUTE_LIMIT:
                return None
            for record in records:
                if not _valid_record(record, now) or record[1] <= floor:
                    continue
                identifier, stamp, _ = record
                changed = c.execute(
                    "INSERT OR IGNORE INTO attempts VALUES (?,?,?,'attempted')", (identifier, stamp, now)
                ).rowcount
                if changed:
                    return record
        return None

    def finish(self, identifier: str, outcome: str) -> None:
        if outcome not in ("accepted", "unknown"):
            raise ValueError("invalid transport outcome")
        with closing(self._connect()) as c, c:
            self._meta(c)
            c.execute("UPDATE attempts SET outcome=? WHERE event_id=? AND outcome='attempted'",
                      (outcome, identifier))


def run_once(outbox: Path, state: Path, now: int, post) -> str:
    """No phone outbox writes; one bounded real attempt or no report."""
    if outbox == state or outbox.parent != state.parent:
        raise ValueError("distinct private observer files required")
    outbox_identity = _private_identity(outbox)
    if state.exists() and _private_identity(state) == outbox_identity:
        raise ValueError("distinct private observer files required")
    ledger = Ledger(state, now)
    floor = ledger.floor(now)
    if floor is None:
        return "no-event"
    records = _read_records(outbox, floor, now, outbox_identity)
    record = ledger.claim(records, floor, now)
    if record is None:
        return "no-event"
    identifier = record[0]
    outcome = "unknown"
    try:
        post(build_envelope(record, now))
        outcome = "accepted"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException):
        pass  # At most one attempt even if the provider accepted before timeout.
    ledger.finish(identifier, outcome)
    return outcome


def load_transport(path: Path):
    """Only the exact staged, existing relay module; no package or DSN lookup."""
    identity = _private_identity(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        s = os.fstat(f.fileno())
        if (s.st_dev, s.st_ino) != identity:
            raise ValueError("transport source changed")
        data = f.read(64 * 1024 + 1)
    if len(data) > 64 * 1024 or hashlib.sha256(data).hexdigest() != TRANSPORT_SHA:
        raise ValueError("reviewed transport source differs")
    module = types.ModuleType("cafe_fixed_sentry_transport")
    exec(compile(data, "reviewed-error-reports.py", "exec"), module.__dict__)
    if not callable(getattr(module, "_post_sentry", None)):
        raise ValueError("fixed transport unavailable")
    return module._post_sentry


def main() -> int:
    # Disabled means no DB access, initialization, transport import or provider.
    if os.environ.get(ENABLED) != "1":
        print("Mirror Sentry observer disabled.")
        return 0
    try:
        if len(sys.argv) != 1:
            raise ValueError("observer accepts no arguments")
        _private_owner()
        root = Path.home() / ".local/state/cafe-home-remote/notifications"
        lib = Path(__file__).resolve().parent
        transport = load_transport(lib / "error_reports.py")
        result = run_once(root / "outbox.sqlite3", root / "mirror-sentry.sqlite3",
                          int(time.time()), transport)
        print("Mirror Sentry observer: " + result)
        return 0
    except (OSError, ValueError, RuntimeError, sqlite3.Error, ImportError, http.client.HTTPException):
        print("Mirror Sentry observer unavailable.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
