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
import socket
import stat
import struct
import threading
import time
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
# Separately provisioned completed snapshots only; never the live data root.
COMPLETED_BACKUP_ROOT = Path("/var/lib/cafelauncher-backup-snapshots")
_COMPLETED_BACKUP_OWNER = 0
_BACKUP_BUDGET_SECONDS = 20.0
_MAX_COMPLETED_WITNESSES = 4096
_SELECTION_LIMIT = 1024
_SELECTION_NAME = re.compile(r"auto-([0-9]{8}T[0-9]{6}Z)-[a-f0-9]{32}\Z")
_SELECTION_AGE_SECONDS = 86400
_SELECTION_MAX_COMPLETION_WINDOW = 3600
BACKUP_AGE = frozenset(("current", "stale", "unknown"))


def _db(path: Path) -> sqlite3.Connection:
    # No initialization, no database creation by a missing-path read.
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)


def _classify_mirror(rows: list) -> str:
    if len(rows) != 1:
        return "unknown"
    generation, mirrored, last_success = rows[0]
    if type(generation) is not int or type(mirrored) is not int or not 0 <= mirrored <= generation:
        return "unknown"
    if generation != mirrored:
        return "lag"
    if not isinstance(last_success, str) or not last_success.endswith("Z"):
        return "unknown"
    try:
        datetime.fromisoformat(last_success[:-1] + "+00:00")
    except ValueError:
        return "unknown"
    return "current"


def _query_mirror(connection: sqlite3.Connection) -> str:
    connection.execute("PRAGMA query_only=ON")
    return _classify_mirror(connection.execute(
        "SELECT generation, mirrored_generation, last_success_utc FROM github_mirror_state WHERE singleton=1"
    ).fetchall())


def mirror_status(backend_db: Path) -> str:
    """Recorded publication evidence, not a fresh remote GitHub fetch."""
    try:
        with closing(_db(backend_db)) as c:
            return _query_mirror(c)
    except (OSError, sqlite3.Error, ValueError):
        return "unknown"


def _backend_mirror_status(backend_db: Path) -> str:
    """Only inside backend's existing DB trust domain, never the collector.

    Existing-file-only mode=rw permits SQLite's normal WAL/SHM coordination
    when idle sidecars are absent. query_only prevents application writes.
    No initialization, new DB, publisher, profile, CFG or JSON reads.
    """
    try:
        with closing(sqlite3.connect(backend_db.absolute().as_uri() + "?mode=rw",
                                     uri=True, timeout=1)) as c:
            return _query_mirror(c)
    except (OSError, sqlite3.Error, ValueError):
        return "unknown"


MIRROR_RPC_PATH = Path("/run/cafelauncher-mirror-health/status.sock")
_RPC_REQUEST = b"CAFE-MIRROR/1 STATUS\n"
_RPC_RESPONSES = {b"CAFE-MIRROR/1 " + s.encode("ascii") + b"\n": s for s in MIRROR}
_RPC_TIMEOUT = 2.0


def _rpc_uid() -> int:
    if not hasattr(socket, "SO_PEERCRED") or not hasattr(os, "geteuid") or os.geteuid() <= 0:
        raise OSError("Nonroot Linux mirror health authority required")
    return os.geteuid()


