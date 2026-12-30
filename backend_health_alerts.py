"""Read-only backend health evidence and owner-side durable notification producer.

The collector runs in the existing backend trust domain. Only the closed
status projection crosses to Home Remote; neither DB nor backup permissions
are widened. No background service, network, restore or deployment is enabled
by importing this module.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from datetime import datetime
import uuid
from pathlib import Path
from contextlib import closing

VERSION = 1
MAX_PROJECTION = 512
MAX_PENDING = 256
PENDING_TTL = 300
MIRROR = frozenset(("current", "lag", "unknown"))
BACKUP = frozenset(("verified", "failed", "unknown"))
SAFE_COMPONENT = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")


def _db(path: Path) -> sqlite3.Connection:
    # No initialization, no database creation by a missing-path read.
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)


def mirror_status(backend_db: Path) -> str:
    """Compare durable generations from the existing successful mirror recorder.

    This is recorded publication evidence, not a fresh remote GitHub fetch.
    Unknown/ahead or malformed evidence cannot be reported as current.
    """
    try:
        with closing(_db(backend_db)) as c:
            rows = c.execute("SELECT generation, mirrored_generation, last_success_utc FROM github_mirror_state WHERE singleton=1").fetchall()
        if len(rows) != 1:
            return "unknown"
        generation, mirrored, last_success = rows[0]
        if type(generation) is not int or type(mirrored) is not int or not 0 <= mirrored <= generation:
            return "unknown"
        if generation != mirrored:
            return "lag"
        if not isinstance(last_success, str) or not last_success.endswith("Z"):
            return "unknown"
        datetime.fromisoformat(last_success[:-1] + "+00:00")
        return "current"
    except (OSError, sqlite3.Error, ValueError):
        return "unknown"


def _component(value: object) -> bool:
    return isinstance(value, str) and value not in (".", "..") and SAFE_COMPONENT.fullmatch(value) is not None


def _asset_matches(root: Path, components: tuple[str, ...], size: object, digest: object) -> bool:
    if type(size) is not int or size < 0 or not isinstance(digest, str) or not HEX.fullmatch(digest):
        return False
    if not all(_component(p) for p in components):
        return False
    path = root
    for index, component in enumerate(components):
        path /= component
        try:
            st = path.lstat()
        except FileNotFoundError:
            return False
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("Backup asset path is uncertain")
        expected_type = stat.S_ISREG if index == len(components) - 1 else stat.S_ISDIR
        if not expected_type(st.st_mode):
            return False
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        held = os.fstat(stream.fileno())
        if (held.st_dev, held.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(held.st_mode):
            raise ValueError("Backup asset changed during verification")
        if held.st_size != size:
            return False
        h = hashlib.sha256()
        read = 0
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            read += len(chunk)
            if read > size:
                return False
            h.update(chunk)
        return read == size and h.hexdigest() == digest


def backup_status(backup_dir: Path | None) -> str:
    """Independently check the operator-selected completed backup, never restore it.

    No selected backup is Unknown. Use a private, immutable completed copy from
    a publishing-paused snapshot, not a live or in-progress backup directory.
    Checks integrity and every release/tool asset recorded in that copied DB.
    """
    if backup_dir is None:
        return "unknown"
    try:
        root = backup_dir.absolute()
        if not stat.S_ISDIR(root.lstat().st_mode):
            return "unknown"
        db = root / "cafelauncher.sqlite3"
        try:
            db_mode = db.lstat().st_mode
        except FileNotFoundError:
            return "failed"
        if stat.S_ISLNK(db_mode):
            return "unknown"
        if not stat.S_ISREG(db_mode):
            return "failed"
        with closing(_db(db)) as c:
            c.execute("BEGIN")
            if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                return "failed"
            releases = c.execute("SELECT version,launcher_size,launcher_sha256,module_size,module_sha256 FROM releases")
            for version, ls, lh, ms, mh in releases:
                if not _asset_matches(root, ("releases", version, "launcher.bin"), ls, lh):
                    return "failed"
                if not _asset_matches(root, ("releases", version, "graphics-module.ps1"), ms, mh):
                    return "failed"
            tools = c.execute("SELECT tool_name,version,size,sha256 FROM tool_assets")
            for name, version, size, digest in tools:
                if not _asset_matches(root, ("tools", name, version, "asset.bin"), size, digest):
                    return "failed"
        return "verified"
    except sqlite3.DatabaseError as e:
        # SQLITE_CORRUPT/NOTADB are genuine observed integrity failures.
        code = getattr(e, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            return "failed"
        return "unknown"
    except (OSError, ValueError, TypeError):
        return "unknown"


def collect(backend_db: Path, backup_dir: Path | None, now: int) -> dict:
    if type(now) is not int or now < 0:
        raise ValueError("invalid observation time")
    # Do not accidentally advertise the live database as a backup.
    if backup_dir is not None:
        try:
            if backend_db.samefile(backup_dir / "cafelauncher.sqlite3"):
                backup_dir = None
        except OSError:
            pass
    return {"version": VERSION, "observed_at": now,
            "mirror": mirror_status(backend_db), "backup": backup_status(backup_dir)}


def validate_projection(value: object, now: int, max_age: int = 120) -> dict:
    if not isinstance(value, dict) or set(value) != {"version", "observed_at", "mirror", "backup"}:
        raise ValueError("invalid health projection")
    if type(value["version"]) is not int or value["version"] != VERSION:
        raise ValueError("invalid health version")
    stamp = value["observed_at"]
    if type(now) is not int or type(stamp) is not int or not 0 <= stamp <= now or now - stamp > max_age:
        raise ValueError("stale health observation")
    if not isinstance(value["mirror"], str) or value["mirror"] not in MIRROR:
        raise ValueError("invalid mirror status")
    if not isinstance(value["backup"], str) or value["backup"] not in BACKUP:
        raise ValueError("invalid backup status")
    return value


def write_projection(path: Path, data: dict, now: int) -> None:
    """Atomically expose only the enum/timestamp record, in pre-provisioned directory.

    Operator controls directory and group/ACL; no chown/chmod of existing
    objects, directory creation, privilege grant or service installation.
    """
    data = validate_projection(data, now)
    path = path.absolute()
    parent = path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise ValueError("projection parent invalid")
    st = parent.stat()
    if st.st_uid != os.geteuid() or st.st_mode & 0o022:
        raise ValueError("projection directory not privately writable")
    if path.is_symlink():
        raise ValueError("projection target invalid")
    if path.exists():
        old = path.stat()
        if not stat.S_ISREG(old.st_mode) or old.st_uid != os.geteuid() or old.st_nlink != 1:
            raise ValueError("projection target invalid")
    fd, tmp = tempfile.mkstemp(prefix=".health-", dir=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o640)
            stream.write(json.dumps(data, separators=(",", ":"), sort_keys=True).encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_projection(path: Path, expected_uid: int, now: int, max_age: int = 120) -> dict:
    """Read bounded closed metadata only; refuse unknown publisher or stale data."""
    parent = path.absolute().parent
    st = parent.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != expected_uid or st.st_mode & 0o022:
        raise ValueError("unsafe health projection parent")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != expected_uid or st.st_nlink != 1 or st.st_mode & 0o022:
            raise ValueError("unsafe health projection")
        raw = stream.read(MAX_PROJECTION + 1)
    if len(raw) > MAX_PROJECTION:
        raise ValueError("health projection too large")
    def no_duplicate(pairs):
        result = {}
        for key, val in pairs:
            if key in result:
                raise ValueError("duplicate health projection key")
            result[key] = val
        return result
    return validate_projection(json.loads(raw, object_pairs_hook=no_duplicate), now, max_age)


class HealthMonitor:
    """Owner-side persistent incident tracking and crash-safe notification handoff.

    Best effort: a pending alert discarded after expiry or unavailable evidence
    is not replayed during the same persistent incident, because its prior
    enqueue could have committed just before a crash. A later confirmed recovery
    and a new incident are distinct transitions.
    """
    def __init__(self, state_path: Path, lag_seconds: int = 300, max_gap: int = 120):
        if type(lag_seconds) is not int or lag_seconds < 1 or type(max_gap) is not int or max_gap < 1:
            raise ValueError("invalid health thresholds")
        path = Path(state_path).absolute()
        parent = path.parent.lstat()
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise PermissionError("Health DB directory is not private")
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1 or stat.S_IMODE(st.st_mode) != 0o600:
                raise PermissionError("Health DB is not private")
        finally:
            os.close(fd)
        self.state_path = path
        self.lag_seconds = lag_seconds
        self.max_gap = max_gap
        with closing(sqlite3.connect(self.state_path)) as c, c:
            c.execute("CREATE TABLE IF NOT EXISTS health_state (name TEXT PRIMARY KEY, last_stamp INTEGER NOT NULL, since INTEGER, active INTEGER NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS health_pending (event_key TEXT PRIMARY KEY,name TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,stamp INTEGER NOT NULL)")

    @staticmethod
    def _queue(c, name, recovery, stamp):
        messages = {
            ("mirror", False): ("GitHub fallback behind", "At last check, the backend recorded a persistent mirror generation gap."),
            ("mirror", True): ("GitHub fallback caught up", "At last check, the recorded mirror generation matched the backend."),
            ("backup", False): ("Backup verification failed", "At last check, the selected backup did not pass integrity verification."),
            ("backup", True): ("Backup verification recovered", "At last check, the selected backup passed integrity verification.")
        }
        title, body = messages[(name, recovery)]
        # A newer confirmed incident transition supersedes an unqueued
        # earlier one for the same subject. An uncertain accepted enqueue
        # retains its independent idempotency record in the delivery store.
        c.execute("DELETE FROM health_pending WHERE name=?", (name,))
        if c.execute("SELECT COUNT(*) FROM health_pending").fetchone()[0] >= MAX_PENDING:
            raise RuntimeError("health notification queue capacity exceeded")
        c.execute("INSERT INTO health_pending VALUES (?,?,?,?,?)",
                  ("health:" + name + ":" + uuid.uuid4().hex, name, title, body, stamp))

    def observe(self, projection: dict, now: int, enqueue) -> int:
        p = validate_projection(projection, now, self.max_gap)
        # Process fresh evidence before draining: a newer transition can
        # supersede a stale unqueued event instead of notifying both.
        stamp = p["observed_at"]
        with closing(sqlite3.connect(self.state_path)) as c, c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM health_pending WHERE stamp>? OR stamp<=?", (now, now-PENDING_TTL))
            for name, bad, good in (("mirror", "lag", "current"), ("backup", "failed", "verified")):
                row = c.execute("SELECT last_stamp,since,active FROM health_state WHERE name=?", (name,)).fetchone()
                last, since, active = row if row else (-1, None, 0)
                if stamp <= last:
                    continue
                status = p[name]
                if status == bad:
                    if since is None or stamp - last > self.max_gap:
                        since = stamp
                    if not active and (name == "backup" or stamp - since >= self.lag_seconds):
                        self._queue(c, name, False, stamp)
                        active = 1
                elif status == good:
                    since = None
                    if active:
                        self._queue(c, name, True, stamp)
                        active = 0
                else:
                    since = None  # Unknown cannot be a recovery or continuous lag.
                    c.execute("DELETE FROM health_pending WHERE name=?", (name,))
                c.execute("INSERT OR REPLACE INTO health_state VALUES (?,?,?,?)", (name, stamp, since, active))

        # Delivery is outside the observation transaction; the stable event key
        # makes retry after crash/uncertain enqueue safe at the destination.
        return self._drain(enqueue, now)

    def _drain(self, enqueue, now: int) -> int:
        with closing(sqlite3.connect(self.state_path)) as c:
            pending = c.execute("SELECT event_key,title,body FROM health_pending WHERE stamp>? AND stamp<=? ORDER BY rowid LIMIT 32", (now-PENDING_TTL, now)).fetchall()
        sent = 0
        for key, title, body in pending:
            enqueue(key, kind="health", title=title, body=body, url="/?view=activity")
            with closing(sqlite3.connect(self.state_path)) as c, c:
                c.execute("DELETE FROM health_pending WHERE event_key=?", (key,))
            sent += 1
        return sent


def _load_notification_store():
    """Load only a reviewed relative sibling, without adding any import search path."""
    import importlib.util
    here = Path(__file__).resolve().parent
    candidates = (here / "notification_delivery.py", here / "home-remote" / "notification_delivery.py")
    paths = [p for p in candidates if p.exists() or p.is_symlink()]
    if len(paths) != 1 or not paths[0].is_file() or paths[0].is_symlink() or paths[0].parent.is_symlink():
        raise ValueError("Reviewed notification module unavailable")
    spec = importlib.util.spec_from_file_location("cafe_notification_delivery", paths[0])
    if spec is None or spec.loader is None:
        raise ValueError("Reviewed notification module unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if getattr(module, "NOTIFICATION_API_VERSION", None) != 1:
        raise ValueError("Unsupported notification module")
    return module.NotificationStore


def main(argv=None) -> int:
    """Explicit one-shot collector or owner-side enqueue; no sender or network."""
    import argparse
    import time
    parser = argparse.ArgumentParser(description="Project or consume private backend health evidence")
    commands = parser.add_subparsers(dest="command", required=True)
    project = commands.add_parser("project")
    project.add_argument("--backend-db", required=True, type=Path)
    project.add_argument("--backup-dir", type=Path)
    project.add_argument("--projection", required=True, type=Path)
    consume = commands.add_parser("consume")
    consume.add_argument("--projection", required=True, type=Path)
    consume.add_argument("--publisher-uid", required=True, type=int)
    consume.add_argument("--state-db", required=True, type=Path)
    consume.add_argument("--notification-db", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        now = int(time.time())
        if args.command == "project":
            p = collect(args.backend_db, args.backup_dir, now)
            write_projection(args.projection, p, int(time.time()))
            print("Backend health projection written.")
        else:
            p = read_projection(args.projection, args.publisher_uid, now)
            state = args.state_db.absolute()
            notifications = args.notification_db.absolute()
            if state.resolve() == notifications.resolve() or state.resolve() == args.projection.resolve() or notifications.resolve() == args.projection.resolve():
                raise ValueError("Health state, notification DB and projection must be distinct")
            monitor = HealthMonitor(state)
            store = _load_notification_store()(notifications)
            monitor.observe(p, now, store.enqueue)
            print("Backend health projection consumed.")
    except (OSError, ValueError, sqlite3.Error, RuntimeError, ImportError):
        print("Backend health projection unavailable.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
