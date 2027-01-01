#!/usr/bin/env python3
"""Create an online SQLite backup plus a copy of backend asset directories."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import time
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import server


# Opt-in automated producer: the copied database defines the closed inventory.
# Published paths are immutable under the API and staged-release cleanup contract.
_COMPONENT = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_MAX_FILES = 4096
_MAX_BYTES = 64 * 1024**3
_BUDGET = 120.0
_DISK_RESERVE = 1024**3


def _deadline(end):
    if time.monotonic() >= end:
        raise TimeoutError("Published backup budget exceeded")


def _component(value):
    if not isinstance(value, str) or value in (".", "..") or not _COMPONENT.fullmatch(value):
        raise ValueError("Invalid published asset component")
    return value


def _published_inventory(db):
    inventory = {}
    total = db.stat().st_size
    if total > _MAX_BYTES:
        raise ValueError("Published backup size limit exceeded")
    def add(parts, size, sha):
        nonlocal total
        parts = tuple(_component(p) for p in parts)
        if (type(size) is not int or size <= 0 or not isinstance(sha, str) or not _SHA.fullmatch(sha)
                or parts in inventory or len(inventory) >= _MAX_FILES):
            raise ValueError("Invalid published asset inventory")
        total += size
        if total > _MAX_BYTES:
            raise ValueError("Published backup size limit exceeded")
        inventory[parts] = (size, sha)
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
        c.execute("PRAGMA query_only=ON")
        for version, size, sha, msize, msha in c.execute(
                "SELECT version,launcher_size,launcher_sha256,module_size,module_sha256 FROM releases"):
            if not server._is_launcher_release_version(version):
                raise ValueError("Invalid published release identity")
            add(("releases", version, "launcher.bin"), size, sha)
            add(("releases", version, "graphics-module.ps1"), msize, msha)
        for name, version, size, sha in c.execute("SELECT tool_name,version,size,sha256 FROM tool_assets"):
            if name != "logihub" or not isinstance(version, str) or not server.TOOL_VERSION.fullmatch(version):
                raise ValueError("Invalid published tool identity")
            add(("tools", name, version, "asset.bin"), size, sha)
    return inventory


def _copy_published(root_fd, destination, parts, size, digest, end):
    _deadline(end)
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        asset_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(asset_fd, "rb") as source:
            before = os.fstat(source.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size != size:
                raise ValueError("Published asset identity differs")
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            h = hashlib.sha256()
            length = 0
            with os.fdopen(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    _deadline(end)
                    length += len(chunk)
                    if length > size:
                        raise ValueError("Published asset length differs")
                    h.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            after = os.fstat(source.fileno())
            identity = lambda e: (e.st_dev, e.st_ino, e.st_size, e.st_mtime_ns, e.st_ctime_ns, e.st_nlink)
            current = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            if length != size or h.hexdigest() != digest or identity(before) != identity(after) or identity(before) != identity(current):
                raise ValueError("Published asset changed or hash differs")
    finally:
        os.close(fd)


def _require_no_sqlite_sidecars(db):
    for suffix in ("-wal", "-shm", "-journal"):
        if os.path.lexists(str(db) + suffix):
            raise ValueError("Published backup has SQLite sidecars")


def _published_copy(source_db, data_dir, destination):
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY") or os.geteuid() <= 0:
        raise ValueError("Published backup requires nonroot Linux")
    end = time.monotonic() + _BUDGET
    if shutil.disk_usage(destination).free < _DISK_RESERVE + source_db.stat().st_size:
        raise ValueError("Published backup disk reserve unavailable")
    root_fd = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        target_db = destination / source_db.name
        with closing(sqlite3.connect(source_db.as_uri() + "?mode=ro", uri=True, timeout=2)) as source, closing(sqlite3.connect(target_db)) as target:
            source.execute("PRAGMA query_only=ON")
            page_size = source.execute("PRAGMA page_size").fetchone()[0]
            def progress(_status, _remaining, total):
                _deadline(end)
                if total * page_size > _MAX_BYTES or shutil.disk_usage(destination).free < _DISK_RESERVE:
                    raise ValueError("Published backup size or disk reserve exceeded")
            source.backup(target, pages=128, progress=progress, sleep=0.1)
            # SQLite backup copies WAL journal mode. Read-only validation of a
            # WAL-mode copy may itself leave sidecars; normalize only the
            # closed candidate while its writable target connection is held.
            if target.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
                raise ValueError("Published backup journal mode differs")
        _require_no_sqlite_sidecars(target_db)
        target_db.chmod(0o600)
        with closing(sqlite3.connect(target_db.as_uri() + "?mode=ro", uri=True, timeout=2)) as c:
            c.execute("PRAGMA query_only=ON")
            c.set_progress_handler(lambda: int(time.monotonic() >= end), 1000)
            if c.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Copied database integrity differs")
        inventory = _published_inventory(target_db)
        if shutil.disk_usage(destination).free < _DISK_RESERVE + sum(size for size, _ in inventory.values()):
            raise ValueError("Published backup disk reserve unavailable")
        for name in ("releases", "tools"):
            (destination / name).mkdir(mode=0o700)
        for parts, (size, digest) in inventory.items():
            _copy_published(root_fd, destination, parts, size, digest, end)
        _deadline(end)
        _require_no_sqlite_sidecars(target_db)
    finally:
        os.close(root_fd)


def create_backup(destination: Path, *, published_only=False) -> Path:
    requested = destination.expanduser().absolute()
    destination = requested.resolve()
    if published_only and requested != destination:
        raise ValueError("Published backup destination must not be symlinked")
    source_db = server._db_path()
    if not source_db.is_file():
        raise ValueError(f"Backend database does not exist: {source_db}")
    raw_data_dir = server._data_dir().absolute()
    data_dir = raw_data_dir.resolve()
    if destination == data_dir or destination in data_dir.parents or data_dir in destination.parents:
        raise ValueError("Backup destination must be outside and separate from the live backend data directory.")
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError(f"Backup destination must be a new or empty directory: {destination}")
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    if published_only:
        entry = destination.lstat()
        if entry.st_uid != os.geteuid() or stat.S_IMODE(entry.st_mode) != 0o700:
            raise ValueError("Published backup destination must be owner-private")
        if (not source_db.is_file() or source_db.absolute().resolve() != source_db.absolute()
                or raw_data_dir != data_dir or source_db.absolute().parent != data_dir):
            raise ValueError("Published backup source is uncertain")
        _published_copy(source_db.absolute(), data_dir, destination)
        return destination

    target_db = destination / source_db.name
    with closing(sqlite3.connect(source_db)) as source, closing(sqlite3.connect(target_db)) as target:
        source.backup(target)

    for asset_dir in ("releases", "tools"):
        source_assets = data_dir / asset_dir
        if source_assets.is_dir():
            shutil.copytree(source_assets, destination / asset_dir, dirs_exist_ok=True)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up the backend SQLite database and published assets.")
    parser.add_argument("destination", type=Path, help="New or empty private backup directory")
    parser.add_argument("--published-only", action="store_true", help="Copy only authoritative published assets from the SQLite snapshot")
    args = parser.parse_args()
    try:
        result = create_backup(args.destination, published_only=args.published_only)
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.error(str(error))
    print(f"Backend backup created at {result}")
    if args.published_only:
        print("Published inventory copied and hash-checked; unpublished staging omitted. Independent completed-snapshot verification still required.")
    else:
        print("For a consistent database and asset snapshot, pause publishing while this command runs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