def _rpc_peer(connection: socket.socket) -> None:
    pid, uid, _gid = struct.unpack("3i", connection.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
    if pid <= 0 or uid != _rpc_uid():
        raise OSError("Unexpected mirror health peer")


def _rpc_parent(path: Path) -> tuple[int, int]:
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise OSError("Mirror IPC parent must be absolute and not symlinked")
    entry = path.parent.lstat()
    if (not stat.S_ISDIR(entry.st_mode) or entry.st_uid != _rpc_uid()
            or entry.st_gid != os.getegid() or stat.S_IMODE(entry.st_mode) != 0o700):
        raise OSError("Mirror IPC parent must be private and backend-owned")
    return entry.st_dev, entry.st_ino


def _rpc_node(path: Path) -> tuple[int, int]:
    entry = path.lstat()
    if (not stat.S_ISSOCK(entry.st_mode) or entry.st_uid != _rpc_uid()
            or entry.st_gid != os.getegid() or stat.S_IMODE(entry.st_mode) != 0o600
            or entry.st_nlink != 1):
        raise OSError("Mirror IPC node must be private and backend-owned")
    return entry.st_dev, entry.st_ino


def _rpc_read(connection: socket.socket, limit: int, deadline: float) -> bytes:
    payload = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Mirror IPC deadline")
        connection.settimeout(remaining)
        chunk = connection.recv(limit + 1 - len(payload))
        if not chunk:
            return bytes(payload)
        payload.extend(chunk)
        if len(payload) > limit:
            raise ValueError("Mirror IPC excess data")


def local_mirror_status(path: Path = MIRROR_RPC_PATH) -> str:
    """Collector only: no DB access, no TCP/public route, no cached evidence."""
    try:
        directory, inode = _rpc_parent(path), _rpc_node(path)
        deadline = time.monotonic() + _RPC_TIMEOUT
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(_RPC_TIMEOUT)
            connection.connect(str(path))
            _rpc_peer(connection)
            if (_rpc_parent(path), _rpc_node(path)) != (directory, inode):
                return "unknown"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "unknown"
            connection.settimeout(remaining)
            connection.sendall(_RPC_REQUEST)
            connection.shutdown(socket.SHUT_WR)
            result = _rpc_read(connection, max(map(len, _RPC_RESPONSES)), deadline)
        if (_rpc_parent(path), _rpc_node(path)) != (directory, inode):
            return "unknown"
        return _RPC_RESPONSES.get(result, "unknown")
    except (OSError, ValueError, RuntimeError, TypeError, struct.error):
        return "unknown"


class MirrorHealthSocket:
    """Optional same-UID Linux IPC owned by the existing backend process."""

    def __init__(self, path: Path, backend_db: Path):
        self.path, self.backend_db = path, backend_db
        self.directory = _rpc_parent(path)
        self.identity = None
        self.stopped = threading.Event()
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            # Never remove an orphan, other socket or unexpected file.
            try:
                path.lstat()
            except FileNotFoundError:
                pass
            else:
                raise OSError("Mirror IPC path already exists")
            self.listener.bind(str(path))
            created = path.lstat()
            self.identity = (created.st_dev, created.st_ino)
            # The parent is mode 0700 before bind; chmod cannot expose clients.
            if _rpc_parent(path) != self.directory or not stat.S_ISSOCK(created.st_mode) or created.st_uid != _rpc_uid():
                raise OSError("Mirror IPC ownership changed")
            os.chmod(path, 0o600)
            if _rpc_node(path) != self.identity:
                raise OSError("Mirror IPC identity changed")
            self.listener.listen(2)
            self.listener.settimeout(0.25)
        except BaseException:
            self.close()
            raise

    def _handle(self, connection: socket.socket) -> None:
        try:
            deadline = time.monotonic() + _RPC_TIMEOUT
            _rpc_peer(connection)
            if (_rpc_parent(self.path), _rpc_node(self.path)) != (self.directory, self.identity):
                return
            if _rpc_read(connection, len(_RPC_REQUEST), deadline) != _RPC_REQUEST:
                return
            # A fixed operation, no caller path, SQL, profile or parameters.
            status = _backend_mirror_status(self.backend_db)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (_rpc_parent(self.path), _rpc_node(self.path)) != (self.directory, self.identity):
                return
            connection.settimeout(remaining)
            connection.sendall(b"CAFE-MIRROR/1 " + status.encode("ascii") + b"\n")
        except (OSError, ValueError, RuntimeError, TypeError, struct.error):
            return

    def serve(self) -> None:
        while not self.stopped.is_set():
            try:
                connection, _address = self.listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with connection:
                self._handle(connection)

    def close(self) -> None:
        self.stopped.set()
        self.listener.close()
        if self.identity is not None:
            try:
                current = self.path.lstat()
                if (_rpc_parent(self.path) == self.directory and stat.S_ISSOCK(current.st_mode)
                        and current.st_uid == _rpc_uid()
                        and (current.st_dev, current.st_ino) == self.identity):
                    self.path.unlink()
            except (OSError, RuntimeError, ValueError):
                pass


def collect_local_mirror(now: int, backup_dir: Path | None = None) -> dict:
    if type(now) is not int or now < 0:
        raise ValueError("invalid observation time")
    return {"version": VERSION, "observed_at": now,
            "mirror": local_mirror_status(), "backup": completed_backup_status(backup_dir)}


def _component(value: object) -> bool:
    return isinstance(value, str) and value not in (".", "..") and SAFE_COMPONENT.fullmatch(value) is not None


def _completed_entry(path: Path, directory: bool) -> tuple[int, int, int, int, int]:
    """Root-owned, group-read-only closed backup trust domain (Linux only)."""
    _rpc_uid()  # This policy is for the nonroot backend service only.
    entry = path.lstat()
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected_type(entry.st_mode) or entry.st_uid != _COMPLETED_BACKUP_OWNER
            or entry.st_gid != os.getegid()
            or stat.S_IMODE(entry.st_mode) != (0o750 if directory else 0o640)
            or (not directory and entry.st_nlink != 1)):
        raise ValueError("Completed backup path is uncertain")
    return entry.st_dev, entry.st_ino, entry.st_size, entry.st_mtime_ns, entry.st_ctime_ns


