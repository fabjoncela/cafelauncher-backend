"""Isolated review-only storage for a future authenticated Starter epoch ledger.

No production caller, authentication, issuer mint, endpoint, or authorization.
The caller must independently authenticate exact intent and current pair/owner;
the typed input is an integration contract, not evidence that it did so.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ZERO = "0" * 64
MAX_EPOCH = 2**31 - 1
MAX_EVENTS = 4096
APPLICATION_ID = 0x43414645
SCHEMA_VERSION = 1
_SCHEMA = {
    "ledger_domain": """CREATE TABLE ledger_domain (domain TEXT NOT NULL PRIMARY KEY)""",
    "ledger_events": """CREATE TABLE ledger_events (epoch INTEGER PRIMARY KEY, operation TEXT NOT NULL UNIQUE, receipt BLOB NOT NULL, digest TEXT NOT NULL UNIQUE)""",
    "domain_no_insert": """CREATE TRIGGER domain_no_insert BEFORE INSERT ON ledger_domain BEGIN SELECT RAISE(ABORT,'immutable domain'); END""",
    "domain_no_update": """CREATE TRIGGER domain_no_update BEFORE UPDATE ON ledger_domain BEGIN SELECT RAISE(ABORT,'immutable domain'); END""",
    "domain_no_delete": """CREATE TRIGGER domain_no_delete BEFORE DELETE ON ledger_domain BEGIN SELECT RAISE(ABORT,'immutable domain'); END""",
    "events_no_replace": """CREATE TRIGGER events_no_replace BEFORE INSERT ON ledger_events WHEN EXISTS(SELECT 1 FROM ledger_events WHERE epoch=NEW.epoch OR operation=NEW.operation OR digest=NEW.digest) BEGIN SELECT RAISE(ABORT,'append only'); END""",
    "events_no_update": """CREATE TRIGGER events_no_update BEFORE UPDATE ON ledger_events BEGIN SELECT RAISE(ABORT,'append only'); END""",
    "events_no_delete": """CREATE TRIGGER events_no_delete BEFORE DELETE ON ledger_events BEGIN SELECT RAISE(ABORT,'append only'); END""",
}
_SCOPE = {"owner", "issuer", "root", "pair"}
_IMAGE = {"sha256", "source", "release"}
_INTENT = {"schema", "operation", "kind", "scope", "expected_epoch",
           "expected_receipt", "expected_controller", "candidate",
           "inventory", "compatibility", "proof", "consent"}
_RECEIPT = {"schema", "epoch", "intent", "controller", "high_water"}
_KIND = {"seed", "advance", "rollback", "tombstone"}


class Conflict(ValueError):
    pass


class Unknown(ValueError):
    pass


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _unique(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Conflict("duplicate field")
        out[k] = v
    return out


def _decode(raw, fields, limit=8192):
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise Conflict("invalid bytes")
    try:
        # All reviewed fields are ASCII, and raw bytes must be canonical.
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=_unique,
                         parse_constant=lambda _: (_ for _ in ()).throw(Conflict("constant")))
        if type(obj) is not dict or set(obj) != fields or canonical(obj) != raw:
            raise Conflict("noncanonical fields")
        return obj
    except (ValueError, UnicodeError, TypeError, RecursionError) as exc:
        raise Conflict("malformed fields") from exc


def _hex(value, n=64, *, zero=False):
    if type(value) is not str or not re.fullmatch(r"[0-9a-f]{%d}" % n, value):
        raise Conflict("invalid digest")
    if not zero and value == "0" * n:
        raise Conflict("zero digest")


def _int(value, lo, hi):
    if type(value) is not int or not lo <= value <= hi:
        raise Conflict("invalid integer")


def _scope(value):
    if type(value) is not dict or set(value) != _SCOPE:
        raise Conflict("invalid scope")
    sid = value["owner"]
    if type(sid) is not str or not re.fullmatch(r"S-1-5-21-(?:[1-9][0-9]{0,9}-){3}[1-9][0-9]{0,9}", sid):
        raise Conflict("invalid owner")
    if any(int(n) > 2**32 - 1 for n in sid.split("-")[4:]):
        raise Conflict("invalid owner")
    for field in ("issuer", "root", "pair"):
        _hex(value[field])


def _version(value):
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}\.[1-9][0-9]{0,8}", value):
        raise Conflict("invalid release")
    y, m, d, rev = map(int, value.split("."))
    try:
        date(y, m, d)
    except ValueError as exc:
        raise Conflict("invalid release date") from exc
    return y, m, d, rev


def _image(value):
    if type(value) is not dict or set(value) != _IMAGE:
        raise Conflict("invalid image")
    _hex(value["sha256"])
    _hex(value["source"], 40)
    _version(value["release"])


def _intent(raw):
    d = _decode(raw, _INTENT)
    _int(d["schema"], 1, 1)
    _hex(d["operation"])
    if type(d["kind"]) is not str or d["kind"] not in _KIND:
        raise Conflict("invalid operation")
    _scope(d["scope"])
    _int(d["expected_epoch"], 0, MAX_EPOCH)
    _hex(d["expected_receipt"], zero=True)
    _hex(d["expected_controller"], zero=True)
    for field in ("inventory", "compatibility", "proof", "consent"):
        _hex(d[field])
    if d["kind"] == "tombstone":
        if d["candidate"] is not None:
            raise Conflict("tombstone image")
    else:
        _image(d["candidate"])
    return d


@dataclass(frozen=True)
class AdmissionObservation:
    """Internal contract: future caller must authenticate these values.

    No boolean, token, or caller-created object proves actual admission.
    A current authenticated owner/pair and exact confirmed intent are required
    even to retrieve a historical receipt. No production caller exists.
    """
    owner: str
    issuer: str
    root: str
    pair: str
    intent_sha256: str

    def scope(self):
        return {key: getattr(self, key) for key in _SCOPE}


@dataclass(frozen=True)
class Result:
    # Stored/Historical are storage results only, never execution permission.
    status: str
    receipt: bytes | None = None
    receipt_sha256: str | None = None


def _replay(history, intent):
    """Derive only next exact storage receipt, without authentication."""
    head = history[-1] if history else None
    prior = head[0] if head else None
    epoch = prior["epoch"] if prior else 0
    prev_digest = head[1] if head else ZERO
    prev_controller = prior["controller"]["sha256"] if prior else ZERO
    if (intent["expected_epoch"], intent["expected_receipt"], intent["expected_controller"]) != (
        epoch, prev_digest, prev_controller
    ) or epoch >= MAX_EPOCH:
        raise Conflict("predecessor changed")
    kind, scope = intent["kind"], intent["scope"]
    candidate = intent["candidate"]
    # One exact controller image may never acquire contradictory source or
    # release identities, even after tombstoning a pair or replaying history.
    if candidate is not None and any(
        row["controller"]["sha256"] == candidate["sha256"]
        and row["controller"] != candidate for row, _ in history
    ):
        raise Conflict("contradictory image identity")
    if kind == "seed":
        if prior:
            if prior["intent"]["kind"] != "tombstone":
                raise Conflict("active pair")
            old = prior["intent"]["scope"]
            if (scope["owner"], scope["root"]) != (old["owner"], old["root"]):
                raise Conflict("foreign installation")
            if any(scope["pair"] == h[0]["intent"]["scope"]["pair"] or
                   scope["issuer"] == h[0]["intent"]["scope"]["issuer"] for h in history):
                raise Conflict("retired identity")
        controller = intent["candidate"]
        # A separately authenticated new pair/issuer begins its own floor;
        # the global ledger epoch and immutable image identities continue.
        high_water = controller["release"]
    else:
        if not prior or prior["intent"]["kind"] == "tombstone" or prior["intent"]["scope"] != scope:
            raise Conflict("inactive or foreign pair")
        if intent["inventory"] != prior["intent"]["inventory"]:
            raise Conflict("inventory changed")
        high_water = prior["high_water"]
        controller = intent["candidate"] if kind != "tombstone" else prior["controller"]
        if kind == "advance":
            if controller["sha256"] == prev_controller or _version(controller["release"]) <= _version(high_water):
                raise Conflict("version floor")
            high_water = controller["release"]
        elif kind == "rollback":
            if controller["sha256"] == prev_controller or not any(
                row["intent"]["scope"] == scope and row["intent"]["kind"] != "tombstone"
                and row["controller"] == controller for row, _ in history
            ):
                raise Conflict("unretained rollback")
        elif kind == "tombstone" and intent["compatibility"] != prior["intent"]["compatibility"]:
            raise Conflict("tombstone changed proposal")
    return {"schema": 1, "epoch": epoch + 1, "intent": intent,
            "controller": controller, "high_water": high_water}


def _fixed_path(path, *, exists):
    if not isinstance(path, Path) or not path.is_absolute() or path != Path(os.path.abspath(path)):
        raise Unknown("noncanonical path")
    # Reject symlink/reparse ancestors and multiply-linked database files.
    # This is a review fixture, not an OS-level race-free path admission.
    for item in (*reversed(path.parents), path):
        try:
            st = item.lstat()
        except FileNotFoundError:
            if item == path and not exists:
                continue
            raise Unknown("missing path")
        reparse = getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if stat.S_ISLNK(st.st_mode) or reparse:
            raise Unknown("linked path")
        if item == path:
            if not exists or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise Unknown("invalid ledger file")
        elif not stat.S_ISDIR(st.st_mode):
            raise Unknown("invalid parent")
    if exists and path.resolve(strict=True) != path:
        raise Unknown("noncanonical path")


def _open(path):
    _fixed_path(path, exists=True)
    # Reject unexpected journal modes/linked sidecars. A regular hot rollback
    # journal is admissible for SQLite's own interrupted-transaction recovery.
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        try:
            st = sidecar.lstat()
        except FileNotFoundError:
            continue
        reparse = getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        if suffix != "-journal" or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or reparse:
            raise Unknown("unsafe sidecar")
    # mode=rw does not silently create missing storage.
    conn = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=2, isolation_level=None)
    try:
        conn.execute("PRAGMA synchronous=FULL")
        return conn
    except BaseException:
        conn.close()
        raise


def create_review_fixture(path: Path, domain: str) -> None:
    """Explicit create-new disposable fixture; no production initialization."""
    _hex(domain)
    _fixed_path(path, exists=False)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    with closing(_open(path)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.execute(_SCHEMA["ledger_domain"])
        conn.execute(_SCHEMA["ledger_events"])
        conn.execute("INSERT INTO ledger_domain(domain) VALUES(?)", (domain,))
        for key, sql in _SCHEMA.items():
            if key not in {"ledger_domain", "ledger_events"}:
                conn.execute(sql)
        conn.commit()


class ReviewLedger:
    def __init__(self, path: Path, domain: str):
        self.path = path
        self.domain = domain

    def _history(self, conn):
        _hex(self.domain)
        if (conn.execute("PRAGMA application_id").fetchone() != (APPLICATION_ID,)
                or conn.execute("PRAGMA user_version").fetchone() != (SCHEMA_VERSION,)
                or conn.execute("PRAGMA journal_mode").fetchone() != ("delete",)):
            raise Unknown("wrong database format")
        definitions = dict(conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE sql IS NOT NULL"
        ).fetchall())
        if definitions != _SCHEMA or conn.execute("SELECT domain FROM ledger_domain").fetchall() != [(self.domain,)]:
            raise Unknown("wrong database schema/domain")
        rows = conn.execute("SELECT epoch,operation,receipt,digest FROM ledger_events ORDER BY epoch LIMIT ?",
                            (MAX_EVENTS + 1,)).fetchall()
        if len(rows) > MAX_EVENTS:
            raise Unknown("ledger limit")
        history = []
        operations = set()
        for epoch, operation, raw, sha in rows:
            try:
                record = _decode(raw, _RECEIPT, 16384)
                intent = _intent(canonical(record["intent"]))
                if (epoch != len(history) + 1 or operation != intent["operation"]
                        or operation in operations or digest(raw) != sha
                        or canonical(_replay(history, intent)) != raw):
                    raise Unknown("invalid ledger chain")
            except Conflict as exc:
                raise Unknown("invalid ledger chain") from exc
            operations.add(operation)
            history.append((record, sha))
        return history

    def _append_locked(self, conn, intent_bytes, observed):
        """Transaction must already hold BEGIN IMMEDIATE; test seam only."""
        intent = _intent(intent_bytes)
        if type(observed) is not AdmissionObservation:
            raise Unknown("missing caller observation")
        _scope(observed.scope())
        _hex(observed.intent_sha256)
        if observed.scope() != intent["scope"] or observed.intent_sha256 != digest(intent_bytes):
            raise Conflict("observation mismatch")
        history = self._history(conn)
        head = history[-1][0] if history else None
        # Historical receipt lookup is current-pair scoped, before new CAS.
        # A tombstoned scope is never usable for subsequent operations.
        if history:
            for record, sha in history:
                if record["intent"]["operation"] == intent["operation"]:
                    if (head["intent"]["scope"] != observed.scope()
                            or (head["intent"]["kind"] == "tombstone"
                                and record["intent"]["kind"] != "tombstone")):
                        raise Conflict("retired observation")
                    if record["intent"] != intent:
                        raise Conflict("operation conflict")
                    return Result("Historical", canonical(record), sha)
        # A different observed Home pair while the ledger is still active
        # means partial cross-store state or restored Home data. Never infer
        # which side should be repaired, or auto-tombstone.
        if (head and head["intent"]["kind"] != "tombstone"
                and head["intent"]["scope"] != observed.scope()):
            raise Unknown("pair/ledger mismatch")
        if len(history) >= MAX_EVENTS:
            raise Unknown("ledger limit")
        record = _replay(history, intent)
        raw = canonical(record)
        sha = digest(raw)
        conn.execute("INSERT INTO ledger_events(epoch,operation,receipt,digest) VALUES(?,?,?,?)",
                     (record["epoch"], intent["operation"], raw, sha))
        return Result("Stored", raw, sha)

    def append(self, intent_bytes: bytes, observed: AdmissionObservation | None) -> Result:
        try:
            with closing(_open(self.path)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    result = self._append_locked(conn, intent_bytes, observed)
                    conn.commit()
                    return result
                except BaseException:
                    conn.rollback()
                    raise
        except Conflict:
            return Result("Conflict")
        except (Unknown, OSError, sqlite3.Error, ValueError, TypeError):
            return Result("Unknown")