def _completed_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("Completed backup verification budget exceeded")


def _remember_completed(witnesses: dict, path: Path, directory: bool, entry) -> None:
    witness = directory, entry
    if path in witnesses:
        if witnesses[path] != witness:
            raise ValueError("Completed backup witness changed")
    else:
        if len(witnesses) >= _MAX_COMPLETED_WITNESSES:
            raise ValueError("Completed backup witness limit exceeded")
        witnesses[path] = witness


def _revalidate_completed(witnesses: dict, deadline: float) -> None:
    for path, (directory, expected) in witnesses.items():
        _completed_deadline(deadline)
        try:
            actual = _completed_entry(path, directory)
        except FileNotFoundError:
            actual = None
        if actual != expected:
            raise ValueError("Completed backup witness changed")


def _asset_matches(root: Path, components: tuple[str, ...], size: object, digest: object,
                   deadline: float | None = None, witnesses: dict | None = None) -> bool:
    if type(size) is not int or size < 0 or not isinstance(digest, str) or not HEX.fullmatch(digest):
        return False
    if not all(_component(p) for p in components):
        return False
    _completed_deadline(deadline)
    path = root
    for index, component in enumerate(components):
        path /= component
        directory = index != len(components) - 1
        try:
            st = path.lstat()
        except FileNotFoundError:
            if witnesses is not None:
                _remember_completed(witnesses, path, directory, None)
            return False
        if stat.S_ISLNK(st.st_mode):
            raise ValueError("Backup asset path is uncertain")
        expected_type = stat.S_ISREG if index == len(components) - 1 else stat.S_ISDIR
        if deadline is not None:
            closed = _completed_entry(path, directory)
            if closed[:2] != (st.st_dev, st.st_ino):
                raise ValueError("Completed backup asset changed")
            if witnesses is not None:
                _remember_completed(witnesses, path, directory, closed)
        elif not expected_type(st.st_mode):
            return False
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        held = os.fstat(stream.fileno())
        if (held.st_dev, held.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(held.st_mode):
            raise ValueError("Backup asset changed during verification")
        if deadline is not None and (held.st_dev, held.st_ino, held.st_size,
                held.st_mtime_ns, held.st_ctime_ns) != closed:
            raise ValueError("Completed backup asset changed")
        h = hashlib.sha256()
        read = 0
        if held.st_size == size:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                _completed_deadline(deadline)
                read += len(chunk)
                if read > size:
                    break
                h.update(chunk)
        _completed_deadline(deadline)
        if deadline is not None:
            final = os.fstat(stream.fileno())
            if (_completed_entry(path, False) != closed or (final.st_dev, final.st_ino,
                    final.st_size, final.st_mtime_ns, final.st_ctime_ns) != closed):
                raise ValueError("Completed backup asset changed")
        return held.st_size == size and read == size and h.hexdigest() == digest


def _verify_backup(root: Path, db: Path, deadline: float | None = None,
                   witnesses: dict | None = None) -> str:
    # immutable is allowed ONLY for a separately provisioned closed static copy.
    # The live backend database is never opened by this branch.
    connection = (_db(db) if deadline is None else
                  sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True, timeout=1))
    with closing(connection) as c:
        if deadline is not None:
            c.execute("PRAGMA query_only=ON")
            c.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        c.execute("BEGIN")
        if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            return "failed"
        releases = c.execute("SELECT version,launcher_size,launcher_sha256,module_size,module_sha256 FROM releases")
        for version, ls, lh, ms, mh in releases:
            if not _asset_matches(root, ("releases", version, "launcher.bin"), ls, lh, deadline, witnesses):
                return "failed"
            if not _asset_matches(root, ("releases", version, "graphics-module.ps1"), ms, mh, deadline, witnesses):
                return "failed"
        tools = c.execute("SELECT tool_name,version,size,sha256 FROM tool_assets")
        for name, version, size, digest in tools:
            if not _asset_matches(root, ("tools", name, version, "asset.bin"), size, digest, deadline, witnesses):
                return "failed"
    _completed_deadline(deadline)
    return "verified"


def completed_backup_status(backup_dir: Path | None) -> str:
    """Local-RPC companion: inspect only a closed, explicitly selected snapshot.

    The independently provisioned fixed root and a direct child are root-owned
    with backend-group read/traverse only. No live DB path or credentials are
    required. Uncertain authority, sidecars, time budget, or changing evidence
    are Unknown, never an invented failure or recovery.
    """
    if backup_dir is None:
        return "unknown"
    try:
        root = COMPLETED_BACKUP_ROOT
        if (not backup_dir.is_absolute() or backup_dir.parent != root
                or not _component(backup_dir.name) or root.resolve() != root
                or backup_dir.resolve() != backup_dir):
            return "unknown"
        root_id = _completed_entry(root, True)
        snap_id = _completed_entry(backup_dir, True)
        db = backup_dir / "cafelauncher.sqlite3"
        deadline = time.monotonic() + _BACKUP_BUDGET_SECONDS
        def no_sidecars():
            for suffix in ("-wal", "-shm", "-journal"):
                try:
                    db.with_name(db.name + suffix).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("Completed backup has SQLite sidecars")
        def unchanged():
            _completed_deadline(deadline)
            no_sidecars()
            if (_completed_entry(root, True) != root_id
                    or _completed_entry(backup_dir, True) != snap_id):
                raise ValueError("Completed backup changed")
        no_sidecars()
        try:
            db_id = _completed_entry(db, False)
        except FileNotFoundError:
            unchanged()
            return "failed"  # Selected, trusted snapshot is missing its DB.
        witnesses = {}
        try:
            result = _verify_backup(backup_dir, db, deadline, witnesses)
        except sqlite3.DatabaseError as error:
            code = getattr(error, "sqlite_errorcode", 0) & 255
            if code not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
            result = "failed"
        _revalidate_completed(witnesses, deadline)
        unchanged()
        if _completed_entry(db, False) != db_id:
            return "unknown"
        _completed_deadline(deadline)
        return result
    except (OSError, ValueError, TypeError, sqlite3.Error, RuntimeError):
        return "unknown"


def _read_selection_receipt(path: Path) -> tuple[bytes, tuple]:
    before = _completed_entry(path, False)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        held = os.fstat(f.fileno())
        identity = (held.st_dev, held.st_ino, held.st_size, held.st_mtime_ns, held.st_ctime_ns)
        if (identity != before or held.st_uid != _COMPLETED_BACKUP_OWNER
                or held.st_gid != os.getegid() or stat.S_IMODE(held.st_mode) != 0o640
                or not stat.S_ISREG(held.st_mode) or held.st_nlink != 1):
            raise ValueError("Completed backup receipt changed")
        raw = f.read(_SELECTION_LIMIT + 1)
    if len(raw) > _SELECTION_LIMIT or _completed_entry(path, False) != before:
        raise ValueError("Completed backup receipt changed")
    return raw, before


def _selection_receipt(raw: bytes, now: int) -> dict:
    data = json.loads(raw.decode("ascii"))
    keys = {"version", "snapshot", "completed_at", "snapshot_dev", "snapshot_inode",
            "db_dev", "db_inode"}
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError("Invalid completed backup receipt")
    canonical = (json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")
    if raw != canonical:
        raise ValueError("Noncanonical completed backup receipt")
    if (type(data["version"]) is not int or data["version"] != 1
            or type(data["completed_at"]) is not int or not 0 <= data["completed_at"] <= now
            or not isinstance(data["snapshot"], str)):
        raise ValueError("Invalid completed backup receipt")
    match = _SELECTION_NAME.fullmatch(data["snapshot"])
    if match is None:
        raise ValueError("Invalid automated snapshot name")
    started = datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ")
    from datetime import timezone
    started = int(started.replace(tzinfo=timezone.utc).timestamp())
    if not 0 <= data["completed_at"] - started <= _SELECTION_MAX_COMPLETION_WINDOW:
        raise ValueError("Invalid completed backup time")
    for name in ("snapshot_dev", "snapshot_inode", "db_dev", "db_inode"):
        if type(data[name]) is not int or not 0 <= data[name] < 2**64:
            raise ValueError("Invalid completed backup identity")
    if not data["snapshot_inode"] or not data["db_inode"]:
        raise ValueError("Invalid completed backup identity")
    return data


def selected_backup_status(now: int) -> tuple[str, str]:
    """Read an explicitly committed, root-owned selection and verified completion.

    Only the immutable snapshot selector crosses this boundary; receipt timestamps
    describe real completion, not current verification or file modification time.
    The eventual writer must independently verify and seal before publishing.
    """
    if type(now) is not int or now < 0:
        return "unknown", "unknown"
    try:
        root = COMPLETED_BACKUP_ROOT
        if root.resolve() != root:
            raise ValueError("Unsafe backup root")
        _completed_entry(root, True)
        selection = root / "selected.json"
        selected = _read_selection_receipt(selection)
        data = _selection_receipt(selected[0], now)
        snapshot = root / data["snapshot"]
        if snapshot.resolve() != snapshot:
            raise ValueError("Unsafe selected snapshot")
        proof = snapshot / "completion.json"
        completed = _read_selection_receipt(proof)
        if completed[0] != selected[0]:
            raise ValueError("Backup selection and completion differ")
        db = snapshot / "cafelauncher.sqlite3"
        def identity_matches():
            return (_completed_entry(snapshot, True)[:2] == (data["snapshot_dev"], data["snapshot_inode"])
                    and _completed_entry(db, False)[:2] == (data["db_dev"], data["db_inode"]))
        if not identity_matches():
            raise ValueError("Selected backup identity differs")
        result = completed_backup_status(snapshot)
        if (not identity_matches() or _read_selection_receipt(selection) != selected
                or _read_selection_receipt(proof) != completed):
            raise ValueError("Selected backup changed during verification")
        age = "stale" if now - data["completed_at"] > _SELECTION_AGE_SECONDS else "current"
        return result, age
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        return "unknown", "unknown"


def collect_selected_mirror(now: int) -> dict:
    if type(now) is not int or now < 0:
        raise ValueError("invalid observation time")
    mirror = local_mirror_status()
    backup, age = selected_backup_status(now)
    return {"version": 2, "observed_at": now, "mirror": mirror, "backup": backup,
            "backup_age": age}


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
        return _verify_backup(root, db)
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
    if not isinstance(value, dict) or type(value.get("version")) is not int:
        raise ValueError("invalid health projection")
    keys = {"version", "observed_at", "mirror", "backup"}
    if value["version"] == 2:
        keys.add("backup_age")
    elif value["version"] != VERSION:
        raise ValueError("invalid health version")
    if set(value) != keys:
        raise ValueError("invalid health projection")
    if value["version"] == 2 and (not isinstance(value["backup_age"], str) or value["backup_age"] not in BACKUP_AGE):
        raise ValueError("invalid backup age status")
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
            ("backup", True): ("Backup verification recovered", "At last check, the selected backup passed integrity verification."),
            ("backup_age", False): ("Backup is overdue", "At last check, the selected completed backup was more than 24 hours old."),
            ("backup_age", True): ("Backup is current again", "At last check, the selected completed backup was no more than 24 hours old.")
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

    def _observe_backup_age(self, c, p, stamp):
        # A new consumer first establishes genuine current evidence. Initial
        # stale/Unknown evidence does not invent a historical incident.
        row = c.execute("SELECT last_stamp,since,active FROM health_state WHERE name='backup_age'").fetchone()
        if p["version"] == 1 and row is None:
            return  # Ordinary/static v1 adds no age state or notification.
        last, armed, active = row if row else (-1, None, 0)
        if stamp <= last:
            return
        status = p.get("backup_age", "unknown")
        if status == "current":
            armed = stamp
            if active:
                self._queue(c, "backup_age", True, stamp)
                active = 0
        elif status == "stale":
            if armed is not None and not active:
                self._queue(c, "backup_age", False, stamp)
                active = 1
        else:
            # Unknown or rollback to v1 cannot confirm recovery or stale age.
            # Keep the previously established baseline/active incident, but
            # discard undelivered age transitions that may be stale.
            c.execute("DELETE FROM health_pending WHERE name='backup_age'")
        c.execute("INSERT OR REPLACE INTO health_state VALUES (?,?,?,?)",
                  ("backup_age", stamp, armed, active))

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
            self._observe_backup_age(c, p, stamp)

        # Delivery is outside the observation transaction; the stable event key
        # makes retry after crash/uncertain enqueue safe at the destination.
        return self._drain(enqueue, now, allow_age=p.get("backup_age") in ("current", "stale"))

    def _drain(self, enqueue, now: int, allow_age=False) -> int:
        with closing(sqlite3.connect(self.state_path)) as c:
            pending = c.execute("SELECT event_key,title,body FROM health_pending WHERE stamp>? AND stamp<=? AND (name!='backup_age' OR ?) ORDER BY rowid LIMIT 32", (now-PENDING_TTL, now, int(allow_age))).fetchall()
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
    parser = argparse.ArgumentParser(description="Project or consume private backend health evidence")
    commands = parser.add_subparsers(dest="command", required=True)
    project = commands.add_parser("project")
    mirror_source = project.add_mutually_exclusive_group(required=True)
    mirror_source.add_argument("--backend-db", type=Path)
    mirror_source.add_argument("--mirror-local-rpc", action="store_true")
    backup_source = project.add_mutually_exclusive_group()
    backup_source.add_argument("--backup-dir", type=Path)
    backup_source.add_argument("--backup-selection", action="store_true")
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
            if args.backup_selection:
                if not args.mirror_local_rpc:
                    raise ValueError("Selected backup requires local mirror RPC")
                p = collect_selected_mirror(now)
            elif args.mirror_local_rpc:
                p = collect_local_mirror(now, args.backup_dir)
            else:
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
