#!/usr/bin/env python3
"""Small, dependency-free CafeLauncher profile and release API prototype."""

from __future__ import annotations

import hashlib
import html
import hmac
import ipaddress
import json
import os
import re
import secrets
import signal
import sqlite3
import socket
import stat
import struct
import tempfile
import threading
import time
import uuid
import unicodedata
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime, timezone
from functools import wraps
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import error_reports

from validation import PROFILE_CFG_FILES, GRAPHICS_RULES, GRAPHICS_REQUIRED_SETTINGS, normalize_graphics, normalize_profile, validate_cfg, viewer_schema, apply_editor_cfg_edits


APP_VERSION = "0.1.1"
# Source-review only; never infer editor auth or permission from this flag.
EDITOR_PREVIEW_ASSETS = {
    "editor-preview.mjs": "text/javascript; charset=utf-8",
    "browser_strict_shared_draft_review.mjs": "text/javascript; charset=utf-8",
    "browser_edit_profile_draft_review.mjs": "text/javascript; charset=utf-8",
    "browser_public_bundle_read_review.mjs": "text/javascript; charset=utf-8",
    "browser_graphics_history_draft_review.mjs": "text/javascript; charset=utf-8",
    "browser_profile_editor_panel_review.mjs": "text/javascript; charset=utf-8",
    "browser_cs2_graphics_panel_review.mjs": "text/javascript; charset=utf-8",
    "shared-schema-v1.json": "application/json; charset=utf-8",
}
EDITOR_PREVIEW_ENTRY = b"""
      <section id="editor-review" aria-label="Read-only editor preview">
        <button id="editor-review-open" type="button" class="secondary-button">Preview Edit Profile / CS2 Settings (review only)</button>
        <p id="editor-review-status" role="status" aria-live="polite">Nothing is saved or applied.</p>
        <div id="editor-review-panels" hidden>
          <button id="editor-review-close" type="button" class="secondary-button">Close previews</button>
          <div id="editor-review-profile"></div>
          <div id="editor-review-cs2"></div>
        </div>
      </section>
      <script type="module" src="/editor-review/editor-preview.mjs"></script>
"""

# The owner editor is deliberately separate from the anonymous Web Runner
# action session and from the broad launcher sync token. It is disabled unless
# an operator explicitly configures the public HTTPS origin, the per-profile
# password mode, and the independently admitted private admin bridge. The
# browser receives only a short-lived profile-scoped session cookie; it never
# receives the sync or publish token.
EDITOR_SESSION_COOKIE = "CafeLauncherEditorSession"
EDITOR_SESSION_TTL_SECONDS = 15 * 60
EDITOR_RECEIPT_TTL_SECONDS = 24 * 60 * 60
EDITOR_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{43}\Z")
EDITOR_MAX_BODY_BYTES = 4 * 1024 * 1024
EDITOR_AUTH_WINDOW_SECONDS = 10 * 60
EDITOR_REJECTED_AUDIT_WINDOW_SECONDS = 60
EDITOR_REJECTED_AUDIT_WINDOW_LIMIT = 20
EDITOR_REJECTED_AUDIT_RETAIN_LIMIT = 2000
EDITOR_OWNER_ISSUE_LIMIT = 8
EDITOR_OWNER_MAX_SESSIONS = 4
EDITOR_PASSWORD_MIN_CHARS = 8
EDITOR_PASSWORD_MAX_BYTES = 256
EDITOR_PASSWORD_KDF_NAME = "scrypt-v1"
EDITOR_PASSWORD_SCRYPT_N = 1 << 17
EDITOR_PASSWORD_SCRYPT_R = 8
EDITOR_PASSWORD_SCRYPT_P = 1
EDITOR_PASSWORD_SCRYPT_MAXMEM = 192 * 1024 * 1024
EDITOR_PASSWORD_KDF_SLOTS = threading.BoundedSemaphore(2)
EDITOR_PASSWORD_WINDOW_SECONDS = 60
EDITOR_PASSWORD_GLOBAL_LIMIT = 24
EDITOR_PASSWORD_PROFILE_LIMIT = 5
EDITOR_PASSWORD_RESET_LIMIT = 12
EDITOR_RESET_TTL_SECONDS = 15 * 60
EDITOR_RESET_ADMIN_RECEIPT_TTL = 24 * 60 * 60
EDITOR_PASSWORD_DUMMY_SALT = bytes(32)
EDITOR_PASSWORD_DUMMY_VERIFIER = bytes(32)
# Editor-only worker/body bounds after HTTP headers have been parsed. General
# connection/header slow-drip protection still belongs at the ingress.
PROFILE_ADMIN_SOCKET_PATH = Path("/run/cafelauncher-profile-admin/admin.sock")
EDITOR_ROUTE_SLOTS = 4
EDITOR_BOOTSTRAP_ROUTE_SLOTS = 2
EDITOR_BODY_DEADLINE_SECONDS = 8
EDITOR_PROFILE_WINDOW_SECONDS = 60
EDITOR_PROFILE_READ_LIMIT = 120
EDITOR_PROFILE_SAVE_LIMIT = 8


def _editor_preview_review_enabled() -> bool:
    return os.environ.get("CAFE_EDITOR_PREVIEW_REVIEW") == "1"

MIN_WEB_ACTION_RUNNER_VERSION = "0.7.11"
MIN_LOGFC_RUNNER_VERSION = "0.7.12"
MIN_RDYREPEEK_RUNNER_VERSION = "0.7.13"
MIN_DO_ALL_RUNNER_VERSION = "0.7.15"


def minimum_runner_version(action: str) -> str:
    return {
        "logfc": MIN_LOGFC_RUNNER_VERSION,
        "rdyrepeek": MIN_RDYREPEEK_RUNNER_VERSION,
        "do-all": MIN_DO_ALL_RUNNER_VERSION,
    }.get(action, MIN_WEB_ACTION_RUNNER_VERSION)
MAX_SYNC_BYTES = 4 * 1024 * 1024
MAX_CFG_BYTES = 2 * 1024 * 1024
MIN_LAUNCHER_BYTES = 10_000
MAX_LAUNCHER_BYTES = 1_000_000
MAX_MODULE_BYTES = 8 * 1024 * 1024
MAX_TOOL_BYTES = 32 * 1024 * 1024
PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")
LAUNCHER_RELEASE_VERSION = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}\.\d+\Z")
TOOL_VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
ACTION_ID = re.compile(r"[A-Za-z0-9_-]{43}\Z")
ACTION_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{43}\Z")
ACTION_EVENT_ID = re.compile(r"[0-9a-fA-F-]{36}\Z")
ACTION_PROFILES = {
    "detect-pc": None,
    "play-exec": frozenset(PROFILE_CFG_FILES),
    "apply-profile": frozenset(PROFILE_CFG_FILES),
    "apply-graphics": frozenset(PROFILE_CFG_FILES),
    "do-all": frozenset(PROFILE_CFG_FILES),
    "logfc": frozenset(PROFILE_CFG_FILES),
    "rdyrepeek": None,
}
ACTION_SESSION_COOKIE = "CafeLauncherActionSession"
ACTION_SESSION_TTL_SECONDS = 3600
ACTION_REQUEST_TTL_SECONDS = 90
RUNNER_READINESS_TTL_SECONDS = 20
RUNNER_RECENT_ACK_TTL_SECONDS = 120
MAX_RUNNER_READINESS_CHECKS = 256
# The local runner stops a launcher subprocess after 120 seconds. Keep a short
# reporting margin so a lost runner result becomes INTERRUPTED promptly.
ACTION_RESULT_TTL_SECONDS = 180
ACTION_RESULT_TTL_BY_ACTION = {"do-all": 840, "logfc": 240}
MAX_ACTION_BODY_BYTES = 16 * 1024
MAX_ACTION_DETAIL_CHARS = 1000
MAX_ACTION_EVENTS = 64
ACTION_TERMINAL_STATES = frozenset({"COMPLETED", "PARTIAL", "SKIPPED", "FAILED", "CANCELED", "INTERRUPTED"})
ACTION_PROGRESS_STATES = frozenset({"RUNNING", "AWAITING_LOCAL_INPUT"})
ACTION_STEP_STATES = frozenset({"SUCCESS", "PARTIAL", "SKIPPED", "FAILED", "PENDING", "RUNNING"})
DB_LOCK = threading.RLock()

REPOSITORY_STATUS_CACHE_TTL_SECONDS = 300
REPOSITORY_STATUS_CACHE_LOCK = threading.Lock()
REPOSITORY_STATUS_CACHE: dict[str, object] = {"expires_at": 0.0, "value": None}
REPOSITORY_STATUS_TARGETS = (
    {"name": "Cs-script", "repository": "fabjoncela/Cs-script", "role": "Launcher source"},
    {"name": "CafeLauncher Backend", "repository": "fabjoncela/cafelauncher-backend", "role": "Backend API"},
    {"name": "Backend Mirror", "repository": "fabjoncela/cafelauncher-backend-mirror", "role": "Public fallback snapshot"},
)


def _github_repository_status() -> dict[str, object]:
    """Return cached public GitHub push timestamps; isolate failures per repository."""
    now = time.monotonic()
    cached = REPOSITORY_STATUS_CACHE.get("value")
    if cached is not None and now < float(REPOSITORY_STATUS_CACHE.get("expires_at", 0)):
        return cached  # type: ignore[return-value]
    with REPOSITORY_STATUS_CACHE_LOCK:
        now = time.monotonic()
        cached = REPOSITORY_STATUS_CACHE.get("value")
        if cached is not None and now < float(REPOSITORY_STATUS_CACHE.get("expires_at", 0)):
            return cached  # type: ignore[return-value]
        repositories = []
        for target in REPOSITORY_STATUS_TARGETS:
            item = {**target, "status": "unavailable", "pushedAt": None, "url": f"https://github.com/{target['repository']}", "error": None}
            request = urllib.request.Request(
                f"https://api.github.com/repos/{target['repository']}",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "CafeLauncher-Status"},
            )
            try:
                with urllib.request.urlopen(request, timeout=4) as response:
                    payload = json.loads(response.read(256 * 1024).decode("utf-8"))
                pushed_at = payload.get("pushed_at")
                if isinstance(pushed_at, str) and pushed_at:
                    item.update(status="available", pushedAt=pushed_at)
                else:
                    item["error"] = "GitHub did not return a push timestamp."
            except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
                item["error"] = "GitHub metadata is temporarily unavailable."
            repositories.append(item)
        value = {"repositories": repositories, "checkedAt": _utc_now(), "cacheTtlSeconds": REPOSITORY_STATUS_CACHE_TTL_SECONDS}
        REPOSITORY_STATUS_CACHE.update(value=value, expires_at=time.monotonic() + REPOSITORY_STATUS_CACHE_TTL_SECONDS)
        return value


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _relative_age(value: str | None) -> str:
    if not value:
        return ""
    try:
        saved_at = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if saved_at.tzinfo is None:
            saved_at = saved_at.replace(tzinfo=timezone.utc)
        seconds = max(0, int((datetime.now(timezone.utc) - saved_at.astimezone(timezone.utc)).total_seconds()))
    except (AttributeError, ValueError):
        return "age unavailable"
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        amount, unit = seconds // 60, "minute"
    elif seconds < 86400:
        amount, unit = seconds // 3600, "hour"
    elif seconds < 86400 * 30:
        amount, unit = seconds // 86400, "day"
    else:
        amount, unit = seconds // (86400 * 30), "month"
    return f"{amount} {unit}{'' if amount == 1 else 's'} ago"


def _launcher_version_key(version: str) -> tuple[int, int, int, int]:
    return tuple(int(part) for part in version.split("."))


def _is_launcher_release_version(version: str) -> bool:
    if LAUNCHER_RELEASE_VERSION.fullmatch(version) is None:
        return False
    try:
        year, month, day, _sequence = (int(part) for part in version.split("."))
        date(year, month, day)
    except ValueError:
        return False
    return True


def _json_bytes(value: object) -> bytes:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    except (UnicodeEncodeError, RecursionError, TypeError) as error:
        raise ValueError("JSON contains unsupported or invalid data.") from error


def _data_dir() -> Path:
    configured = os.environ.get("CAFELAUNCHER_DATA_DIR")
    return Path(configured).expanduser().resolve() if configured else Path(__file__).resolve().parent / "data"


def _app_page_updated_utc() -> str:
    app_page = Path(__file__).resolve().parent / "web" / "app.html"
    try:
        modified_at = app_page.stat().st_mtime
    except OSError:
        return ""
    return datetime.fromtimestamp(modified_at, timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _db_path() -> Path:
    return _data_dir() / "cafelauncher.sqlite3"


@contextmanager
def _connect():
    connection = sqlite3.connect(_db_path(), timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        yield connection
    finally:
        connection.close()


def _initialize() -> None:
    data_dir = _data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "releases").mkdir(exist_ok=True)
    with _connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS profile_revisions (
                profile_name TEXT NOT NULL,
                revision INTEGER NOT NULL,
                created_utc TEXT NOT NULL,
                profile_json TEXT NOT NULL,
                graphics_json TEXT NOT NULL,
                cfg_text TEXT NOT NULL,
                PRIMARY KEY (profile_name, revision)
            );
            CREATE INDEX IF NOT EXISTS ix_profile_revisions_created
                ON profile_revisions(profile_name, revision DESC);
            CREATE TABLE IF NOT EXISTS releases (
                version TEXT PRIMARY KEY,
                published_utc TEXT NOT NULL,
                manifest_json TEXT NOT NULL,
                launcher_sha256 TEXT NOT NULL,
                launcher_size INTEGER NOT NULL,
                module_sha256 TEXT NOT NULL,
                module_size INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tool_assets (
                tool_name TEXT NOT NULL,
                version TEXT NOT NULL,
                published_utc TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size INTEGER NOT NULL,
                PRIMARY KEY (tool_name, version)
            );
            CREATE TABLE IF NOT EXISTS github_mirror_state (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                generation INTEGER NOT NULL,
                mirrored_generation INTEGER NOT NULL,
                last_attempt_utc TEXT,
                last_success_utc TEXT,
                last_error TEXT
            );
            CREATE TABLE IF NOT EXISTS action_sessions (
                session_hash TEXT PRIMARY KEY,
                csrf_hash TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runner_readiness_checks (
                check_hash TEXT PRIMARY KEY,
                capability_hash TEXT UNIQUE NOT NULL,
                session_hash TEXT UNIQUE NOT NULL,
                expires_at REAL NOT NULL,
                runner_version TEXT,
                acknowledged_utc TEXT,
                admission_mode TEXT NOT NULL DEFAULT 'automatic'
            );
            CREATE TABLE IF NOT EXISTS runner_recent_acknowledgments (
                session_hash TEXT PRIMARY KEY,
                admission_mode TEXT NOT NULL,
                runner_version TEXT NOT NULL,
                acknowledged_utc TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS action_requests (
                request_hash TEXT PRIMARY KEY,
                session_hash TEXT NOT NULL,
                action TEXT NOT NULL,
                profile_name TEXT,
                profile_revision INTEGER,
                state TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                expires_at REAL NOT NULL,
                upload_expires_at REAL,
                claim_capability_hash TEXT,
                runner_version TEXT,
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                cancel_requested_utc TEXT,
                events_json TEXT NOT NULL,
                result_json TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_action_requests_expiry
                ON action_requests(expires_at);
            CREATE TABLE IF NOT EXISTS action_events (
                request_hash TEXT NOT NULL,
                event_id TEXT NOT NULL,
                created_utc TEXT NOT NULL,
                PRIMARY KEY(request_hash, event_id)
            );
            CREATE TABLE IF NOT EXISTS editor_sessions (
                session_hash TEXT PRIMARY KEY,
                csrf_hash TEXT NOT NULL,
                credential_binding TEXT NOT NULL,
                owner_key_hash TEXT NOT NULL,
                profile_name TEXT NOT NULL,
                credential_generation INTEGER NOT NULL,
                created_utc TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_profile_credentials (
                profile_name TEXT PRIMARY KEY,
                algorithm TEXT NOT NULL,
                salt BLOB NOT NULL,
                verifier BLOB NOT NULL,
                generation INTEGER NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
                changed_utc TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_password_attempts (
                bucket TEXT PRIMARY KEY,
                window_started REAL NOT NULL,
                attempts INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_reset_grants (
                profile_name TEXT PRIMARY KEY,
                grant_hash TEXT NOT NULL UNIQUE,
                credential_generation INTEGER NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_reset_admin_receipts (
                request_hash TEXT PRIMARY KEY,
                profile_name TEXT NOT NULL,
                operation TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_receipts (
                session_hash TEXT NOT NULL,
                request_hash TEXT NOT NULL,
                request_digest TEXT NOT NULL,
                response_json TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_utc TEXT NOT NULL,
                PRIMARY KEY(session_hash, request_hash)
            );
            CREATE INDEX IF NOT EXISTS ix_editor_receipts_expiry
                ON editor_receipts(expires_at);
            CREATE TABLE IF NOT EXISTS editor_owner_limits (
                owner_key_hash TEXT PRIMARY KEY,
                window_started REAL NOT NULL,
                issued INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS editor_audit_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                occurred_utc TEXT NOT NULL,
                event TEXT NOT NULL,
                outcome TEXT NOT NULL,
                subject_hash TEXT,
                profile_name TEXT,
                detail_code TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_editor_audit_events_occurred
                ON editor_audit_events(occurred_utc DESC);
            CREATE INDEX IF NOT EXISTS ix_editor_audit_events_outcome_id
                ON editor_audit_events(outcome, event_id DESC);
            CREATE TABLE IF NOT EXISTS editor_rejected_audit_budget (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                window_started REAL NOT NULL,
                written INTEGER NOT NULL
            );
            """
        )
        editor_columns = {row[1] for row in connection.execute("PRAGMA table_info(editor_sessions)")}
        if "credential_binding" not in editor_columns:
            connection.execute("ALTER TABLE editor_sessions ADD COLUMN credential_binding TEXT NOT NULL DEFAULT ''")
            connection.execute("DELETE FROM editor_sessions")
        if "owner_key_hash" not in editor_columns:
            connection.execute("ALTER TABLE editor_sessions ADD COLUMN owner_key_hash TEXT NOT NULL DEFAULT ''")
            connection.execute("DELETE FROM editor_sessions")
        if "profile_name" not in editor_columns:
            connection.execute("ALTER TABLE editor_sessions ADD COLUMN profile_name TEXT NOT NULL DEFAULT ''")
            connection.execute("DELETE FROM editor_sessions")
        if "credential_generation" not in editor_columns:
            connection.execute("ALTER TABLE editor_sessions ADD COLUMN credential_generation INTEGER NOT NULL DEFAULT 0")
            connection.execute("DELETE FROM editor_sessions")
        readiness_columns = {row[1] for row in connection.execute("PRAGMA table_info(runner_readiness_checks)")}
        if "admission_mode" not in readiness_columns:
            connection.execute("ALTER TABLE runner_readiness_checks ADD COLUMN admission_mode TEXT NOT NULL DEFAULT 'automatic'")
        action_request_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(action_requests)").fetchall()
        }
        if "cancel_requested" not in action_request_columns:
            connection.execute("ALTER TABLE action_requests ADD COLUMN cancel_requested INTEGER NOT NULL DEFAULT 0")
        if "cancel_requested_utc" not in action_request_columns:
            connection.execute("ALTER TABLE action_requests ADD COLUMN cancel_requested_utc TEXT")
        if "profile_revision" not in action_request_columns:
            connection.execute("ALTER TABLE action_requests ADD COLUMN profile_revision INTEGER")
        connection.execute(
            "INSERT OR IGNORE INTO github_mirror_state "
            "(singleton, generation, mirrored_generation, last_attempt_utc, last_success_utc, last_error) "
            "VALUES (1, 1, 0, NULL, NULL, NULL)"
        )


def _mark_github_mirror_dirty(connection: sqlite3.Connection) -> int:
    connection.execute("UPDATE github_mirror_state SET generation = generation + 1 WHERE singleton = 1")
    return connection.execute("SELECT generation FROM github_mirror_state WHERE singleton = 1").fetchone()[0]


def _editor_path_parts(path: str) -> list[str]:
    return [unquote(part) for part in urlsplit(path).path.strip("/").split("/") if part]


def _editor_route_admission(handler):
    @wraps(handler)
    def admitted(self):
        parts = _editor_path_parts(self.path)
        if not (parts[:1] in (["editor"], ["profile-reset"]) or parts[:2] == ["v1", "editor"]):
            return handler(self)
        slots = self.server._editor_slots
        if not slots.acquire(blocking=False):
            self.close_connection = True
            return self._send_json(429, {"error": "editor_busy", "message": "Editor is busy. Try again later."}, headers={"Retry-After": "1"})
        bootstrap = self.command == "POST" and parts in (["v1", "editor", "session"], ["v1", "editor", "reset"])
        bootstrap_slots = self.server._editor_bootstrap_slots
        acquired_bootstrap = False
        try:
            if bootstrap:
                acquired_bootstrap = bootstrap_slots.acquire(blocking=False)
                if not acquired_bootstrap:
                    self.close_connection = True
                    return self._send_json(429, {"error": "editor_busy", "message": "Editor sign-in is busy. Try again later."}, headers={"Retry-After": "1"})
            return handler(self)
        finally:
            if acquired_bootstrap:
                bootstrap_slots.release()
            slots.release()
    return admitted


class BackendGracefulStop(Exception):
    """Exit serve_forever from its own normal polling boundary."""


class BoundedHTTPServer(ThreadingHTTPServer):
    """Keep slow or concurrent public requests from creating unbounded threads."""

    daemon_threads = True
    request_queue_size = 64
    max_workers = 32

    def __init__(self, *args: object, **kwargs: object) -> None:
        self._worker_slots = threading.BoundedSemaphore(self.max_workers)
        self.termination_requested = lambda: False
        self._editor_slots = threading.BoundedSemaphore(EDITOR_ROUTE_SLOTS)
        self._editor_bootstrap_slots = threading.BoundedSemaphore(EDITOR_BOOTSTRAP_ROUTE_SLOTS)
        self._editor_profile_lock = threading.Lock()
        # Fixed canonical buckets only, never keyed by an IP, untrusted header,
        # request ID, cookie, password or arbitrary supplied profile.
        self._editor_profile_windows = {(profile, kind): (0.0, 0) for profile in PROFILE_CFG_FILES for kind in ("read", "save")}
        super().__init__(*args, **kwargs)

    def editor_profile_budget(self, profile: str, kind: str) -> bool:
        key = (profile, kind)
        with self._editor_profile_lock:
            if key not in self._editor_profile_windows:
                return False
            now = time.monotonic()
            start, count = self._editor_profile_windows[key]
            if start + EDITOR_PROFILE_WINDOW_SECONDS <= now:
                start, count = now, 0
            limit = EDITOR_PROFILE_READ_LIMIT if kind == "read" else EDITOR_PROFILE_SAVE_LIMIT
            if count >= limit:
                return False
            self._editor_profile_windows[key] = (start, count + 1)
            return True

    def service_actions(self) -> None:
        # Called by serve_forever between ordinary request dispatches, never
        # by the signal handler. BaseServer.shutdown() would deadlock here.
        if self.termination_requested():
            raise BackendGracefulStop()

    def process_request(self, request, client_address) -> None:
        if not self._worker_slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._worker_slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._worker_slots.release()


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "CafeLauncherBackend/" + APP_VERSION
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, _format: str, *_args: object) -> None:
        # Avoid BaseHTTPRequestHandler's default logging of raw request paths.
        parsed = urlsplit(self.path)
        # Match GET/POST/PUT dispatch normalization, including repeated slash aliases.
        path_parts = _editor_path_parts(self.path)
        if path_parts[:1] == ["profile-reset"] or path_parts[:1] == ["editor"] or path_parts[:2] == ["v1", "editor"]:
            safe_path = "/editor/[request]" if path_parts[:1] != ["profile-reset"] else "/profile-reset/[request]"
        elif len(path_parts) >= 3 and path_parts[:2] == ["v1", "actions"] and path_parts[2] != "session":
            path_parts[2] = "[request]"
            safe_path = "/" + "/".join(path_parts[:4])
        else:
            safe_path = parsed.path[:180]
        print(f"{_utc_now()} {self.client_address[0]} {self.command} {safe_path} {getattr(self, '_status', 0)}")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        cache_control: str = "no-store",
        headers: dict[str, str] | None = None,
    ) -> None:
        self._status = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        if headers:
            for key, value in headers.items():
                self.send_header(key, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, status: int, value: object, **kwargs: object) -> None:
        self._send_bytes(status, _json_bytes(value), "application/json; charset=utf-8", **kwargs)

    def _error(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": code, "message": message})

    def _body(self, maximum: int) -> bytes | None:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._error(411, "length_required", "Content-Length is required.")
            return None
        try:
            length = int(raw_length)
        except ValueError:
            self._error(400, "invalid_content_length", "Content-Length is invalid.")
            return None
        if length < 0 or length > maximum:
            self._error(413, "request_too_large", "Request body exceeds the allowed size.")
            return None
        body = self.rfile.read(length)
        if len(body) != length:
            self._error(400, "incomplete_body", "Request body was incomplete.")
            return None
        return body

    def _json_body(self, maximum: int) -> object | None:
        body = self._body(maximum)
        if body is None:
            return None
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            self._error(400, "invalid_json", "Request body must be valid UTF-8 JSON.")
            return None

    def _authorized(self, env_name: str) -> bool:
        expected = os.environ.get(env_name, "")
        if len(expected) < 32:
            self._error(503, "authorization_unconfigured", "The required API token is not configured on the server.")
            return False
        header = self.headers.get("Authorization", "")
        scheme, _, supplied = header.partition(" ")
        if scheme.lower() != "bearer" or not supplied or not hmac.compare_digest(supplied, expected):
            self._error(401, "unauthorized", "A valid bearer token is required.")
            return False
        return True

    @staticmethod
    def _action_origin() -> str | None:
        configured = os.environ.get("CAFELAUNCHER_ACTION_ORIGIN", "").strip()
        if not configured:
            return None
        try:
            parsed = urlsplit(configured)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in ("", "/")
                or parsed.query
                or parsed.fragment
            ):
                return None
            port = parsed.port
        except ValueError:
            return None
        host = parsed.hostname.lower()
        authority = host if port in (None, 443) else f"{host}:{port}"
        return f"https://{authority}"

    def _check_action_origin(self) -> bool:
        expected = self._action_origin()
        if expected is None:
            self._error(503, "actions_unconfigured", "Web actions are not configured on this server.")
            return False
        origin = self.headers.get("Origin", "")
        if not origin:
            referer = urlsplit(self.headers.get("Referer", ""))
            if referer.scheme and referer.netloc:
                origin = f"{referer.scheme}://{referer.netloc}".rstrip("/")
        fetch_site = self.headers.get("Sec-Fetch-Site", "")
        if not origin and fetch_site == "same-origin" and self.headers.get("Host", "").lower() == urlsplit(expected).netloc.lower():
            origin = expected
        if origin != expected or (fetch_site and fetch_site != "same-origin"):
            self._error(403, "cross_origin_request", "Web action requests must come from the CafeLauncher site.")
            return False
        return True

    def _action_json_body(self, maximum: int) -> object | None:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._error(415, "unsupported_media_type", "Web action requests must use application/json.")
            return None
        body = self._body(maximum)
        if body is None:
            return None
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
            self._error(400, "invalid_json", "Web action body must be valid UTF-8 JSON.")
            return None
        if payload is None:
            self._error(400, "invalid_json", "Web action body must be a JSON object.")
            return None
        return payload

    @staticmethod
    def _action_hash(value: str) -> str:
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    def _action_browser_session(self, *, require_csrf: bool) -> tuple[str, sqlite3.Row] | None:
        raw_cookie = self.headers.get("Cookie", "")
        try:
            cookie = SimpleCookie()
            cookie.load(raw_cookie)
            session_value = cookie[ACTION_SESSION_COOKIE].value
        except (CookieError, KeyError, TypeError, ValueError):
            self._error(401, "action_session_required", "Open the CafeLauncher page and retry this action.")
            return None
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", session_value):
            self._error(401, "action_session_invalid", "The CafeLauncher action session is invalid.")
            return None
        session_hash = self._action_hash(session_value)
        with _connect() as connection:
            row = connection.execute(
                "SELECT session_hash, csrf_hash, expires_at FROM action_sessions WHERE session_hash = ?",
                (session_hash,),
            ).fetchone()
        if row is None or float(row["expires_at"]) <= time.time():
            self._error(401, "action_session_expired", "The CafeLauncher action session expired. Reload the page.")
            return None
        if require_csrf:
            csrf_value = self.headers.get("X-Cafe-CSRF", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf_value) or not hmac.compare_digest(
                self._action_hash(csrf_value), row["csrf_hash"]
            ):
                self._error(403, "csrf_rejected", "Reload the CafeLauncher page before retrying.")
                return None
        return session_hash, row

    def _send_action_state(self, request_row: sqlite3.Row, request_id: str, *, status_code: int = 200) -> None:
        try:
            events = json.loads(request_row["events_json"])
            result = json.loads(request_row["result_json"]) if request_row["result_json"] else None
        except (json.JSONDecodeError, TypeError):
            self._error(503, "action_state_unavailable", "The action result could not be read.")
            return
        state = request_row["state"]
        runner_update_required = any(
            isinstance(event, dict)
            and isinstance(event.get("step"), dict)
            and event["step"].get("name") == "Runner update"
            for event in events
        )
        if state == "REQUESTED" and float(request_row["expires_at"]) <= time.time():
            state = "EXPIRED"
        elif state in {"CLAIMED", "RUNNING", "AWAITING_LOCAL_INPUT"} and float(request_row["upload_expires_at"] or 0) <= time.time():
            state = "INTERRUPTED"
        self._send_json(
            status_code,
            {
                "requestId": request_id,
                "action": request_row["action"],
                "profile": request_row["profile_name"],
                "profileRevision": request_row["profile_revision"],
                "runnerVersion": request_row["runner_version"],
                "minimumRunnerVersion": minimum_runner_version(request_row["action"]),
                "runnerUpdateRequired": runner_update_required,
                # Only an explicitly configured, separately released native
                # capability may be inferred from an existing action receipt.
                **({"runnerReadinessProtocolSupported": True}
                   if self._runner_readiness_known_release(request_row["runner_version"]) and not runner_update_required else {}),
                "state": state,
                "cancelRequested": bool(request_row["cancel_requested"]),
                "cancelRequestedUtc": request_row["cancel_requested_utc"],
                "createdUtc": request_row["created_utc"],
                "expiresUtc": datetime.fromtimestamp(float(request_row["expires_at"]), timezone.utc).isoformat().replace("+00:00", "Z"),
                "events": events,
                "result": result,
            },
            cache_control="no-store",
        )

    def _get_action_session(self) -> None:
        if not self._check_action_origin():
            return
        existing_hash = None
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            existing_value = cookie[ACTION_SESSION_COOKIE].value
            if re.fullmatch(r"[A-Za-z0-9_-]{43}", existing_value):
                existing_hash = self._action_hash(existing_value)
        except (CookieError, KeyError, TypeError, ValueError):
            pass
        csrf_value = secrets.token_urlsafe(32)
        now = time.time()
        session_value = None
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM action_sessions WHERE expires_at <= ?", (now,))
            existing = connection.execute(
                "SELECT session_hash FROM action_sessions WHERE session_hash = ? AND expires_at > ?",
                (existing_hash, now),
            ).fetchone() if existing_hash else None
            if existing:
                session_hash = existing["session_hash"]
                connection.execute(
                    "UPDATE action_sessions SET csrf_hash = ? WHERE session_hash = ?",
                    (self._action_hash(csrf_value), session_hash),
                )
                session_value = cookie[ACTION_SESSION_COOKIE].value
            else:
                session_value = secrets.token_urlsafe(32)
                session_hash = self._action_hash(session_value)
                connection.execute(
                    "INSERT INTO action_sessions (session_hash, csrf_hash, created_utc, expires_at) VALUES (?, ?, ?, ?)",
                    (session_hash, self._action_hash(csrf_value), _utc_now(), now + ACTION_SESSION_TTL_SECONDS),
                )
            connection.commit()
        self._send_json(
            200,
            {"csrfToken": csrf_value, "expiresInSeconds": ACTION_SESSION_TTL_SECONDS,
             "runnerReadinessMode": self._runner_readiness_mode()},
            headers={
                "Set-Cookie": (
                    f"{ACTION_SESSION_COOKIE}={session_value}; Path=/v1/actions; Max-Age={ACTION_SESSION_TTL_SECONDS}; "
                    "Secure; HttpOnly; SameSite=Strict"
                ),
                "Vary": "Origin",
            },
        )

    @staticmethod
    def _runner_readiness_mode() -> str:
        automatic = os.environ.get("CAFELAUNCHER_RUNNER_READINESS_ENABLED") == "1"
        explicit = os.environ.get("CAFELAUNCHER_RUNNER_READINESS_EXPLICIT_ENABLED") == "1"
        if automatic and explicit:
            return "off"  # conflicting deployment configuration fails closed
        released = os.environ.get("CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION", "")
        if (automatic or explicit) and not re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}\Z", released):
            return "off"
        if explicit:
            return "explicit"
        return "automatic" if automatic else "off"

    @staticmethod
    def _runner_readiness_known_release(version: object) -> bool:
        # Exact release version configured only after independently verified
        # publication of the check-only handler. No forward/legacy guesses.
        released = os.environ.get("CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION", "")
        return (ApiHandler._runner_readiness_mode() == "automatic" and
                re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}\Z", released) is not None and
                isinstance(version, str) and version == released)

    def _runner_readiness_admission(self, required_mode: str | None = None) -> str | None:
        # Store the admission mode alongside the nonce. Other modes cannot
        # consume an existing challenge; explicit mode also binds the approved
        # release version for the whole handshake.
        mode = self._runner_readiness_mode()
        if mode == "off" or (required_mode is not None and mode != required_mode):
            self._error(503, "runner_readiness_unavailable", "Runner connection check is unavailable.")
            return None
        return mode + ":" + os.environ["CAFELAUNCHER_RUNNER_READINESS_RELEASE_VERSION"]

    def _readiness_json(self) -> object | None:
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self._error(415, "invalid_readiness_body", "Runner connection check body is invalid.")
            return None
        body = self._body(256)
        if body is None:
            return None
        def unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
            result: dict[str, object] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result
        try:
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=unique_pairs)
        except (UnicodeDecodeError, ValueError, RecursionError):
            self._error(400, "invalid_readiness_body", "Runner connection check body is invalid.")
            return None
        if not isinstance(payload, dict):
            self._error(400, "invalid_readiness_body", "Runner connection check body is invalid.")
            return None
        return payload

    def _create_runner_readiness(self, mode: str = "automatic") -> None:
        if not self._check_action_origin():
            return
        admission = self._runner_readiness_admission(mode)
        if admission is None:
            return
        browser = self._action_browser_session(require_csrf=True)
        if browser is None:
            return
        session_hash, _session = browser
        payload = self._readiness_json()
        if payload is None:
            return
        if payload != {}:
            self._error(422, "invalid_readiness_body", "Runner connection check body is invalid.")
            return
        check_id, capability = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = time.time()
            session = connection.execute("SELECT expires_at FROM action_sessions WHERE session_hash = ? AND expires_at > ?", (session_hash, now)).fetchone()
            if session is None:
                connection.rollback()
                self._error(401, "action_session_expired", "The browser session expired.")
                return
            connection.execute("DELETE FROM runner_readiness_checks WHERE expires_at <= ? OR admission_mode != ?", (now, admission))
            if (connection.execute("SELECT 1 FROM runner_readiness_checks WHERE session_hash = ?", (session_hash,)).fetchone() or
                connection.execute("SELECT COUNT(*) FROM runner_readiness_checks").fetchone()[0] >= MAX_RUNNER_READINESS_CHECKS):
                connection.rollback()
                self._error(429, "readiness_busy", "Wait before checking the Runner again.")
                return
            expires = min(now + RUNNER_READINESS_TTL_SECONDS, float(session["expires_at"]))
            connection.execute("INSERT INTO runner_readiness_checks (check_hash, capability_hash, session_hash, expires_at, admission_mode) VALUES (?, ?, ?, ?, ?)",
                               (self._action_hash(check_id), self._action_hash(capability), session_hash, expires, admission))
            connection.commit()
        self._send_json(201, {"checkId": check_id, "ackCapability": capability,
                              "expiresInSeconds": max(0, int(expires - now))}, cache_control="no-store")

    def _ack_runner_readiness(self) -> None:
        admission = self._runner_readiness_admission()
        if admission is None:
            return
        # Native handler has no browser cookie and no action capability. Its
        # one-use bearer can acknowledge only this exact connection challenge.
        authorization = self.headers.get("Authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_-]{43}\Z", authorization):
            self._error(401, "invalid_readiness_capability", "Runner connection check was not accepted.")
            return
        payload = self._readiness_json()
        if payload is None:
            return
        if (set(payload) != {"protocolVersion", "runnerVersion"} or type(payload["protocolVersion"]) is not int or
            payload["protocolVersion"] != 1 or not isinstance(payload["runnerVersion"], str) or
            not re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}\Z", payload["runnerVersion"])):
            self._error(422, "invalid_readiness_body", "Runner connection check body is invalid.")
            return
        if payload["runnerVersion"] != admission.split(":", 1)[1]:
            self._error(422, "invalid_readiness_body", "Runner connection check body is invalid.")
            return
        with _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            now = time.time()
            acknowledged = _utc_now()
            capability_hash = self._action_hash(authorization[7:])
            updated = connection.execute(
                "UPDATE runner_readiness_checks SET runner_version = ?, acknowledged_utc = ? "
                "WHERE capability_hash = ? AND expires_at > ? AND acknowledged_utc IS NULL AND admission_mode = ? "
                "AND session_hash IN (SELECT session_hash FROM action_sessions WHERE expires_at > ?)",
                (payload["runnerVersion"], acknowledged, capability_hash, now, admission, now),
            )
            if updated.rowcount != 1:
                connection.rollback()
                self._error(404, "readiness_not_found", "Runner connection check was not accepted.")
                return
            # Separate observational receipt: never extends a nonce, stores
            # a capability/check identifier, or grants action authority.
            connection.execute("DELETE FROM runner_recent_acknowledgments "
                               "WHERE expires_at <= ? OR admission_mode != ? "
                               "OR session_hash NOT IN (SELECT session_hash FROM action_sessions WHERE expires_at > ?)",
                               (now, admission, now))
            version = payload["runnerVersion"]
            if all(self._runner_version_is_current(version, minimum_runner_version(action)) for action in ACTION_PROFILES):
                session = connection.execute(
                    "SELECT checks.session_hash, sessions.expires_at FROM runner_readiness_checks checks "
                    "JOIN action_sessions sessions USING (session_hash) WHERE checks.capability_hash = ?",
                    (capability_hash,),
                ).fetchone()
                if session is not None:
                    exists = connection.execute("SELECT 1 FROM runner_recent_acknowledgments WHERE session_hash = ?",
                                                (session["session_hash"],)).fetchone()
                    count = connection.execute("SELECT COUNT(*) FROM runner_recent_acknowledgments").fetchone()[0]
                    if exists or count < MAX_RUNNER_READINESS_CHECKS:
                        connection.execute(
                            "INSERT INTO runner_recent_acknowledgments (session_hash, admission_mode, runner_version, acknowledged_utc, expires_at)"
                            " VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_hash) DO UPDATE SET "
                            "admission_mode=excluded.admission_mode, runner_version=excluded.runner_version, "
                            "acknowledged_utc=excluded.acknowledged_utc, expires_at=excluded.expires_at",
                            (session["session_hash"], admission, version, acknowledged,
                             min(now + RUNNER_RECENT_ACK_TTL_SECONDS, float(session["expires_at"]))),
                        )
            connection.commit()
        self._send_bytes(204, b"", "application/octet-stream", cache_control="no-store")

    def _get_runner_readiness(self) -> None:
        if not self._check_action_origin():
            return
        admission = self._runner_readiness_admission()
        if admission is None:
            return
        browser = self._action_browser_session(require_csrf=False)
        if browser is None:
            return
        session_hash, _session = browser
        check_id = self.headers.get("X-Cafe-Readiness-Id", "")
        if not ACTION_ID.fullmatch(check_id):
            self._error(404, "readiness_not_found", "Runner connection check is unavailable.")
            return
        with _connect() as connection:
            row = connection.execute(
                "SELECT runner_version, acknowledged_utc FROM runner_readiness_checks "
                "WHERE check_hash = ? AND session_hash = ? AND expires_at > ? AND admission_mode = ? "
                "AND session_hash IN (SELECT session_hash FROM action_sessions WHERE expires_at > ?)",
                (self._action_hash(check_id), session_hash, time.time(), admission, time.time()),
            ).fetchone()
        if row is None:
            self._error(404, "readiness_not_found", "Runner connection check is unavailable.")
            return
        version = row["runner_version"]
        if row["acknowledged_utc"] is None:
            self._send_json(200, {"checkId": check_id, "state": "PENDING"}, cache_control="no-store")
            return
        current = (version == admission.split(":", 1)[1] and
                   all(self._runner_version_is_current(version, minimum_runner_version(action)) for action in ACTION_PROFILES))
        self._send_json(200, {"checkId": check_id, "state": "CONNECTED" if current else "UPDATE_REQUIRED",
                              "runnerVersion": version, "acknowledgedUtc": row["acknowledged_utc"]}, cache_control="no-store")

    def _get_runner_recent_acknowledgment(self) -> None:
        if not self._check_action_origin():
            return
        admission = self._runner_readiness_admission()
        if admission is None:
            return
        browser = self._action_browser_session(require_csrf=False)
        if browser is None:
            return
        session_hash, _ = browser
        with _connect() as connection:
            now = time.time()
            row = connection.execute(
                "SELECT recent.runner_version, recent.acknowledged_utc, "
                "MIN(recent.expires_at, sessions.expires_at) AS expires_at "
                "FROM runner_recent_acknowledgments recent JOIN action_sessions sessions USING (session_hash) "
                "WHERE recent.session_hash = ? AND recent.admission_mode = ? "
                "AND recent.expires_at > ? AND sessions.expires_at > ?",
                (session_hash, admission, now, now),
            ).fetchone()
        version = row["runner_version"] if row else None
        if (row is None or version != admission.split(":", 1)[1] or
            not all(self._runner_version_is_current(version, minimum_runner_version(action)) for action in ACTION_PROFILES)):
            self._error(404, "recent_readiness_not_found", "No recent Runner acknowledgment.")
            return
        seconds = max(0, min(RUNNER_RECENT_ACK_TTL_SECONDS, int(float(row["expires_at"]) - time.time())))
        if seconds == 0:
            self._error(404, "recent_readiness_not_found", "No recent Runner acknowledgment.")
            return
        self._send_json(200, {"state": "RECENT", "runnerVersion": version,
                              "acknowledgedUtc": row["acknowledged_utc"], "expiresInSeconds": seconds}, cache_control="no-store")

    def _create_action_request(self) -> None:
        if not self._check_action_origin():
            return
        browser = self._action_browser_session(require_csrf=True)
        if browser is None:
            return
        session_hash, _session_row = browser
        payload = self._action_json_body(2048)
        if payload is None:
            return
        if not isinstance(payload, dict) or set(payload) not in (
            {"action", "profile", "clientRequestId"},
            {"action", "profile", "clientRequestId", "profileRevision"},
        ):
            self._error(400, "invalid_action_request", "Action request contains missing or unsupported fields.")
            return
        action = payload["action"]
        profile_name = payload["profile"]
        client_id = payload["clientRequestId"]
        has_revision_hint = "profileRevision" in payload
        revision_hint = payload.get("profileRevision")
        if not isinstance(action, str) or action not in ACTION_PROFILES:
            self._error(422, "unsupported_action", "That web action is not available.")
            return
        if not isinstance(client_id, str) or not ACTION_CLIENT_ID.fullmatch(client_id):
            self._error(422, "invalid_request_id", "clientRequestId must be a 256-bit base64url identifier.")
            return
        expected_profiles = ACTION_PROFILES[action]
        if expected_profiles is None:
            if profile_name is not None:
                self._error(422, "invalid_action_profile", "This action does not use a profile.")
                return
        elif not isinstance(profile_name, str) or profile_name not in expected_profiles:
            self._error(422, "invalid_action_profile", "Choose a supported CafeLauncher profile.")
            return
        if expected_profiles is None:
            if has_revision_hint and revision_hint is not None:
                self._error(422, "invalid_profile_revision", "This action does not use a profile revision.")
                return
        elif has_revision_hint and (isinstance(revision_hint, bool) or not isinstance(revision_hint, int) or revision_hint < 1):
            self._error(422, "invalid_profile_revision", "Choose a profile with a valid published revision before running this action.")
            return

        request_hash = self._action_hash(client_id)
        now = time.time()
        created_utc = _utc_now()
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            stale_cutoff = now - 86400
            connection.execute(
                "DELETE FROM action_events WHERE request_hash IN "
                "(SELECT request_hash FROM action_requests WHERE expires_at < ? AND COALESCE(upload_expires_at, 0) < ?)",
                (stale_cutoff, now),
            )
            connection.execute(
                "DELETE FROM action_requests WHERE expires_at < ? AND COALESCE(upload_expires_at, 0) < ?",
                (stale_cutoff, now),
            )
            row = connection.execute(
                "SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)
            ).fetchone()
            if row is not None:
                if (row["session_hash"] != session_hash or row["action"] != action or
                    row["profile_name"] != profile_name or
                    (has_revision_hint and row["profile_revision"] != revision_hint)):
                    connection.rollback()
                    self._error(409, "request_id_conflict", "This action request identifier has already been used.")
                    return
                connection.commit()
                self._send_action_state(row, client_id)
                return
            profile_revision = None
            if expected_profiles is not None:
                current_revision = connection.execute(
                    "SELECT revision FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 1",
                    (profile_name,),
                ).fetchone()
                if current_revision is None:
                    connection.rollback()
                    self._error(409, "profile_unavailable", "This profile has not been published to the backend yet.")
                    return
                profile_revision = int(current_revision["revision"])
                if has_revision_hint and revision_hint != profile_revision:
                    connection.rollback()
                    self._error(409, "profile_revision_changed", "This profile changed since the page loaded. Refreshing it before the action starts.")
                    return
            outstanding = connection.execute(
                "SELECT COUNT(*) FROM action_requests WHERE session_hash = ? "
                "AND state IN ('REQUESTED', 'CLAIMED', 'RUNNING', 'AWAITING_LOCAL_INPUT') "
                "AND (expires_at > ? OR upload_expires_at > ?)",
                (session_hash, now, now),
            ).fetchone()[0]
            if outstanding >= 3:
                connection.rollback()
                self._error(429, "too_many_action_requests", "Finish or wait for an existing CafeLauncher action first.")
                return
            connection.execute(
                "INSERT INTO action_requests "
                "(request_hash, session_hash, action, profile_name, profile_revision, state, created_utc, expires_at, events_json) "
                "VALUES (?, ?, ?, ?, ?, 'REQUESTED', ?, ?, '[]')",
                (
                    request_hash,
                    session_hash,
                    action,
                    profile_name,
                    profile_revision,
                    created_utc,
                    now + ACTION_REQUEST_TTL_SECONDS,
                ),
            )
            row = connection.execute("SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)).fetchone()
            connection.commit()
        self._send_action_state(row, client_id, status_code=201)

    def _claim_action_request(self, request_id: str) -> None:
        if not ACTION_ID.fullmatch(request_id):
            self._error(404, "action_not_found", "Action request was not found.")
            return
        payload = self._action_json_body(2048)
        if payload is None:
            return
        if not isinstance(payload, dict) or set(payload) != {"runnerVersion", "protocolVersion", "claimCapability"}:
            self._error(400, "invalid_action_claim", "Action claim contains missing or unsupported fields.")
            return
        runner_version = payload["runnerVersion"]
        protocol_version = payload["protocolVersion"]
        claim_capability = payload["claimCapability"]
        if (
            not isinstance(runner_version, str)
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", runner_version)
            or isinstance(protocol_version, bool)
            or protocol_version != 1
            or not isinstance(claim_capability, str)
            or not ACTION_ID.fullmatch(claim_capability)
        ):
            self._error(422, "invalid_action_claim", "Runner claim fields are invalid.")
            return

        request_hash = self._action_hash(request_id)
        capability_hash = self._action_hash(claim_capability)
        now = time.time()
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)
            ).fetchone()
            if row is None:
                connection.rollback()
                self._error(404, "action_not_found", "Action request was not found.")
                return
            if row["state"] == "REQUESTED":
                if float(row["expires_at"]) <= now:
                    connection.execute(
                        "UPDATE action_requests SET state = 'EXPIRED' WHERE request_hash = ?", (request_hash,)
                    )
                    connection.commit()
                    self._error(410, "action_expired", "This action request expired. Return to the page and retry.")
                    return
                minimum_version = minimum_runner_version(row["action"])
                if not self._runner_version_is_current(runner_version, minimum_version):
                    detail = (
                        f"Installed runner v{runner_version} is too old; v{minimum_version} or newer is required. "
                        "Use Download CafeLauncher and open the downloaded file once to update this PC, then retry."
                    )
                    step = {"name": "Runner update", "status": "FAILED", "detail": detail}
                    result = self._runner_update_required_result(row["action"], row["profile_name"], runner_version)
                    events = [{"eventId": str(uuid.uuid4()), "state": "FAILED", "createdUtc": _utc_now(), "step": step}]
                    connection.execute(
                        "UPDATE action_requests SET state = 'FAILED', runner_version = ?, events_json = ?, result_json = ?, "
                        "upload_expires_at = ? WHERE request_hash = ? AND state = 'REQUESTED'",
                        (runner_version, _json_bytes(events).decode("utf-8"), _json_bytes(result).decode("utf-8"), now + ACTION_RESULT_TTL_BY_ACTION.get(row["action"], ACTION_RESULT_TTL_SECONDS), request_hash),
                    )
                    row = connection.execute("SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)).fetchone()
                    connection.commit()
                    self._send_action_state(row, request_id)
                    return
                upload_expires = now + ACTION_RESULT_TTL_BY_ACTION.get(row["action"], ACTION_RESULT_TTL_SECONDS)
                connection.execute(
                    "UPDATE action_requests SET state = 'CLAIMED', claim_capability_hash = ?, runner_version = ?, "
                    "upload_expires_at = ? WHERE request_hash = ? AND state = 'REQUESTED'",
                    (capability_hash, runner_version, upload_expires, request_hash),
                )
                row = connection.execute("SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)).fetchone()
                connection.commit()
            elif row["state"] in {"CLAIMED", "RUNNING", "AWAITING_LOCAL_INPUT"}:
                if float(row["upload_expires_at"] or 0) <= now or not hmac.compare_digest(
                    row["claim_capability_hash"] or "", capability_hash
                ):
                    connection.rollback()
                    self._error(409, "action_already_claimed", "This action request has already been claimed.")
                    return
                connection.commit()
            else:
                connection.rollback()
                self._error(409, "action_not_claimable", "This action request is no longer available to run.")
                return
        self._send_json(
            200,
            {
                "requestId": request_id,
                "action": row["action"],
                "profile": row["profile_name"],
                "profileRevision": row["profile_revision"],
                "state": row["state"],
                "requestExpiresUtc": datetime.fromtimestamp(float(row["expires_at"]), timezone.utc).isoformat().replace("+00:00", "Z"),
                "uploadExpiresUtc": datetime.fromtimestamp(float(row["upload_expires_at"]), timezone.utc).isoformat().replace("+00:00", "Z"),
            },
        )

    @staticmethod
    def _runner_version_is_current(version: str, minimum_version: str = MIN_WEB_ACTION_RUNNER_VERSION) -> bool:
        if re.fullmatch(r"\d+\.\d+\.\d+", version) is None:
            return False
        return tuple(int(part) for part in version.split(".")) >= tuple(
            int(part) for part in minimum_version.split(".")
        )

    @staticmethod
    def _runner_update_required_result(action: str, profile: str | None, version: str) -> dict[str, object]:
        minimum_version = minimum_runner_version(action)
        summary = (
            f"This PC's CafeLauncher runner (v{version}) needs an update before it can run this action. "
            f"Download and open the latest CafeLauncher runner (v{minimum_version}), then retry."
        )
        step = {
            "name": "Runner update",
            "status": "FAILED",
            "detail": f"v{version} is older than the required v{minimum_version}.",
        }
        if action == "play-exec":
            cfg_name = PROFILE_CFG_FILES[profile]
            data: dict[str, object] = {
                "steamLaunchRequested": False,
                "cs2AlreadyRunning": False,
                "executionOutcomeKnown": True,
                "cfgName": cfg_name,
                "consoleCommands": [],
            }
        elif action in {"apply-profile", "apply-graphics", "do-all", "logfc", "rdyrepeek"}:
            data = {"executionOutcomeKnown": True}
        else:
            data = {
                "steam": {"status": "NOT_DETECTED", "executable": None, "libraries": [], "activeSessionPresent": False},
                "cs2": {"status": "NOT_UNIQUELY_DETECTED", "installPath": None, "configPath": None},
            }
        return {"summary": summary, "steps": [step], "data": data}

    def _cancel_action_request(self, request_id: str) -> None:
        if not self._check_action_origin():
            return
        browser = self._action_browser_session(require_csrf=True)
        if browser is None:
            return
        session_hash, _session_row = browser
        payload = self._action_json_body(16)
        if payload is None:
            return
        if payload != {}:
            self._error(400, "invalid_action_cancel", "Action cancel body must be an empty JSON object.")
            return
        if not ACTION_ID.fullmatch(request_id):
            self._error(404, "action_not_found", "Action request was not found.")
            return
        request_hash = self._action_hash(request_id)
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM action_requests WHERE request_hash = ? AND session_hash = ?",
                (request_hash, session_hash),
            ).fetchone()
            if row is None:
                connection.rollback()
                self._error(404, "action_not_found", "Action request was not found.")
                return
            accepted = row["state"] not in ACTION_TERMINAL_STATES
            if accepted:
                now_utc = _utc_now()
                if row["state"] == "REQUESTED":
                    connection.execute(
                        "UPDATE action_requests SET state = 'CANCELED', cancel_requested = 1, cancel_requested_utc = ? "
                        "WHERE request_hash = ? AND state = 'REQUESTED'",
                        (now_utc, request_hash),
                    )
                else:
                    connection.execute(
                        "UPDATE action_requests SET cancel_requested = 1, cancel_requested_utc = ? "
                        "WHERE request_hash = ? AND state NOT IN ('COMPLETED','PARTIAL','SKIPPED','FAILED','CANCELED','EXPIRED','INTERRUPTED')",
                        (now_utc, request_hash),
                    )
            row = connection.execute("SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)).fetchone()
            connection.commit()
        self._send_json(
            200,
            {"requestId": request_id, "state": row["state"], "cancelRequested": bool(row["cancel_requested"]), "accepted": accepted},
            cache_control="no-store",
        )

    def _get_action_control(self, request_id: str) -> None:
        if not ACTION_ID.fullmatch(request_id):
            self._error(404, "action_not_found", "Action request was not found.")
            return
        authorization = self.headers.get("Authorization", "")
        scheme, _, capability = authorization.partition(" ")
        if scheme.lower() != "bearer" or not ACTION_ID.fullmatch(capability):
            self._error(401, "runner_authorization_required", "The runner result capability is required.")
            return
        request_hash = self._action_hash(request_id)
        capability_hash = self._action_hash(capability)
        with _connect() as connection:
            row = connection.execute(
                "SELECT claim_capability_hash, state, cancel_requested, upload_expires_at FROM action_requests WHERE request_hash = ?",
                (request_hash,),
            ).fetchone()
        if row is None:
            self._error(404, "action_not_found", "Action request was not found.")
            return
        if not hmac.compare_digest(row["claim_capability_hash"] or "", capability_hash):
            self._error(401, "runner_authorization_required", "The runner result capability is invalid.")
            return
        if float(row["upload_expires_at"] or 0) <= time.time():
            self._error(410, "action_upload_expired", "The result-upload window expired.")
            return
        self._send_json(
            200,
            {"cancelRequested": bool(row["cancel_requested"]), "state": row["state"]},
            cache_control="no-store",
        )

    @staticmethod
    def _validate_action_step(step: object) -> dict[str, str] | None:
        if not isinstance(step, dict) or set(step) != {"name", "status", "detail"}:
            return None
        name, status, detail = step["name"], step["status"], step["detail"]
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 120
            or not isinstance(status, str)
            or status not in ACTION_STEP_STATES
            or not isinstance(detail, str)
            or len(detail) > MAX_ACTION_DETAIL_CHARS
        ):
            return None
        return {"name": name.strip(), "status": status, "detail": detail}

    @staticmethod
    def _validate_action_result(action: str, result: object) -> dict[str, object] | None:
        if not isinstance(result, dict) or set(result) != {"summary", "steps", "data"}:
            return None
        summary, steps, data = result["summary"], result["steps"], result["data"]
        if not isinstance(summary, str) or len(summary) > MAX_ACTION_DETAIL_CHARS:
            return None
        if not isinstance(steps, list) or len(steps) > 32:
            return None
        normalized_steps = []
        for step in steps:
            normalized = ApiHandler._validate_action_step(step)
            if normalized is None:
                return None
            normalized_steps.append(normalized)
        if action == "detect-pc":
            if not isinstance(data, dict) or set(data) != {"steam", "cs2"}:
                return None
            steam, cs2 = data["steam"], data["cs2"]
            if not isinstance(steam, dict) or set(steam) != {"status", "executable", "libraries", "activeSessionPresent"}:
                return None
            if not isinstance(cs2, dict) or set(cs2) != {"status", "installPath", "configPath"}:
                return None
            if (
                not isinstance(steam["status"], str)
                or steam["status"] not in {"DETECTED", "NOT_DETECTED"}
                or not isinstance(steam["activeSessionPresent"], bool)
            ):
                return None
            if not isinstance(cs2["status"], str) or cs2["status"] not in {"DETECTED", "NOT_UNIQUELY_DETECTED"}:
                return None
            paths = [steam["executable"], cs2["installPath"], cs2["configPath"]]
            if any(value is not None and (not isinstance(value, str) or len(value) > 1024) for value in paths):
                return None
            libraries = steam["libraries"]
            if not isinstance(libraries, list) or len(libraries) > 32 or any(
                not isinstance(value, str) or len(value) > 1024 for value in libraries
            ):
                return None
            normalized_data: object = {
                "steam": {
                    "status": steam["status"],
                    "executable": steam["executable"],
                    "libraries": libraries,
                    "activeSessionPresent": steam["activeSessionPresent"],
                },
                "cs2": {
                    "status": cs2["status"],
                    "installPath": cs2["installPath"],
                    "configPath": cs2["configPath"],
                },
            }
        elif action == "play-exec":
            if not isinstance(data, dict) or set(data) != {
                "steamLaunchRequested", "cs2AlreadyRunning", "cfgName", "consoleCommands", "executionOutcomeKnown"
            }:
                return None
            if (
                not isinstance(data["steamLaunchRequested"], bool)
                or not isinstance(data["cs2AlreadyRunning"], bool)
                or not isinstance(data["executionOutcomeKnown"], bool)
            ):
                return None
            cfg_name = data["cfgName"]
            if not isinstance(cfg_name, str) or cfg_name not in set(PROFILE_CFG_FILES.values()):
                return None
            commands = data["consoleCommands"]
            if not isinstance(commands, list) or len(commands) > 2 or any(
                not isinstance(value, str) or len(value) > 200 for value in commands
            ):
                return None
            if commands and commands != [
                "exec cafelauncher_profile_baseline.cfg",
                f"exec {cfg_name}",
            ]:
                return None
            normalized_data = {
                "steamLaunchRequested": data["steamLaunchRequested"],
                "cs2AlreadyRunning": data["cs2AlreadyRunning"],
                "executionOutcomeKnown": data["executionOutcomeKnown"],
                "cfgName": cfg_name,
                "consoleCommands": commands,
            }
        elif action in {"apply-profile", "apply-graphics", "do-all", "logfc", "rdyrepeek"}:
            if not isinstance(data, dict) or set(data) != {"executionOutcomeKnown"}:
                return None
            if not isinstance(data["executionOutcomeKnown"], bool):
                return None
            normalized_data = {"executionOutcomeKnown": data["executionOutcomeKnown"]}
        else:
            return None
        return {"summary": summary, "steps": normalized_steps, "data": normalized_data}

    def _post_action_event(self, request_id: str) -> None:
        if not ACTION_ID.fullmatch(request_id):
            self._error(404, "action_not_found", "Action request was not found.")
            return
        auth_scheme, _, capability = self.headers.get("Authorization", "").partition(" ")
        if auth_scheme.lower() != "bearer" or not ACTION_ID.fullmatch(capability):
            self._error(401, "runner_authorization_required", "A valid runner result capability is required.")
            return
        payload = self._action_json_body(MAX_ACTION_BODY_BYTES)
        if payload is None:
            return
        if not isinstance(payload, dict) or not {"eventId", "state"}.issubset(payload):
            self._error(400, "invalid_action_event", "Action event is missing required fields.")
            return
        event_id, state = payload["eventId"], payload["state"]
        if not isinstance(event_id, str) or not ACTION_EVENT_ID.fullmatch(event_id):
            self._error(422, "invalid_event_id", "eventId must be a UUID.")
            return
        if not isinstance(state, str) or state not in ACTION_PROGRESS_STATES | ACTION_TERMINAL_STATES:
            self._error(422, "invalid_action_state", "Action event state is unsupported.")
            return
        allowed_fields = {"eventId", "state", "step", "result"}
        if set(payload) - allowed_fields:
            self._error(400, "invalid_action_event", "Action event contains unsupported fields.")
            return
        step = None
        if "step" in payload:
            step = self._validate_action_step(payload["step"])
            if step is None:
                self._error(422, "invalid_action_step", "Action step is invalid or too large.")
                return
        result = None
        if state in ACTION_TERMINAL_STATES:
            if "result" not in payload:
                self._error(400, "action_result_required", "A terminal event must include a result.")
                return
        elif "result" in payload:
            self._error(400, "unexpected_action_result", "Only terminal events may include a result.")
            return

        request_hash = self._action_hash(request_id)
        capability_hash = self._action_hash(capability)
        now = time.time()
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM action_requests WHERE request_hash = ?", (request_hash,)
            ).fetchone()
            if row is None:
                connection.rollback()
                self._error(404, "action_not_found", "Action request was not found.")
                return
            if not hmac.compare_digest(row["claim_capability_hash"] or "", capability_hash):
                connection.rollback()
                self._error(401, "runner_authorization_required", "The runner result capability is invalid.")
                return
            if float(row["upload_expires_at"] or 0) <= now:
                connection.rollback()
                self._error(410, "action_upload_expired", "The result-upload window expired.")
                return
            duplicate = connection.execute(
                "SELECT 1 FROM action_events WHERE request_hash = ? AND event_id = ?", (request_hash, event_id)
            ).fetchone()
            if duplicate is not None:
                connection.commit()
                self._send_json(200, {"accepted": True, "duplicate": True, "state": row["state"]})
                return
            if row["state"] in ACTION_TERMINAL_STATES:
                connection.rollback()
                self._error(409, "action_already_finished", "A terminal action result has already been recorded.")
                return
            if row["state"] == "CLAIMED" and state not in {"RUNNING", "FAILED", "CANCELED", "INTERRUPTED"}:
                connection.rollback()
                self._error(409, "invalid_action_transition", "The runner must report RUNNING before this event.")
                return
            if row["state"] in {"REQUESTED", "EXPIRED"}:
                connection.rollback()
                self._error(409, "invalid_action_transition", "An unclaimed request cannot report results.")
                return
            try:
                events = json.loads(row["events_json"])
            except (json.JSONDecodeError, TypeError):
                connection.rollback()
                self._error(503, "action_state_unavailable", "The action event history could not be read.")
                return
            if not isinstance(events, list) or len(events) >= MAX_ACTION_EVENTS:
                connection.rollback()
                self._error(429, "too_many_action_events", "The action has reached its event limit.")
                return
            event = {"eventId": event_id, "state": state, "createdUtc": _utc_now()}
            if step is not None:
                event["step"] = step
            if state in ACTION_TERMINAL_STATES:
                result = self._validate_action_result(row["action"], payload["result"])
                if result is None:
                    connection.rollback()
                    self._error(422, "invalid_action_result", "Action result does not match the bounded schema.")
                    return
                if row["action"] in {"play-exec", "apply-profile", "apply-graphics"}:
                    outcome_known = result["data"]["executionOutcomeKnown"]
                    if outcome_known == (state == "INTERRUPTED"):
                        connection.rollback()
                        self._error(422, "invalid_action_result", "Play + Exec outcome certainty does not match its terminal state.")
                        return
                event["result"] = result
            events.append(event)
            connection.execute(
                "INSERT INTO action_events (request_hash, event_id, created_utc) VALUES (?, ?, ?)",
                (request_hash, event_id, event["createdUtc"]),
            )
            connection.execute(
                "UPDATE action_requests SET state = ?, events_json = ?, result_json = ? "
                "WHERE request_hash = ?",
                (
                    state,
                    _json_bytes(events).decode("utf-8"),
                    _json_bytes(result).decode("utf-8") if result is not None else row["result_json"],
                    request_hash,
                ),
            )
            connection.commit()
        self._send_json(200, {"accepted": True, "duplicate": False, "state": state})

    @staticmethod
    def _revision_row(profile_name: str, revision: int | None = None) -> sqlite3.Row | None:
        with _connect() as connection:
            if revision is None:
                return connection.execute(
                    "SELECT * FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 1",
                    (profile_name,),
                ).fetchone()
            return connection.execute(
                "SELECT * FROM profile_revisions WHERE profile_name = ? AND revision = ?",
                (profile_name, revision),
            ).fetchone()

    def _send_revision_value(self, row: sqlite3.Row, field: str, content_type: str) -> None:
        value = row[field]
        body = value.encode("utf-8") if isinstance(value, str) else bytes(value)
        etag = f'"{row["profile_name"]}-{row["revision"]}"'
        if self.headers.get("If-None-Match") == etag:
            self._status = 304
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        self._send_bytes(
            200,
            body,
            content_type,
            cache_control="no-cache",
            headers={"ETag": etag, "X-Profile-Revision": str(row["revision"])},
        )

    @staticmethod
    def _valid_cfg(value: object) -> bool:
        try:
            validate_cfg(value, max_bytes=MAX_CFG_BYTES)
            return True
        except ValueError:
            return False

    def _send_viewer_asset(self, asset_name: str) -> None:
        assets = {
            "app": ("app.html", "text/html; charset=utf-8"),
            "app.css": ("app.css", "text/css; charset=utf-8"),
            "app.js": ("app.js", "text/javascript; charset=utf-8"),
            "favicon.png": ("favicon.png", "image/png"),
            "viewer": ("viewer.html", "text/html; charset=utf-8"),
            "viewer.css": ("viewer.css", "text/css; charset=utf-8"),
            "viewer.js": ("viewer.js", "text/javascript; charset=utf-8"),
            "status.css": ("status.css", "text/css; charset=utf-8"),
            "status.js": ("status.js", "text/javascript; charset=utf-8"),
        }
        asset = assets.get(asset_name)
        if asset is None:
            self._error(404, "not_found", "Viewer asset was not found.")
            return
        filename, content_type = asset
        try:
            body = (Path(__file__).resolve().parent / "web" / filename).read_bytes()
        except OSError:
            self._error(503, "viewer_unavailable", "The profile viewer is unavailable.")
            return
        headers = {"Referrer-Policy": "no-referrer"}
        if filename in {"app.html", "viewer.html"}:
            headers["Content-Security-Policy"] = (
                "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            )
            headers["X-Frame-Options"] = "DENY"
        if filename == "app.html":
            origin = self._editor_origin()
            editor_link = (self._editor_enabled() and origin is not None
                           and len(self.headers.get_all("Host", [])) == 1
                           and self.headers.get("Host", "").lower() == urlsplit(origin).netloc.lower())
            body = body.replace(b"<!-- PROFILE_EDITOR_LINK -->",
                                b'<a class="profile-editor-link" href="/editor">Edit Profile</a>' if editor_link else b"")
            body = body.replace(b"<!-- EDITOR_PREVIEW_REVIEW_ENTRY -->",
                                EDITOR_PREVIEW_ENTRY if _editor_preview_review_enabled() else b"")
            body = body.replace(b"@@APP_VERSION@@", html.escape(APP_VERSION).encode("ascii"))
            body = body.replace(b"@@APP_UPDATED_UTC@@", _app_page_updated_utc().encode("ascii"))
        self._send_bytes(200, body, content_type, cache_control="no-cache", headers=headers)

    @staticmethod
    def _editor_origin() -> str | None:
        configured = os.environ.get("CAFELAUNCHER_EDITOR_ORIGIN", "").strip()
        if not configured:
            return None
        try:
            parsed = urlsplit(configured)
            if (
                parsed.scheme != "https" or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            ):
                return None
            port = parsed.port
        except ValueError:
            return None
        host = parsed.hostname.lower()
        authority = host if port in (None, 443) else f"{host}:{port}"
        return f"https://{authority}"

    def _editor_enabled(self) -> bool:
        return (os.environ.get("CAFELAUNCHER_EDITOR_ENABLED") == "1"
                and os.environ.get("CAFELAUNCHER_EDITOR_AUTH_MODE") == "profile-password-v1"
                and self._editor_origin() is not None)

    def _check_editor_static_host(self) -> bool:
        expected = self._editor_origin()
        if not self._editor_enabled() or expected is None:
            self._error(404, "editor_unavailable", "The profile editor is not enabled.")
            return False
        if len(self.headers.get_all("Host", [])) != 1 or self.headers.get("Host", "").lower() != urlsplit(expected).netloc.lower():
            self._editor_rejected_audit("request", "origin_or_fetch_metadata")
            self._error(403, "cross_origin_request", "Editor host is invalid.")
            return False
        return True

    def _check_editor_origin(self) -> bool:
        expected = self._editor_origin()
        if not self._editor_enabled() or expected is None:
            self._error(404, "editor_unavailable", "The profile editor is not enabled.")
            return False
        origin = self.headers.get("Origin", "")
        fetch_site = self.headers.get("Sec-Fetch-Site", "")
        expected_host = urlsplit(expected).netloc.lower()
        # Same-origin browser GET fetches normally omit Origin. Accept only
        # that exact browser case; writes/bootstrap require an explicit Origin.
        browser_read = self.command == "GET" and not origin and fetch_site == "same-origin"
        duplicates = any(len(self.headers.get_all(name, [])) > 1 for name in ("Origin", "Host", "Sec-Fetch-Site"))
        if duplicates or any(self.headers.get_all(name, []) for name in ("X-Cafe-Profile", "X-Profile-Name")) or (origin != expected and not browser_read) or self.headers.get("Host", "").lower() != expected_host or fetch_site != "same-origin":
            self._editor_rejected_audit("request", "origin_or_fetch_metadata")
            self._error(403, "cross_origin_request", "Editor requests must come from the private CafeLauncher origin.")
            return False
        return True

    @staticmethod
    def _editor_hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _editor_audit_connection(connection: sqlite3.Connection, event: str, outcome: str, detail_code: str, *, subject_hash: str | None = None, profile_name: str | None = None) -> None:
        connection.execute(
            "INSERT INTO editor_audit_events(occurred_utc, event, outcome, subject_hash, profile_name, detail_code) VALUES (?, ?, ?, ?, ?, ?)",
            (_utc_now(), event, outcome, subject_hash, profile_name, detail_code),
        )

    @staticmethod
    def _editor_rejected_audit_connection(connection: sqlite3.Connection, event: str, detail_code: str) -> None:
        """Bound all rejection audit rows globally; no attacker-derived keys.
        Caller holds DB_LOCK and an immediate write transaction. Accepted/replay
        audit rows are independent and are never pruned by this budget."""
        now = time.time()
        row = connection.execute(
            "SELECT window_started, written FROM editor_rejected_audit_budget WHERE singleton = 1",
        ).fetchone()
        started, written = (now, 0) if row is None or float(row["window_started"]) + EDITOR_REJECTED_AUDIT_WINDOW_SECONDS <= now else (float(row["window_started"]), int(row["written"]))
        if written >= EDITOR_REJECTED_AUDIT_WINDOW_LIMIT:
            return
        connection.execute(
            "INSERT OR REPLACE INTO editor_rejected_audit_budget(singleton, window_started, written) VALUES (1, ?, ?)",
            (started, written + 1),
        )
        # Only fixed call-site event/detail codes; never request-supplied
        # subject, profile, cookie, token, address, or path in rejection rows.
        ApiHandler._editor_audit_connection(connection, event, "rejected", detail_code)
        connection.execute(
            "DELETE FROM editor_audit_events WHERE outcome = 'rejected' AND event_id < "
            "(SELECT event_id FROM editor_audit_events WHERE outcome = 'rejected' ORDER BY event_id DESC LIMIT 1 OFFSET ?)",
            (EDITOR_REJECTED_AUDIT_RETAIN_LIMIT - 1,),
        )

    def _editor_rejected_audit(self, event: str, detail_code: str) -> None:
        try:
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                self._editor_rejected_audit_connection(connection, event, detail_code)
                connection.commit()
        except (sqlite3.Error, OSError):
            # Audit failure cannot turn a rejection into successful authority.
            pass

    def _editor_owner_budget(self, connection: sqlite3.Connection, owner_hash: str, binding: str, now: float) -> bool:
        row = connection.execute(
            "SELECT window_started, issued FROM editor_owner_limits WHERE owner_key_hash = ?", (owner_hash,),
        ).fetchone()
        started, issued = (now, 0) if row is None or float(row["window_started"]) + EDITOR_AUTH_WINDOW_SECONDS <= now else (float(row["window_started"]), int(row["issued"]))
        if issued >= EDITOR_OWNER_ISSUE_LIMIT:
            return False
        # An exact key-id rotation retains the issuance budget but invalidates
        # old credential sessions. Retire only sessions belonging to that key.
        connection.execute("DELETE FROM editor_sessions WHERE owner_key_hash = ? AND credential_binding != ?", (owner_hash, binding))
        count = connection.execute("SELECT COUNT(*) FROM editor_sessions WHERE owner_key_hash = ?", (owner_hash,)).fetchone()[0]
        if count >= EDITOR_OWNER_MAX_SESSIONS:
            return False
        connection.execute("INSERT OR REPLACE INTO editor_owner_limits(owner_key_hash, window_started, issued) VALUES (?, ?, ?)", (owner_hash, started, issued + 1))
        return True

    @staticmethod
    def _editor_password_bytes(value: object) -> bytes | None:
        if not isinstance(value, str) or len(value) > EDITOR_PASSWORD_MAX_BYTES:
            return None
        try:
            normalized = unicodedata.normalize("NFC", value)
            encoded = normalized.encode("utf-8")
        except UnicodeError:
            return None
        if len(normalized) < EDITOR_PASSWORD_MIN_CHARS or len(encoded) > EDITOR_PASSWORD_MAX_BYTES or "\x00" in normalized:
            return None
        return encoded

    @staticmethod
    def _editor_password_hash(password: bytes, salt: bytes) -> bytes:
        return hashlib.scrypt(password, salt=salt, n=EDITOR_PASSWORD_SCRYPT_N, r=EDITOR_PASSWORD_SCRYPT_R,
                              p=EDITOR_PASSWORD_SCRYPT_P, maxmem=EDITOR_PASSWORD_SCRYPT_MAXMEM, dklen=32)

    @staticmethod
    def _editor_credential_row(connection: sqlite3.Connection, profile: str) -> sqlite3.Row | None:
        return connection.execute("SELECT * FROM editor_profile_credentials WHERE profile_name = ?", (profile,)).fetchone()

    @staticmethod
    def _editor_credential_valid(row: sqlite3.Row | None) -> bool:
        return bool(row is not None and row["enabled"] == 1 and row["algorithm"] == EDITOR_PASSWORD_KDF_NAME
                    and type(row["generation"]) is int and 1 <= row["generation"] < (1 << 63)
                    and isinstance(row["salt"], bytes) and len(row["salt"]) == 32
                    and isinstance(row["verifier"], bytes) and len(row["verifier"]) == 32)

    @staticmethod
    def _editor_credential_binding(profile: str, generation: int) -> str:
        return hashlib.sha256(_json_bytes(["profile-password-v1", profile, generation])).hexdigest()

    @staticmethod
    def _editor_session_active(connection: sqlite3.Connection, row: sqlite3.Row | None) -> bool:
        if row is None or float(row["expires_at"]) <= time.time() or row["profile_name"] not in PROFILE_CFG_FILES:
            return False
        credential = ApiHandler._editor_credential_row(connection, row["profile_name"])
        return bool(ApiHandler._editor_credential_valid(credential)
                    and credential["generation"] == row["credential_generation"]
                    and hmac.compare_digest(ApiHandler._editor_credential_binding(row["profile_name"], credential["generation"]), row["credential_binding"]))

    @staticmethod
    def _editor_password_attempt(connection: sqlite3.Connection, profile: str, *, reset: bool = False) -> bool:
        """Consume bounded pre-KDF admission, with fixed bucket cardinality."""
        now = time.time()
        suffix = profile if profile in PROFILE_CFG_FILES else "unknown"
        buckets = (("reset-global", EDITOR_PASSWORD_RESET_LIMIT), ("reset-" + suffix, EDITOR_PASSWORD_PROFILE_LIMIT)) if reset else (("login-global", EDITOR_PASSWORD_GLOBAL_LIMIT), ("login-" + suffix, EDITOR_PASSWORD_PROFILE_LIMIT))
        updates = []
        for bucket, limit in buckets:
            row = connection.execute("SELECT window_started, attempts FROM editor_password_attempts WHERE bucket = ?", (bucket,)).fetchone()
            start, attempts = (now, 0) if row is None or float(row["window_started"]) + EDITOR_PASSWORD_WINDOW_SECONDS <= now else (float(row["window_started"]), int(row["attempts"]))
            if attempts >= limit:
                return False
            updates.append((bucket, start, attempts + 1))
        connection.executemany("INSERT OR REPLACE INTO editor_password_attempts(bucket, window_started, attempts) VALUES (?, ?, ?)", updates)
        return True

    def _editor_body(self, maximum: int) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.close_connection = True
            self._error(400, "invalid_content_length", "Content-Length is invalid.")
            return None
        if length < 0 or length > maximum:
            self.close_connection = True
            self._error(413, "request_too_large", "Request body exceeds the allowed size.")
            return None
        deadline = time.monotonic() + EDITOR_BODY_DEADLINE_SECONDS
        original_timeout = self.connection.gettimeout()
        data = bytearray()
        status = None
        try:
            while len(data) < length:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    status = 408
                    break
                self.connection.settimeout(remaining)
                chunk = self.rfile.read1(min(65536, length - len(data)))
                if not chunk:
                    status = 400
                    break
                data.extend(chunk)
            if status is None and time.monotonic() > deadline:
                status = 408
        except (TimeoutError, OSError):
            status = 408
        finally:
            self.connection.settimeout(original_timeout)
        if status is not None:
            self.close_connection = True
            self._error(status, "editor_body_timeout" if status == 408 else "incomplete_body", "Editor request body was not completely received in time.")
            return None
        return bytes(data)

    def _editor_closed_json(self, maximum: int) -> object | None:
        if len(self.headers.get_all("Content-Type", [])) != 1 or self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/json":
            self._error(415, "unsupported_media_type", "Editor requests must use application/json.")
            return None
        if len(self.headers.get_all("Content-Length", [])) != 1 or self.headers.get_all("Transfer-Encoding", []):
            self._error(400, "invalid_editor_request", "Invalid editor request.")
            return None
        raw = self._editor_body(maximum)
        if raw is None:
            return None
        def unique(pairs):
            result = {}
            for name, value in pairs:
                if name in result:
                    raise ValueError("duplicate JSON field")
                result[name] = value
            return result
        try:
            payload = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_json_constant)
            if payload is None:
                raise ValueError("missing JSON object")
            return payload
        except (ValueError, UnicodeError, RecursionError):
            self._error(400, "invalid_editor_request", "Invalid editor request.")
            return None

    @staticmethod
    def _editor_bundle_digest(profile: object, graphics: object, cfg: object) -> str:
        return hashlib.sha256(_json_bytes({"profile": profile, "graphics": graphics, "cfg": cfg})).hexdigest()

    def _editor_session(self, *, require_csrf: bool, profile_name: str | None = None, quota: str | None = None) -> sqlite3.Row | None:
        if not self._check_editor_origin():
            return None
        cookie_header = self.headers.get("Cookie", "")
        if any(len(self.headers.get_all(name, [])) > 1 for name in ("Cookie", "X-Cafe-Editor-CSRF")) or sum(part.strip().partition("=")[0].strip() == EDITOR_SESSION_COOKIE for part in cookie_header.split(";")) > 1:
            self._editor_rejected_audit("request", "duplicate_session_header")
            self._error(403, "editor_session_header_rejected", "The editor session headers are invalid.")
            return None
        try:
            cookie = SimpleCookie()
            cookie.load(cookie_header)
            value = cookie[EDITOR_SESSION_COOKIE].value
        except (CookieError, KeyError, TypeError, ValueError):
            self._editor_rejected_audit("session", "missing_or_malformed")
            self._error(401, "editor_session_required", "Open the profile editor and authenticate again.")
            return None
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
            self._editor_rejected_audit("session", "missing_or_malformed")
            self._error(401, "editor_session_invalid", "The editor session is invalid.")
            return None
        session_hash = self._editor_hash(value)
        with _connect() as connection:
            row = connection.execute(
                "SELECT session_hash, csrf_hash, expires_at, credential_binding, profile_name, credential_generation FROM editor_sessions WHERE session_hash = ?",
                (session_hash,),
            ).fetchone()
            active = self._editor_session_active(connection, row)
        if not active:
            self._editor_rejected_audit("session", "expired_or_unknown")
            self._error(401, "editor_session_expired", "The editor session expired or was revoked. Authenticate again.")
            return None
        if profile_name is not None and profile_name != row["profile_name"]:
            self._editor_rejected_audit("session", "profile_scope")
            self._error(403, "editor_profile_forbidden", "This editor session cannot access that profile.")
            return None
        if require_csrf:
            csrf = self.headers.get("X-Cafe-Editor-CSRF", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf) or not hmac.compare_digest(self._editor_hash(csrf), row["csrf_hash"]):
                self._editor_rejected_audit("request", "csrf")
                self._error(403, "csrf_rejected", "Reload the profile editor before retrying.")
                return None
        if quota is not None and not self.server.editor_profile_budget(row["profile_name"], quota):
            self.close_connection = True
            self._send_json(429, {"error": "editor_profile_rate_limited", "message": "Too many editor requests for this profile. Try again later."}, headers={"Retry-After": "60"})
            return None
        return row

    def _editor_login_rejected(self) -> None:
        self._editor_rejected_audit("bootstrap", "invalid_profile_login")
        self._error(401, "unauthorized", "Profile or password is incorrect, or editing is unavailable.")

    def _editor_authenticate(self) -> None:
        if not self._check_editor_origin():
            return
        if self.headers.get_all("Authorization", []) or any(self.headers.get_all(name, []) for name in ("X-Cafe-Editor-Key-Id", "X-Cafe-Editor-Identity", "X-Cafe-Editor-Timestamp", "X-Cafe-Editor-Nonce", "X-Cafe-Editor-Signature")):
            self._editor_login_rejected()
            return
        payload = self._editor_closed_json(2048)
        if payload is None:
            return
        if not isinstance(payload, dict) or set(payload) != {"profileName", "password"} or not isinstance(payload["profileName"], str) or len(payload["profileName"]) > 64:
            self._editor_login_rejected()
            return
        profile = payload["profileName"]
        password = self._editor_password_bytes(payload["password"])
        if password is None:
            self._editor_login_rejected()
            return
        if not EDITOR_PASSWORD_KDF_SLOTS.acquire(blocking=False):
            self._error(429, "editor_auth_rate_limited", "Try signing in again later.")
            return
        try:
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                if not self._editor_password_attempt(connection, profile):
                    connection.rollback()
                    self._error(429, "editor_auth_rate_limited", "Try signing in again later.")
                    return
                credential = self._editor_credential_row(connection, profile) if profile in PROFILE_CFG_FILES else None
                connection.commit()
            valid = self._editor_credential_valid(credential)
            salt = credential["salt"] if valid else EDITOR_PASSWORD_DUMMY_SALT
            expected = credential["verifier"] if valid else EDITOR_PASSWORD_DUMMY_VERIFIER
            computed = self._editor_password_hash(password, salt)
            matched = hmac.compare_digest(computed, expected)
            if not valid or not matched:
                self._editor_login_rejected()
                return
            session_value, csrf_value = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            now = time.time()
            generation = credential["generation"]
            binding = self._editor_credential_binding(profile, generation)
            owner_hash = self._editor_hash("editor-profile:" + profile)
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                fresh = self._editor_credential_row(connection, profile)
                if not self._editor_credential_valid(fresh) or fresh["generation"] != generation or fresh["salt"] != salt or not hmac.compare_digest(fresh["verifier"], expected):
                    connection.rollback()
                    self._editor_login_rejected()
                    return
                connection.execute("DELETE FROM editor_sessions WHERE expires_at <= ?", (now,))
                if not self._editor_owner_budget(connection, owner_hash, binding, now):
                    connection.rollback()
                    self._error(429, "editor_session_limit", "Too many active or recently issued sessions. Try again later.")
                    return
                self._editor_audit_connection(connection, "bootstrap", "accepted", "profile_authenticated", profile_name=profile)
                connection.execute(
                    "INSERT INTO editor_sessions(session_hash, csrf_hash, credential_binding, owner_key_hash, profile_name, credential_generation, created_utc, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (self._editor_hash(session_value), self._editor_hash(csrf_value), binding, owner_hash, profile, generation, _utc_now(), now + EDITOR_SESSION_TTL_SECONDS),
                )
                connection.commit()
        except (sqlite3.Error, OSError, ValueError, MemoryError):
            self._error(503, "editor_auth_unavailable", "Editor authentication is temporarily unavailable.")
            return
        finally:
            EDITOR_PASSWORD_KDF_SLOTS.release()
        schema = viewer_schema()
        # Copy reads only public saved graphics. These canonical rules and
        # source names are validation metadata, not additional editor scope.
        schema["graphicsCopy"] = {"profiles": list(PROFILE_CFG_FILES),
                                  "rules": GRAPHICS_RULES,
                                  "required": sorted(GRAPHICS_REQUIRED_SETTINGS)}
        schema["profiles"] = [item for item in schema["profiles"] if item["name"] == profile]
        self._send_json(200, {
            "csrfToken": csrf_value, "expiresInSeconds": EDITOR_SESSION_TTL_SECONDS,
            "schema": schema, "runnerActionsAvailable": self._action_origin() == self._editor_origin(),
            "profileName": profile, "authMethod": "profile-password",
        }, headers={"Set-Cookie": f"{EDITOR_SESSION_COOKIE}={session_value}; Path=/v1/editor; Max-Age={EDITOR_SESSION_TTL_SECONDS}; Secure; HttpOnly; SameSite=Strict", "Vary": "Origin"})

    def _editor_logout(self) -> None:
        session = self._editor_session(require_csrf=True)
        if session is None:
            return
        payload = self._editor_closed_json(64)
        if payload is None:
            return
        if payload != {}:
            self._error(400, "invalid_editor_request", "Invalid editor request.")
            return
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM editor_sessions WHERE session_hash = ?", (session["session_hash"],))
            connection.commit()
        self._send_json(200, {"signedOut": True}, cache_control="no-store", headers={
            "Set-Cookie": f"{EDITOR_SESSION_COOKIE}=; Path=/v1/editor; Max-Age=0; Secure; HttpOnly; SameSite=Strict", "Vary": "Origin"})

    @staticmethod
    def editor_admin_reset(operation: str, profile: str, request_id: str) -> dict:
        """Local trusted admin bridge helper ONLY. No public route invokes it."""
        if operation not in ("issue-reset", "cancel-reset") or not isinstance(profile, str) or profile not in PROFILE_CFG_FILES or not isinstance(request_id, str) or not EDITOR_REQUEST_ID.fullmatch(request_id):
            return {"ok": False, "error": "invalid_request"}
        origin = ApiHandler._editor_origin()
        if not origin or os.environ.get("CAFELAUNCHER_EDITOR_ENABLED") != "1" or os.environ.get("CAFELAUNCHER_EDITOR_AUTH_MODE") != "profile-password-v1":
            return {"ok": False, "error": "editor_unavailable"}
        now = time.time()
        request_hash = ApiHandler._editor_hash(request_id)
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("DELETE FROM editor_reset_admin_receipts WHERE expires_at <= ?", (now,))
            prior = connection.execute("SELECT profile_name, operation FROM editor_reset_admin_receipts WHERE request_hash = ?", (request_hash,)).fetchone()
            if prior is not None:
                connection.rollback()
                if operation == "cancel-reset" and prior["profile_name"] == profile and prior["operation"] == operation:
                    return {"ok": True, "data": {"profileName": profile, "requestId": request_id, "revoked": True}}
                return {"ok": False, "error": "request_reuse"}
            credential = ApiHandler._editor_credential_row(connection, profile)
            generation = credential["generation"] if credential is not None else 0
            if type(generation) is not int or generation < 0 or generation >= (1 << 63) - 1:
                connection.rollback()
                return {"ok": False, "error": "credential_unavailable"}
            if operation == "issue-reset":
                grant = secrets.token_urlsafe(32)
                expires = now + EDITOR_RESET_TTL_SECONDS
                connection.execute("INSERT OR REPLACE INTO editor_reset_grants(profile_name, grant_hash, credential_generation, expires_at) VALUES (?, ?, ?, ?)", (profile, ApiHandler._editor_hash(grant), generation, expires))
                data = {"profileName": profile, "requestId": request_id, "resetUrl": origin + "/profile-reset#" + grant, "expiresUtc": datetime.fromtimestamp(expires, timezone.utc).isoformat()}
            else:
                connection.execute("DELETE FROM editor_reset_grants WHERE profile_name = ?", (profile,))
                data = {"profileName": profile, "requestId": request_id, "revoked": True}
            connection.execute("INSERT INTO editor_reset_admin_receipts(request_hash, profile_name, operation, expires_at) VALUES (?, ?, ?, ?)", (request_hash, profile, operation, now + EDITOR_RESET_ADMIN_RECEIPT_TTL))
            ApiHandler._editor_audit_connection(connection, "admin_reset", "accepted", operation, profile_name=profile)
            connection.commit()
        return {"ok": True, "data": data}

    @staticmethod
    def editor_admin_list() -> dict:
        """Local trusted admin bridge helper ONLY; no credential bytes returned."""
        now = time.time()
        with _connect() as connection:
            result = []
            for profile in PROFILE_CFG_FILES:
                credential = ApiHandler._editor_credential_row(connection, profile)
                grant = connection.execute("SELECT expires_at, credential_generation FROM editor_reset_grants WHERE profile_name = ?", (profile,)).fetchone()
                generation = credential["generation"] if credential is not None else 0
                result.append({"name": profile, "passwordConfigured": ApiHandler._editor_credential_valid(credential),
                               "resetPending": bool(grant is not None and grant["expires_at"] > now and grant["credential_generation"] == generation)})
        return {"ok": True, "data": {"profiles": result}}

    def _editor_reset_rejected(self) -> None:
        self._editor_rejected_audit("reset", "invalid_reset")
        self._error(400, "invalid_editor_reset", "Reset link is invalid or expired, or password does not meet requirements.")

    def _editor_reset(self) -> None:
        if not self._check_editor_origin():
            return
        # The high-entropy grant itself is the one-use CSRF authority. Require
        # explicit same-origin JSON and custom intent; never use a session cookie.
        if self.headers.get_all("X-Cafe-Reset-Intent", []) != ["reset-password"] or self.headers.get_all("Authorization", []):
            self._editor_reset_rejected()
            return
        payload = self._editor_closed_json(2048)
        if payload is None:
            return
        if not isinstance(payload, dict) or set(payload) != {"grant", "password"} or not isinstance(payload["grant"], str) or not EDITOR_REQUEST_ID.fullmatch(payload["grant"]):
            self._editor_reset_rejected()
            return
        password = self._editor_password_bytes(payload["password"])
        if password is None:
            self._editor_reset_rejected()
            return
        grant_hash = self._editor_hash(payload["grant"])
        if not EDITOR_PASSWORD_KDF_SLOTS.acquire(blocking=False):
            self._error(429, "editor_auth_rate_limited", "Try again later.")
            return
        try:
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                grant = connection.execute("SELECT profile_name, credential_generation, expires_at FROM editor_reset_grants WHERE grant_hash = ?", (grant_hash,)).fetchone()
                if grant is None or grant["profile_name"] not in PROFILE_CFG_FILES or grant["expires_at"] <= time.time():
                    connection.rollback()
                    self._editor_reset_rejected()
                    return
                profile = grant["profile_name"]
                credential = self._editor_credential_row(connection, profile)
                generation = credential["generation"] if credential is not None else 0
                if generation != grant["credential_generation"] or type(generation) is not int or not 0 <= generation < (1 << 63) - 1:
                    connection.rollback()
                    self._editor_reset_rejected()
                    return
                if not self._editor_password_attempt(connection, profile, reset=True):
                    connection.rollback()
                    self._error(429, "editor_auth_rate_limited", "Try again later.")
                    return
                connection.commit()
            salt = secrets.token_bytes(32)
            verifier = self._editor_password_hash(password, salt)
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                current = self._editor_credential_row(connection, profile)
                fresh_generation = current["generation"] if current is not None else 0
                fresh_grant = connection.execute("SELECT profile_name, credential_generation, expires_at FROM editor_reset_grants WHERE grant_hash = ?", (grant_hash,)).fetchone()
                if (fresh_grant is None or fresh_grant["profile_name"] != profile or fresh_grant["expires_at"] <= time.time()
                        or fresh_generation != generation or fresh_grant["credential_generation"] != generation):
                    connection.rollback()
                    self._editor_reset_rejected()
                    return
                connection.execute("DELETE FROM editor_reset_grants WHERE profile_name = ? AND grant_hash = ?", (profile, grant_hash))
                connection.execute("INSERT OR REPLACE INTO editor_profile_credentials(profile_name, algorithm, salt, verifier, generation, enabled, changed_utc) VALUES (?, ?, ?, ?, ?, 1, ?)", (profile, EDITOR_PASSWORD_KDF_NAME, salt, verifier, generation + 1, _utc_now()))
                connection.execute("DELETE FROM editor_sessions WHERE profile_name = ?", (profile,))
                self._editor_audit_connection(connection, "reset", "accepted", "password_replaced", profile_name=profile)
                connection.commit()
        except (sqlite3.Error, OSError, ValueError, MemoryError):
            self._error(503, "editor_auth_unavailable", "Editor authentication is temporarily unavailable.")
            return
        finally:
            EDITOR_PASSWORD_KDF_SLOTS.release()
        self._send_json(200, {"reset": True})

    def _editor_current(self, profile_name: str) -> dict[str, object] | None:
        row = self._revision_row(profile_name)
        if row is None:
            self._error(404, "not_found", "Profile has not been published.")
            return None
        profile = json.loads(row["profile_json"])
        graphics = json.loads(row["graphics_json"])
        cfg = row["cfg_text"]
        return {
            "profile": profile,
            "graphics": graphics,
            "cfg": cfg,
            "revision": row["revision"],
            "createdUtc": row["created_utc"],
            "baseDigest": self._editor_bundle_digest(profile, graphics, cfg),
        }

    @staticmethod
    def _editor_save_validate(payload: object) -> tuple[int, dict] | None:
        if not isinstance(payload, dict) or set(payload) not in ({"requestId", "expectedRevision", "baseDigest", "profile", "graphics", "cfg"}, {"requestId", "expectedRevision", "baseDigest", "profile", "graphics", "cfg", "cfgEdits"}):
            return 400, {"error": "invalid_editor_save", "message": "Editor save contains unsupported or missing fields."}
        if not isinstance(payload["requestId"], str) or not EDITOR_REQUEST_ID.fullmatch(payload["requestId"]):
            return 400, {"error": "invalid_request_id", "message": "requestId must be a random 43-character value."}
        if type(payload["expectedRevision"]) is not int or not 1 <= payload["expectedRevision"] <= (1 << 63) - 1:
            return 400, {"error": "invalid_revision", "message": "expectedRevision must be a positive integer."}
        if not isinstance(payload["baseDigest"], str) or not re.fullmatch(r"[0-9a-f]{64}", payload["baseDigest"]):
            return 400, {"error": "invalid_base_digest", "message": "baseDigest must be a SHA-256 digest."}
        return None

    @staticmethod
    def _editor_save_transaction(connection: sqlite3.Connection, profile_name: str, payload: dict, receipt_scope: str, *, actor: str) -> tuple[int, dict, bool]:
        """Shared exact validation, CAS and durable receipt. Authorized caller owns transaction."""
        event = "admin_save" if actor == "admin" else "save"
        request_digest = ApiHandler._editor_hash(_json_bytes({"profileName": profile_name, "save": payload}).decode("utf-8"))
        request_hash = ApiHandler._editor_hash(payload["requestId"])
        receipt = connection.execute(
            "SELECT request_digest, response_json, expires_at FROM editor_receipts WHERE session_hash = ? AND request_hash = ?",
            (receipt_scope, request_hash),
        ).fetchone()
        if receipt is not None:
            if float(receipt["expires_at"]) <= time.time() or receipt["request_digest"] != request_digest:
                return 409, {"error": "request_reuse_conflict", "message": "That request id was already used for a different save."}, False
            ApiHandler._editor_audit_connection(connection, event, "replayed", "idempotent_receipt", profile_name=profile_name)
            return 200, json.loads(receipt["response_json"]), True
        row = connection.execute(
            "SELECT revision, created_utc, profile_json, graphics_json, cfg_text FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 1", (profile_name,),
        ).fetchone()
        if row is None:
            return 404, {"error": "not_found", "message": "Profile has not been published."}, False
        current = row["revision"]
        current_digest = ApiHandler._editor_bundle_digest(json.loads(row["profile_json"]), json.loads(row["graphics_json"]), row["cfg_text"])
        if current != payload["expectedRevision"] or not hmac.compare_digest(current_digest, payload["baseDigest"]):
            return 409, {"error": "revision_conflict", "message": "Profile changed since this editor loaded it.", "currentRevision": current, "currentDigest": current_digest}, False
        if actor == "player" and payload["cfg"] != row["cfg_text"]:
            return 422, {"error": "editor_cfg_opaque", "message": "The profile editor preserves the current CFG. Ask the private administrator to replace CFG text."}, False
        try:
            profile = normalize_profile(profile_name, payload["profile"], allow_legacy_cfg_url=False)
            graphics = normalize_graphics(profile_name, payload["graphics"], profile)
            cfg = validate_cfg(payload["cfg"], max_bytes=MAX_CFG_BYTES)
            if "cfgEdits" in payload:
                if actor != "player":
                    raise ValueError("Unsupported admin typed CFG edit.")
                cfg = validate_cfg(apply_editor_cfg_edits(cfg, payload["cfgEdits"], voice_keys=(profile["VoicePushToTalkKey"], json.loads(row["profile_json"]).get("VoicePushToTalkKey", ""))), max_bytes=MAX_CFG_BYTES)
            profile_json = _json_bytes(profile).decode("utf-8")
            graphics_json = _json_bytes(graphics).decode("utf-8")
        except (ValueError, TypeError, RecursionError):
            return 422, {"error": "invalid_editor_save", "message": "Profile, graphics or CFG validation failed."}, False
        saved_digest = ApiHandler._editor_bundle_digest(profile, graphics, cfg)
        unchanged = hmac.compare_digest(current_digest, saved_digest)
        created_utc = row["created_utc"] if unchanged else _utc_now()
        new_revision = current
        if not unchanged:
            if current >= (1 << 63) - 1:
                return 409, {"error": "revision_exhausted", "message": "Profile revision capacity is exhausted."}, False
            new_revision = current + 1
            connection.execute(
                "INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) VALUES (?, ?, ?, ?, ?, ?)",
                (profile_name, new_revision, created_utc, profile_json, graphics_json, cfg),
            )
            _mark_github_mirror_dirty(connection)
        response = {"profile": profile_name, "revision": new_revision, "createdUtc": created_utc, "unchanged": unchanged, "baseDigest": saved_digest}
        connection.execute(
            "INSERT INTO editor_receipts(session_hash, request_hash, request_digest, response_json, expires_at, created_utc) VALUES (?, ?, ?, ?, ?, ?)",
            (receipt_scope, request_hash, request_digest, _json_bytes(response).decode("utf-8"), time.time() + EDITOR_RECEIPT_TTL_SECONDS, _utc_now()),
        )
        ApiHandler._editor_audit_connection(connection, event, "accepted", "unchanged" if unchanged else "new_revision", profile_name=profile_name)
        return 200, response, False

    def _editor_save(self, profile_name: str) -> None:
        session = self._editor_session(require_csrf=True, profile_name=profile_name, quota="save")
        if session is None:
            return
        payload = self._editor_closed_json(EDITOR_MAX_BODY_BYTES)
        if payload is None:
            return
        invalid = self._editor_save_validate(payload)
        if invalid:
            self._send_json(*invalid)
            return
        try:
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                owner_session = connection.execute("SELECT credential_binding, expires_at, profile_name, credential_generation FROM editor_sessions WHERE session_hash = ?", (session["session_hash"],)).fetchone()
                if not self._editor_session_active(connection, owner_session) or owner_session["profile_name"] != profile_name:
                    connection.rollback()
                    self._editor_rejected_audit("session", "expired_or_unknown")
                    self._error(401, "editor_session_expired", "The editor session is no longer authorized. Authenticate again.")
                    return
                status, response, replay = self._editor_save_transaction(connection, profile_name, payload, session["session_hash"], actor="player")
                if status != 200:
                    connection.rollback()
                    self._editor_rejected_audit("save", response["error"])
                else:
                    connection.commit()
        except (sqlite3.Error, OSError):
            self._error(503, "editor_audit_unavailable", "Editor save is temporarily unavailable.")
            return
        self._send_json(status, response, headers={"Idempotent-Replay": "true"} if replay else None)

    @staticmethod
    def editor_admin_get(profile_name: str) -> dict:
        if not isinstance(profile_name, str) or profile_name not in PROFILE_CFG_FILES:
            return {"ok": False, "error": "invalid_request"}
        with _connect() as connection:
            row = connection.execute("SELECT revision, created_utc, profile_json, graphics_json, cfg_text FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 1", (profile_name,)).fetchone()
        if row is None:
            return {"ok": False, "error": "not_found"}
        profile, graphics, cfg = json.loads(row["profile_json"]), json.loads(row["graphics_json"]), row["cfg_text"]
        return {"ok": True, "data": {"profile": profile, "graphics": graphics, "cfg": cfg, "revision": row["revision"], "createdUtc": row["created_utc"], "baseDigest": ApiHandler._editor_bundle_digest(profile, graphics, cfg)}}

    @staticmethod
    def editor_admin_save(profile_name: str, payload: dict) -> dict:
        if not isinstance(profile_name, str) or profile_name not in PROFILE_CFG_FILES:
            return {"ok": False, "error": "invalid_request"}
        invalid = ApiHandler._editor_save_validate(payload)
        if invalid:
            return {"ok": False, "error": invalid[1]["error"]}
        # Exact peer UID is checked before this helper by the local socket.
        # One stable admin receipt scope; route-bound request digest prevents
        # request ID reuse elsewhere.
        receipt_scope = ApiHandler._editor_hash("private-profile-admin-v1")
        try:
            with DB_LOCK, _connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                status, response, _replay = ApiHandler._editor_save_transaction(connection, profile_name, payload, receipt_scope, actor="admin")
                if status != 200:
                    connection.rollback()
                    return {"ok": False, "error": response["error"]}
                connection.commit()
        except (sqlite3.Error, OSError):
            return {"ok": False, "error": "editor_unavailable"}
        return {"ok": True, "data": {"profileName": profile_name, "requestId": payload["requestId"], "expectedRevision": payload["expectedRevision"], "baseDigest": payload["baseDigest"], "revision": response["revision"], "savedBaseDigest": response["baseDigest"], "createdUtc": response["createdUtc"], "unchanged": response["unchanged"]}}

    @_editor_route_admission
    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]

        if parsed.path in ("/profile-reset", "/profile-reset/reset.js") and not parsed.query:
            if not self._check_editor_static_host():
                return
            filename = "editor-reset.html" if parsed.path == "/profile-reset" else "editor-reset.js"
            try:
                body = (Path(__file__).resolve().parent / "web" / filename).read_bytes()
            except OSError:
                self._error(503, "editor_unavailable", "The reset page is unavailable.")
                return
            self._send_bytes(200, body, "text/html; charset=utf-8" if filename.endswith(".html") else "text/javascript; charset=utf-8", cache_control="no-store", headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer",
            })
            return
        if parts == ["editor"]:
            if not self._check_editor_static_host():
                return
            try:
                body = (Path(__file__).resolve().parent / "web" / "editor.html").read_bytes()
            except OSError:
                self._error(503, "editor_unavailable", "The profile editor is unavailable.")
                return
            self._send_bytes(200, body, "text/html; charset=utf-8", cache_control="no-store", headers={
                "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                "Referrer-Policy": "no-referrer",
            })
            return
        if len(parts) == 2 and parts[0] == "editor" and parts[1] in {"editor.js", "editor.css"}:
            if not self._check_editor_static_host():
                return
            try:
                body = (Path(__file__).resolve().parent / "web" / parts[1]).read_bytes()
            except OSError:
                self._error(503, "editor_unavailable", "The profile editor asset is unavailable.")
                return
            self._send_bytes(200, body, "text/javascript; charset=utf-8" if parts[1].endswith("js") else "text/css; charset=utf-8", cache_control="no-store", headers={"Referrer-Policy": "no-referrer"})
            return
        # Optional local-only preview assets. Exact fixed leaf paths and
        # existing editor static Host/enable gate; no editor/API authority.
        if len(parts) == 2 and parts[0] == "editor" and parts[1] in {
            "local-cs2-previews.mjs", "browser_crosshair_preview_review.mjs",
            "browser_viewmodel_preview_review.mjs",
        }:
            if parsed.query or parsed.path != "/editor/" + parts[1]:
                self._error(404, "not_found", "Preview asset was not found.")
                return
            if not self._check_editor_static_host():
                return
            try:
                body = (Path(__file__).resolve().parent / "web" / "editor-local-previews" / parts[1]).read_bytes()
            except OSError:
                self._error(503, "editor_unavailable", "The preview tool is unavailable.")
                return
            self._send_bytes(200, body, "text/javascript; charset=utf-8", cache_control="no-store",
                             headers={"Referrer-Policy": "no-referrer"})
            return
        if parts == ["v1", "editor", "session"] and not parsed.query:
            session = self._editor_session(require_csrf=False, quota="read")
            if session is not None:
                self._send_json(200, {"authenticated": True, "profileName": session["profile_name"]}, cache_control="no-store")
            return
        if len(parts) == 4 and parts[:2] == ["v1", "editor"] and parts[2] == "profiles" and not parsed.query:
            if self._editor_session(require_csrf=False, profile_name=parts[3], quota="read") is None:
                return
            profile_name = parts[3]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            current = self._editor_current(profile_name)
            if current is not None:
                self._send_json(200, current, cache_control="no-store")
            return
        if len(parts) == 5 and parts[:2] == ["v1", "editor"] and parts[2] == "profiles" and parts[4] == "history" and not parsed.query:
            if self._editor_session(require_csrf=False, profile_name=parts[3], quota="read") is None:
                return
            profile_name = parts[3]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            with _connect() as connection:
                rows = connection.execute("SELECT revision, created_utc FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 50", (profile_name,)).fetchall()
            self._send_json(200, {"profile": profile_name, "revisions": [{"revision": row["revision"], "createdUtc": row["created_utc"]} for row in rows]}, cache_control="no-store")
            return
        if len(parts) == 6 and parts[:2] == ["v1", "editor"] and parts[2] == "profiles" and parts[4] == "history" and not parsed.query:
            if self._editor_session(require_csrf=False, profile_name=parts[3], quota="read") is None:
                return
            profile_name = parts[3]
            try:
                revision = int(parts[5])
            except ValueError:
                self._error(400, "invalid_revision", "Revision must be a positive integer.")
                return
            row = self._revision_row(profile_name, revision)
            if row is None:
                self._error(404, "revision_not_found", "Profile revision was not found.")
                return
            self._send_json(200, {"profile": json.loads(row["profile_json"]), "graphics": json.loads(row["graphics_json"]), "cfg": row["cfg_text"], "revision": row["revision"], "createdUtc": row["created_utc"]}, cache_control="no-store")
            return
        if len(parts) == 5 and parts[:2] == ["v1", "editor"] and parts[2] == "profiles" and parts[4] == "graphics-history":
            if self._editor_session(require_csrf=False, profile_name=parts[3], quota="read") is None:
                return
            profile_name = parts[3]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            query = parse_qs(parsed.query, keep_blank_values=True)
            if set(query) - {"limit"} or len(query.get("limit", ["3"])) != 1:
                self._error(400, "invalid_limit", "Unsupported history query.")
                return
            try:
                limit = int(query.get("limit", ["3"])[0])
            except ValueError:
                self._error(400, "invalid_limit", "History limit must be an integer.")
                return
            limit = max(1, min(limit, 20))
            with _connect() as connection:
                rows = connection.execute(
                    "WITH graphics_changes AS ("
                    " SELECT revision, created_utc, graphics_json, "
                    " LAG(graphics_json) OVER (PARTITION BY profile_name ORDER BY revision) AS previous_graphics "
                    " FROM profile_revisions WHERE profile_name = ?"
                    "), ranked_changes AS ("
                    " SELECT revision, created_utc, graphics_json, "
                    " ROW_NUMBER() OVER (ORDER BY revision DESC) AS history_rank "
                    " FROM graphics_changes "
                    " WHERE previous_graphics IS NULL OR graphics_json != previous_graphics"
                    ") SELECT revision, created_utc, graphics_json FROM ranked_changes "
                    "WHERE history_rank <= ? ORDER BY revision DESC",
                    (profile_name, limit + 1),
                ).fetchall()
            self._send_json(200, {"profile": profile_name, "revisions": [
                {"revision": row["revision"], "createdUtc": row["created_utc"], "graphics": json.loads(row["graphics_json"])}
                for row in rows
            ]}, cache_control="no-store")
            return

        if parsed.path == "/v1/actions/readiness/status" and not parsed.query:
            self._get_runner_readiness()
            return
        if parsed.path == "/v1/actions/readiness/recent" and not parsed.query:
            self._get_runner_recent_acknowledgment()
            return
        if parts == ["v1", "actions", "session"]:
            self._get_action_session()
            return
        if len(parts) == 3 and parts[:2] == ["v1", "actions"]:
            if not self._check_action_origin():
                return
            browser = self._action_browser_session(require_csrf=False)
            if browser is None:
                return
            session_hash, _session_row = browser
            request_id = parts[2]
            if not ACTION_ID.fullmatch(request_id):
                self._error(404, "action_not_found", "Action request was not found.")
                return
            with _connect() as connection:
                row = connection.execute(
                    "SELECT * FROM action_requests WHERE request_hash = ? AND session_hash = ?",
                    (self._action_hash(request_id), session_hash),
                ).fetchone()
            if row is None:
                self._error(404, "action_not_found", "Action request was not found.")
                return
            self._send_action_state(row, request_id)
            return

        if len(parts) == 4 and parts[:2] == ["v1", "actions"] and parts[3] == "control":
            self._get_action_control(parts[2])
            return

        if len(parts) == 2 and parts[0] == "editor-review":
            content_type = EDITOR_PREVIEW_ASSETS.get(parts[1])
            if (not _editor_preview_review_enabled() or content_type is None or parsed.query
                    or parsed.path != "/editor-review/" + parts[1]):
                self._error(404, "not_found", "Preview asset was not found.")
                return
            try:
                body = (Path(__file__).resolve().parent / "web" / "editor-review" / parts[1]).read_bytes()
            except OSError:
                self._error(503, "viewer_unavailable", "Preview asset is unavailable.")
                return
            self._send_bytes(200, body, content_type, cache_control="no-store",
                             headers={"Referrer-Policy": "no-referrer"})
            return

        if not parts:
            self._send_viewer_asset("app")
            return

        if len(parts) == 1 and parts[0] in ("app.css", "app.js", "favicon.png", "viewer", "viewer.css", "viewer.js", "status.css", "status.js"):
            self._send_viewer_asset(parts[0])
            return

        if parts in (["status"], ["stats"]):
            try:
                with _connect() as connection:
                    profile_count = connection.execute(
                        "SELECT COUNT(DISTINCT profile_name) FROM profile_revisions"
                    ).fetchone()[0]
                    latest_profile_save = connection.execute(
                        "SELECT profile_name, created_utc FROM profile_revisions "
                        "ORDER BY created_utc DESC, revision DESC LIMIT 1"
                    ).fetchone()
                    mirror = connection.execute(
                        "SELECT generation, mirrored_generation, last_success_utc "
                        "FROM github_mirror_state WHERE singleton = 1"
                    ).fetchone()
                    releases = connection.execute("SELECT version FROM releases").fetchall()
            except sqlite3.Error:
                self._error(503, "storage_unavailable", "Backend storage is unavailable.")
                return
            mirror_ready = mirror is not None and mirror["last_success_utc"] is not None
            mirror_current = mirror_ready and mirror["generation"] == mirror["mirrored_generation"]
            mirror_status = (
                "Up to date" if mirror_current else "Waiting to sync" if mirror_ready else "Not synced yet"
            )
            mirror_generation = mirror["generation"] if mirror is not None else 0
            mirrored_generation = mirror["mirrored_generation"] if mirror is not None else 0
            last_success_utc = mirror["last_success_utc"] if mirror_ready else None
            latest_release = max(
                (row["version"] for row in releases), key=_launcher_version_key, default=None
            )
            if latest_profile_save is not None:
                profile_save_utc = latest_profile_save["created_utc"]
                try:
                    profile_save_datetime = datetime.fromisoformat(profile_save_utc.replace("Z", "+00:00"))
                    profile_save_label = profile_save_datetime.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                except (AttributeError, ValueError):
                    profile_save_label = profile_save_utc
                latest_profile_save_markup = (
                    f'<time datetime="{html.escape(profile_save_utc, quote=True)}">'
                    f'{html.escape(profile_save_label)}</time>'
                )
                latest_profile_save_profile = html.escape(latest_profile_save["profile_name"])
            else:
                latest_profile_save_markup = "No profile saves yet"
                latest_profile_save_profile = ""
            revision_dir = Path(__file__).resolve().parent.name
            deployed_revision = revision_dir if re.fullmatch(r"[0-9a-f]{40}", revision_dir) else None
            if deployed_revision:
                deployment_value = (
                    f'<a href="https://github.com/fabjoncela/cafelauncher-backend/commit/{deployed_revision}">'
                    f'{deployed_revision[:12]}</a>'
                )
                deployment_label = "Deployed commit"
            else:
                deployment_value = "Unavailable in this source checkout"
                deployment_label = "Deployment revision"
            mirror_time = (
                f'<time datetime="{html.escape(last_success_utc, quote=True)}">'
                f'{html.escape(last_success_utc.removesuffix("Z"))} UTC</time> '
                f'<span class="relative-age">({html.escape(_relative_age(last_success_utc))})</span>'
                if last_success_utc else "No successful sync yet"
            )
            release_value = html.escape(latest_release) if latest_release else "No backend-hosted package published yet"
            body = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>CafeLauncher Backend Status</title><link rel="stylesheet" href="/status.css"><script src="/status.js" defer></script></head>
<body>
<header class="site-header">
  <div><p class="eyebrow">CAFE LAUNCHER · PUBLIC SERVICE</p><h1>Backend status</h1>
    <p class="subhead">Status and public data freshness for the CafeLauncher backend.</p></div>
  <span class="health-badge"><span class="status-dot"></span>Service healthy</span>
</header>
<main>
  <p class="purpose">This service supplies CafeLauncher profiles, graphics settings, CFG files, and release assets. Use the profile viewer to inspect current settings. Profile edits and release publishing require authorization and are not available on this page.</p>
  <section class="status-grid" aria-label="Backend status details">
    <article class="status-card"><p class="card-label">API</p><p class="card-value">Running</p><p class="card-detail">Service version {html.escape(APP_VERSION)}</p></article>
    <article class="status-card"><p class="card-label">Profiles</p><p class="card-value">{profile_count}</p><p class="card-detail">Profiles with saved backend data</p></article>
    <article class="status-card"><p class="card-label">GitHub data mirror</p><p class="card-value">{html.escape(mirror_status)}</p><p class="card-detail">Generation {mirror_generation} · mirrored {mirrored_generation}</p><p class="card-detail">Last successful sync: {mirror_time}</p></article>
    <article class="status-card"><p class="card-label">Latest profile save</p><p class="card-value release-value">{latest_profile_save_markup}</p><p class="card-detail">{latest_profile_save_profile or "No saved profile bundles"}</p></article>
    <article class="status-card"><p class="card-label">Backend-hosted release</p><p class="card-value release-value">{release_value}</p><p class="card-detail">The launcher currently auto-updates from Cs-script on GitHub.</p></article>
  </section>
  <section class="repository-activity" aria-labelledby="repository-activity-heading">
    <div class="repository-activity-heading">
      <div><p class="eyebrow">GITHUB · MAIN BRANCHES</p><h2 id="repository-activity-heading">Last repository pushes</h2></div>
      <span id="repository-activity-checked" class="relative-age" role="status" aria-live="polite">Checking GitHub…</span>
    </div>
    <div id="repository-activity-grid" class="status-grid" aria-live="polite">
      <article class="status-card"><p class="card-label">Cs-script</p><p class="card-value">Checking…</p><p class="card-detail">Launcher source</p></article>
      <article class="status-card"><p class="card-label">CafeLauncher Backend</p><p class="card-value">Checking…</p><p class="card-detail">Backend API</p></article>
      <article class="status-card"><p class="card-label">Backend Mirror</p><p class="card-value">Checking…</p><p class="card-detail">Public fallback snapshot</p></article>
    </div>
  </section>
  <nav class="quick-links" aria-label="Backend links">
    <a class="primary-link" href="/">CafeLauncher home</a>
    <a href="/viewer">Open profile viewer</a>
    <a href="https://github.com/fabjoncela/cafelauncher-backend#api-contract">API documentation</a>
    <a href="/v1/health">Health JSON</a>
    <a href="https://github.com/fabjoncela/cafelauncher-backend-mirror/blob/main/mirror-manifest.json">Mirror manifest</a>
    <button id="copy-diagnostics" type="button">Copy diagnostics</button>
    <span id="copy-diagnostics-status" class="copy-status" role="status" aria-live="polite"></span>
  </nav>
  <footer class="deployment-info"><span>{deployment_label}: {deployment_value}</span></footer>
</main>
</body>
</html>
""".encode("utf-8")
            self._send_bytes(
                200,
                body,
                "text/html; charset=utf-8",
                headers={
                    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
                    "Referrer-Policy": "no-referrer",
                },
            )
            return

        if parts == ["v1", "repository-status"]:
            self._send_json(200, _github_repository_status(), cache_control="no-store")
            return

        if parts == ["v1", "health"]:
            try:
                with _connect() as connection:
                    connection.execute("SELECT 1").fetchone()
            except sqlite3.Error:
                self._error(503, "storage_unavailable", "Backend storage is unavailable.")
                return
            self._send_json(200, {"status": "ok", "version": APP_VERSION}, cache_control="no-store")
            return

        if parts == ["v1", "viewer-schema"]:
            self._send_json(200, viewer_schema(), cache_control="no-cache")
            return

        if len(parts) == 4 and parts[:2] == ["v1", "profiles"] and parts[3] == "history":
            profile_name = parts[2]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            query = parse_qs(parsed.query)
            try:
                limit = int(query.get("limit", ["20"])[0])
                before_revision = int(query["beforeRevision"][0]) if "beforeRevision" in query else None
            except (ValueError, IndexError):
                self._error(400, "invalid_history_cursor", "History limit and revision cursor must be integers.")
                return
            if limit < 1 or limit > 50 or (
                before_revision is not None and not 1 <= before_revision <= (1 << 63) - 1
            ):
                self._error(400, "invalid_history_cursor", "History limit must be 1–50 and revision cursor must be positive.")
                return
            with _connect() as connection:
                if before_revision is None:
                    rows = connection.execute(
                        "SELECT revision, created_utc FROM profile_revisions "
                        "WHERE profile_name = ? ORDER BY revision DESC LIMIT ?",
                        (profile_name, limit + 1),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        "SELECT revision, created_utc FROM profile_revisions "
                        "WHERE profile_name = ? AND revision < ? ORDER BY revision DESC LIMIT ?",
                        (profile_name, before_revision, limit + 1),
                    ).fetchall()
            has_more = len(rows) > limit
            page = rows[:limit]
            self._send_json(
                200,
                {
                    "profile": profile_name,
                    "revisions": [{"revision": row["revision"], "createdUtc": row["created_utc"]} for row in page],
                    "hasMore": has_more,
                    "nextBeforeRevision": page[-1]["revision"] if has_more and page else None,
                },
                cache_control="no-cache",
            )
            return

        if len(parts) == 4 and parts[:2] == ["v1", "profiles"] and parts[3] == "bundle":
            profile_name = parts[2]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            row = self._revision_row(profile_name)
            if row is None:
                self._error(404, "not_found", "Profile has not been published.")
                return
            etag = f'"{profile_name}-{row["revision"]}"'
            headers = {"ETag": etag, "X-Profile-Revision": str(row["revision"])}
            if self.headers.get("If-None-Match") == etag:
                self._status = 304
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("X-Profile-Revision", str(row["revision"]))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                return
            self._send_json(
                200,
                {
                    "profile": json.loads(row["profile_json"]),
                    "graphics": json.loads(row["graphics_json"]),
                    "cfg": row["cfg_text"],
                    "revision": row["revision"],
                    "createdUtc": row["created_utc"],
                },
                cache_control="no-cache",
                headers=headers,
            )
            return

        if len(parts) == 5 and parts[:2] == ["v1", "profiles"] and parts[3] == "history":
            profile_name = parts[2]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            try:
                revision = int(parts[4])
            except ValueError:
                self._error(400, "invalid_revision", "Revision must be a positive integer.")
                return
            if not 1 <= revision <= (1 << 63) - 1:
                self._error(400, "invalid_revision", "Revision must be a positive integer.")
                return
            row = self._revision_row(profile_name, revision)
            if row is None:
                self._error(404, "revision_not_found", "Profile revision was not found.")
                return
            self._send_json(
                200,
                {
                    "profile": json.loads(row["profile_json"]),
                    "graphics": json.loads(row["graphics_json"]),
                    "cfg": row["cfg_text"],
                    "revision": row["revision"],
                    "createdUtc": row["created_utc"],
                },
                cache_control="no-cache",
            )
            return

        if len(parts) == 3 and parts[0:2] in (["v1", "profiles"], ["v1", "graphics"], ["v1", "cfg"]):
            resource_name = parts[2]
            if parts[1] == "cfg":
                profile_name = next((name for name, filename in PROFILE_CFG_FILES.items() if filename == resource_name), None)
                if profile_name is None:
                    self._error(400, "invalid_cfg_name", "CFG filename is invalid.")
                    return
            else:
                profile_name = resource_name
                if not PROFILE_NAME.fullmatch(profile_name):
                    self._error(400, "invalid_profile_name", "Profile name is invalid.")
                    return
            row = self._revision_row(profile_name)
            if row is None:
                self._error(404, "not_found", "Profile has not been published.")
                return
            if parts[1] == "profiles":
                self._send_revision_value(row, "profile_json", "application/json; charset=utf-8")
            elif parts[1] == "graphics":
                self._send_revision_value(row, "graphics_json", "application/json; charset=utf-8")
            else:
                self._send_revision_value(row, "cfg_text", "text/plain; charset=utf-8")
            return

        if len(parts) == 4 and parts[:2] == ["v1", "graphics"] and parts[3] == "history":
            profile_name = parts[2]
            if not PROFILE_NAME.fullmatch(profile_name):
                self._error(400, "invalid_profile_name", "Profile name is invalid.")
                return
            query = parse_qs(parsed.query)
            try:
                # The limit means older versions, like the launcher UI. Include
                # the current graphics snapshot so an adapter can skip it.
                limit = int(query.get("limit", ["3"])[0])
            except ValueError:
                self._error(400, "invalid_limit", "History limit must be an integer.")
                return
            limit = max(1, min(limit, 20))
            with _connect() as connection:
                rows = connection.execute(
                    "WITH graphics_changes AS ("
                    " SELECT revision, created_utc, graphics_json, "
                    " LAG(graphics_json) OVER (PARTITION BY profile_name ORDER BY revision) AS previous_graphics "
                    " FROM profile_revisions WHERE profile_name = ?"
                    "), ranked_changes AS ("
                    " SELECT revision, created_utc, graphics_json, "
                    " ROW_NUMBER() OVER (ORDER BY revision DESC) AS history_rank "
                    " FROM graphics_changes "
                    " WHERE previous_graphics IS NULL OR graphics_json != previous_graphics"
                    ") SELECT revision, created_utc, graphics_json FROM ranked_changes "
                    "WHERE history_rank <= ? ORDER BY revision DESC",
                    (profile_name, limit + 1),
                ).fetchall()
            self._send_json(
                200,
                {
                    "profile": profile_name,
                    "revisions": [
                        {
                            "revision": row["revision"],
                            "createdUtc": row["created_utc"],
                            "graphics": json.loads(row["graphics_json"]),
                        }
                        for row in rows
                    ],
                },
                cache_control="no-cache",
            )
            return

        if len(parts) == 4 and parts[:2] == ["v1", "releases"] and parts[3] == "manifest":
            version = parts[2]
            if not _is_launcher_release_version(version):
                self._error(400, "invalid_release_version", "Release version is invalid.")
                return
            with _connect() as connection:
                row = connection.execute(
                    "SELECT manifest_json FROM releases WHERE version = ?", (version,)
                ).fetchone()
            if row is None:
                self._error(404, "release_not_found", "Release was not found.")
                return
            self._send_bytes(
                200,
                row["manifest_json"].encode("utf-8"),
                "application/json; charset=utf-8",
                cache_control="no-cache",
            )
            return

        if parts == ["v1", "releases", "latest"]:
            with _connect() as connection:
                rows = connection.execute("SELECT version, manifest_json FROM releases").fetchall()
            if not rows:
                self._error(404, "no_release", "No launcher release has been published.")
            else:
                row = max(rows, key=lambda item: _launcher_version_key(item["version"]))
                self._send_bytes(200, row["manifest_json"].encode("utf-8"), "application/json; charset=utf-8", cache_control="no-cache")
            return

        if len(parts) == 4 and parts[:2] == ["v1", "tools"] and parts[3] == "latest":
            tool_name = parts[2]
            if tool_name != "logihub":
                self._error(404, "tool_not_found", "Tool was not found.")
                return
            with _connect() as connection:
                row = connection.execute(
                    "SELECT * FROM tool_assets WHERE tool_name = ? ORDER BY published_utc DESC, rowid DESC LIMIT 1",
                    (tool_name,),
                ).fetchone()
            if row is None:
                self._error(404, "tool_not_published", "No version of this tool has been published.")
                return
            self._send_json(
                200,
                {
                    "tool": tool_name,
                    "version": row["version"],
                    "publishedUtc": row["published_utc"],
                    "asset": {
                        "url": f"/v1/tools/{tool_name}/{row['version']}",
                        "size": row["size"],
                        "sha256": row["sha256"],
                    },
                },
                cache_control="no-cache",
            )
            return

        if len(parts) == 4 and parts[:2] == ["v1", "tools"]:
            tool_name, version = parts[2], parts[3]
            if tool_name != "logihub" or not TOOL_VERSION.fullmatch(version):
                self._error(404, "tool_not_found", "Tool version was not found.")
                return
            with _connect() as connection:
                row = connection.execute(
                    "SELECT sha256, size FROM tool_assets WHERE tool_name = ? AND version = ?",
                    (tool_name, version),
                ).fetchone()
            if row is None:
                self._error(404, "tool_not_found", "Tool version was not found.")
                return
            path = _data_dir() / "tools" / tool_name / version / "asset.bin"
            try:
                body = path.read_bytes()
            except OSError:
                self._error(503, "tool_asset_unavailable", "Tool asset is unavailable.")
                return
            if len(body) != row["size"] or hashlib.sha256(body).hexdigest() != row["sha256"]:
                self._error(503, "tool_asset_integrity", "Tool asset failed its stored size/hash check.")
                return
            self._send_bytes(200, body, "application/octet-stream", cache_control="public, max-age=31536000, immutable")
            return

        if len(parts) == 4 and parts[:2] == ["v1", "releases"] and parts[3] in ("launcher", "graphics-module"):
            version, kind = parts[2], parts[3]
            if not _is_launcher_release_version(version):
                self._error(400, "invalid_release_version", "Release version is invalid.")
                return
            with _connect() as connection:
                row = connection.execute(
                    "SELECT launcher_sha256, launcher_size, module_sha256, module_size "
                    "FROM releases WHERE version = ?",
                    (version,),
                ).fetchone()
            if row is None:
                self._error(404, "release_not_found", "Release was not found.")
                return
            path = _data_dir() / "releases" / version / ("launcher.bin" if kind == "launcher" else "graphics-module.ps1")
            try:
                body = path.read_bytes()
            except OSError:
                self._error(503, "release_asset_unavailable", "Release asset is unavailable.")
                return
            expected_sha256 = row["launcher_sha256"] if kind == "launcher" else row["module_sha256"]
            expected_size = row["launcher_size"] if kind == "launcher" else row["module_size"]
            if len(body) != expected_size or hashlib.sha256(body).hexdigest() != expected_sha256:
                self._error(503, "release_asset_integrity", "Release asset failed its stored size/hash check.")
                return
            content_type = "application/octet-stream" if kind == "launcher" else "text/plain; charset=utf-8"
            self._send_bytes(200, body, content_type, cache_control="public, max-age=31536000, immutable")
            return

        self._error(404, "not_found", "Endpoint was not found.")

    @_editor_route_admission
    def do_POST(self) -> None:
        parsed = urlsplit(self.path)
        parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
        if parts == ["v1", "editor", "session"] and not parsed.query:
            self._editor_authenticate()
            return
        if parts == ["v1", "editor", "logout"] and not parsed.query:
            self._editor_logout()
            return
        if parts == ["v1", "editor", "reset"] and not parsed.query:
            self._editor_reset()
            return
        if parsed.path == "/v1/error-reports" and not parsed.query:
            self._post_error_report()
            return
        if parsed.path == "/v1/actions/readiness/challenge" and not parsed.query:
            self._create_runner_readiness()
            return
        if parsed.path == "/v1/actions/readiness/challenge/explicit" and not parsed.query:
            self._create_runner_readiness("explicit")
            return
        if parsed.path == "/v1/actions/readiness/ack" and not parsed.query:
            self._ack_runner_readiness()
            return
        if parts == ["v1", "actions"]:
            self._create_action_request()
            return
        if len(parts) == 4 and parts[:2] == ["v1", "actions"] and parts[3] == "claim":
            self._claim_action_request(parts[2])
            return
        if len(parts) == 4 and parts[:2] == ["v1", "actions"] and parts[3] == "cancel":
            self._cancel_action_request(parts[2])
            return
        if len(parts) == 4 and parts[:2] == ["v1", "actions"] and parts[3] == "events":
            self._post_action_event(parts[2])
            return
        self._error(404, "not_found", "Endpoint was not found.")

    def _post_error_report(self) -> None:
        if not self._check_action_origin():
            return
        if not error_reports.configured(self._action_origin()):
            self._error(503, "error_report_unconfigured", "Error reporting is not available on this dashboard.")
            return
        payload = self._action_json_body(error_reports.MAX_REQUEST_BYTES)
        if payload is None:
            return
        try:
            report = error_reports.validate(payload)
        except ValueError:
            self._error(400, "invalid_error_report", "The report contains unsupported diagnostic fields.")
            return
        status, message = error_reports.relay.submit(report)
        outcome = {"message": message}
        if status == 200:
            outcome["reportId"] = report["reportId"]
        self._send_json(status, outcome, cache_control="no-store",
                        headers={"Retry-After": ("86400" if "daily" in message else "60")} if status == 429 else None)

    @_editor_route_admission
    def do_PUT(self) -> None:
        parsed = urlsplit(self.path)
        parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]

        if len(parts) == 5 and parts[:2] == ["v1", "editor"] and parts[2] == "profiles" and parts[4] == "save" and not parsed.query:
            self._editor_save(parts[3])
            return

        if len(parts) == 4 and parts[:2] == ["v1", "profiles"] and parts[3] == "sync":
            self._put_profile_sync(parts[2])
            return

        if len(parts) == 5 and parts[:3] == ["v1", "admin", "releases"] and parts[4] in ("launcher", "graphics-module"):
            self._put_release_asset(parts[3], parts[4])
            return

        if len(parts) == 5 and parts[:3] == ["v1", "admin", "releases"] and parts[4] == "manifest":
            self._put_release_manifest(parts[3])
            return

        if len(parts) == 5 and parts[:3] == ["v1", "admin", "tools"]:
            self._put_tool_asset(parts[3], parts[4])
            return

        self._error(404, "not_found", "Endpoint was not found.")

    def _put_profile_sync(self, profile_name: str) -> None:
        if not PROFILE_NAME.fullmatch(profile_name):
            self._error(400, "invalid_profile_name", "Profile name is invalid.")
            return
        if not self._authorized("CAFELAUNCHER_SYNC_TOKEN"):
            return
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._error(415, "unsupported_media_type", "Sync requests must use application/json.")
            return
        payload = self._json_body(MAX_SYNC_BYTES)
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._error(400, "invalid_sync", "Sync body must be a JSON object.")
            return
        unknown = set(payload) - {"expectedRevision", "profile", "graphics", "cfg"}
        if unknown:
            self._error(400, "invalid_sync", "Sync body contains unsupported fields.")
            return
        profile = payload.get("profile")
        graphics = payload.get("graphics")
        cfg = payload.get("cfg")
        expected_revision = payload.get("expectedRevision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            self._error(400, "invalid_revision", "expectedRevision must be a non-negative integer.")
            return
        if not isinstance(profile, dict) or not isinstance(graphics, dict):
            self._error(400, "invalid_sync", "profile and graphics must be JSON objects.")
            return
        try:
            profile = normalize_profile(profile_name, profile)
        except ValueError as error:
            self._error(422, "invalid_profile", str(error))
            return
        try:
            graphics = normalize_graphics(profile_name, graphics, profile)
        except ValueError as error:
            self._error(422, "invalid_graphics", str(error))
            return
        try:
            cfg = validate_cfg(cfg, max_bytes=MAX_CFG_BYTES)
        except ValueError as error:
            self._error(422, "invalid_cfg", str(error))
            return

        try:
            profile_json = _json_bytes(profile).decode("utf-8")
            graphics_json = _json_bytes(graphics).decode("utf-8")
        except ValueError as error:
            self._error(422, "invalid_sync", str(error))
            return
        created_utc = _utc_now()
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_row = connection.execute(
                "SELECT revision, created_utc, profile_json, graphics_json, cfg_text "
                "FROM profile_revisions WHERE profile_name = ? ORDER BY revision DESC LIMIT 1",
                (profile_name,),
            ).fetchone()
            current = current_row["revision"] if current_row is not None else 0
            if current != expected_revision:
                connection.rollback()
                self._send_json(
                    409,
                    {"error": "revision_conflict", "message": "Profile changed since this client read it.", "currentRevision": current},
                )
                return
            unchanged = bool(
                current_row is not None
                and current_row["profile_json"] == profile_json
                and current_row["graphics_json"] == graphics_json
                and current_row["cfg_text"] == cfg
            )
            if unchanged:
                new_revision = current
                created_utc = current_row["created_utc"]
            else:
                new_revision = current + 1
                connection.execute(
                    "INSERT INTO profile_revisions "
                    "(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (profile_name, new_revision, created_utc, profile_json, graphics_json, cfg),
                )
                _mark_github_mirror_dirty(connection)
            connection.commit()

        response = {
            "profile": profile_name,
            "revision": new_revision,
            "createdUtc": created_utc,
            "unchanged": unchanged,
            "hashes": {
                "profile": hashlib.sha256(profile_json.encode("utf-8")).hexdigest(),
                "graphics": hashlib.sha256(graphics_json.encode("utf-8")).hexdigest(),
                "cfg": hashlib.sha256(cfg.encode("utf-8")).hexdigest(),
            },
        }
        self._send_json(200, response, headers={"ETag": f'"{profile_name}-{new_revision}"'})

    def _put_release_asset(self, version: str, kind: str) -> None:
        if not _is_launcher_release_version(version):
            self._error(400, "invalid_release_version", "Release version is invalid.")
            return
        if not self._authorized("CAFELAUNCHER_PUBLISH_TOKEN"):
            return
        with _connect() as connection:
            published = connection.execute("SELECT 1 FROM releases WHERE version = ?", (version,)).fetchone()
        if published is not None:
            self._error(409, "release_immutable", "Published releases cannot be modified.")
            return
        max_size = MAX_LAUNCHER_BYTES if kind == "launcher" else MAX_MODULE_BYTES
        body = self._body(max_size)
        if body is None:
            return
        if not body:
            self._error(400, "empty_asset", "Release asset cannot be empty.")
            return
        if kind == "launcher" and len(body) < MIN_LAUNCHER_BYTES:
            self._error(422, "launcher_asset_too_small", "Launcher asset must be at least 10,000 bytes.")
            return
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            published = connection.execute("SELECT 1 FROM releases WHERE version = ?", (version,)).fetchone()
            if published is not None:
                connection.rollback()
                self._error(409, "release_immutable", "Published releases cannot be modified.")
                return
            release_dir = _data_dir() / "releases" / version
            release_dir.mkdir(parents=True, exist_ok=True)
            filename = "launcher.bin" if kind == "launcher" else "graphics-module.ps1"
            target = release_dir / filename
            if target.exists():
                try:
                    existing_body = target.read_bytes()
                except OSError:
                    connection.rollback()
                    self._error(503, "release_asset_unavailable", "Previously staged release asset is unavailable.")
                    return
                if existing_body != body:
                    connection.rollback()
                    self._error(409, "release_asset_conflict", "A different asset is already staged for this release version.")
                    return
                connection.commit()
                self._send_json(
                    201,
                    {"version": version, "asset": kind, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()},
                )
                return
            temporary_name = None
            try:
                with tempfile.NamedTemporaryFile(dir=release_dir, prefix=".upload-", delete=False) as temporary:
                    temporary.write(body)
                    temporary_name = temporary.name
                os.replace(temporary_name, target)
            finally:
                if temporary_name and os.path.exists(temporary_name):
                    os.unlink(temporary_name)
            connection.commit()
        self._send_json(
            201,
            {"version": version, "asset": kind, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()},
        )

    def _put_release_manifest(self, version: str) -> None:
        if not _is_launcher_release_version(version):
            self._error(400, "invalid_release_version", "Release version is invalid.")
            return
        if not self._authorized("CAFELAUNCHER_PUBLISH_TOKEN"):
            return
        payload = self._json_body(64 * 1024)
        if payload is None:
            return
        if not isinstance(payload, dict):
            self._error(400, "invalid_manifest", "Manifest body must be a JSON object.")
            return
        notes = payload.get("releaseNotes", "")
        if not isinstance(notes, str) or len(notes) > 4000:
            self._error(422, "invalid_release_notes", "releaseNotes must be text no longer than 4000 characters.")
            return

        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM releases WHERE version = ?", (version,)).fetchone() is not None:
                connection.rollback()
                self._error(409, "release_immutable", "That release version has already been published.")
                return
            release_dir = _data_dir() / "releases" / version
            launcher_path = release_dir / "launcher.bin"
            module_path = release_dir / "graphics-module.ps1"
            try:
                launcher = launcher_path.read_bytes()
                module = module_path.read_bytes()
                launcher_size = len(launcher)
                module_size = len(module)
                if not (MIN_LAUNCHER_BYTES <= launcher_size <= MAX_LAUNCHER_BYTES and 0 < module_size <= MAX_MODULE_BYTES):
                    raise OSError("asset size is invalid")
                launcher_hash = hashlib.sha256(launcher).hexdigest()
                module_hash = hashlib.sha256(module).hexdigest()
            except OSError:
                connection.rollback()
                self._error(409, "assets_missing", "Upload both release assets before publishing the manifest.")
                return

            published_utc = _utc_now()
            manifest = {
                "version": version,
                "publishedUtc": published_utc,
                "releaseNotes": notes,
                "artifacts": {
                    "launcher": {
                        "url": f"/v1/releases/{version}/launcher",
                        "size": launcher_size,
                        "sha256": launcher_hash,
                    },
                    "graphicsModule": {
                        "url": f"/v1/releases/{version}/graphics-module",
                        "size": module_size,
                        "sha256": module_hash,
                    },
                },
            }
            try:
                manifest_json = _json_bytes(manifest).decode("utf-8")
            except ValueError as error:
                connection.rollback()
                self._error(422, "invalid_release_notes", str(error))
                return
            connection.execute(
                "INSERT INTO releases "
                "(version, published_utc, manifest_json, launcher_sha256, launcher_size, module_sha256, module_size) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (version, published_utc, manifest_json, launcher_hash, launcher_size, module_hash, module_size),
            )
            _mark_github_mirror_dirty(connection)
            connection.commit()
        self._send_json(201, manifest, cache_control="no-cache")

    def _put_tool_asset(self, tool_name: str, version: str) -> None:
        if tool_name != "logihub":
            self._error(404, "tool_not_found", "Tool was not found.")
            return
        if not TOOL_VERSION.fullmatch(version):
            self._error(400, "invalid_release_version", "Tool version is invalid.")
            return
        if not self._authorized("CAFELAUNCHER_PUBLISH_TOKEN"):
            return
        body = self._body(MAX_TOOL_BYTES)
        if body is None:
            return
        if not body:
            self._error(400, "empty_asset", "Tool asset cannot be empty.")
            return

        published_utc = _utc_now()
        digest = hashlib.sha256(body).hexdigest()
        with DB_LOCK, _connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM tool_assets WHERE tool_name = ? AND version = ?",
                (tool_name, version),
            ).fetchone()
            if exists is not None:
                connection.rollback()
                self._error(409, "tool_version_immutable", "Published tool versions cannot be modified.")
                return
            tool_dir = _data_dir() / "tools" / tool_name / version
            tool_dir.mkdir(parents=True, exist_ok=True)
            target = tool_dir / "asset.bin"
            temporary_name = None
            try:
                with tempfile.NamedTemporaryFile(dir=tool_dir, prefix=".upload-", delete=False) as temporary:
                    temporary.write(body)
                    temporary_name = temporary.name
                os.replace(temporary_name, target)
            finally:
                if temporary_name and os.path.exists(temporary_name):
                    os.unlink(temporary_name)
            connection.execute(
                "INSERT INTO tool_assets (tool_name, version, published_utc, sha256, size) VALUES (?, ?, ?, ?, ?)",
                (tool_name, version, published_utc, digest, len(body)),
            )
            _mark_github_mirror_dirty(connection)
            connection.commit()

        self._send_json(
            201,
            {"tool": tool_name, "version": version, "publishedUtc": published_utc, "size": len(body), "sha256": digest},
        )



def reject_json_constant(_value: str):
    raise ValueError("non-finite JSON constant")


class ProfileAdminSocket:
    """Explicitly configured Linux-only finite private-admin IPC, not HTTP."""
    MAX_MESSAGE = EDITOR_MAX_BODY_BYTES + 1

    def __init__(self, path: Path, admin_uid: int, group_gid: int):
        if not hasattr(socket, "SO_PEERCRED") or not hasattr(os, "geteuid") or os.geteuid() == 0:
            raise OSError("Nonroot Linux profile admin peer authority required")
        if type(admin_uid) is not int or admin_uid <= 0 or admin_uid == os.geteuid() or type(group_gid) is not int or group_gid <= 0:
            raise ValueError("Exact separate admin UID and group required")
        if not path.is_absolute() or path.parent.resolve() != path.parent:
            raise OSError("Private admin socket directory must be absolute and not symlinked")
        directory = path.parent.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid not in (0, os.geteuid())
                or directory.st_gid != group_gid or directory.st_mode & 0o027):
            raise OSError("Private admin socket directory ownership or ACL invalid")
        if path.exists() or path.is_symlink():
            raise OSError("Private admin socket already exists")
        self.path, self.admin_uid, self.group_gid = path, admin_uid, group_gid
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.stopped = threading.Event()
        self.identity = None
        try:
            self.listener.bind(str(path))
            created = path.lstat()
            self.identity = (created.st_dev, created.st_ino)
            os.chown(path, -1, group_gid)
            os.chmod(path, 0o660)
            actual = path.lstat()
            if (not stat.S_ISSOCK(actual.st_mode) or actual.st_uid != os.geteuid()
                    or actual.st_gid != group_gid or actual.st_mode & 0o777 != 0o660
                    or (actual.st_dev, actual.st_ino) != self.identity):
                raise OSError("Private admin socket ACL invalid")
            self.listener.listen(4)
            self.listener.settimeout(1)
        except BaseException:
            self.close()
            raise

    @staticmethod
    def dispatch(request: object) -> dict:
        result = ProfileAdminSocket._dispatch_checked(request)
        if result.get("ok") is False:
            # Translate internal fixed codes to the exact private client's
            # closed wire taxonomy, never forward error messages/raw inputs.
            accepted = {"revision_conflict", "invalid_profile", "invalid_graphics", "invalid_cfg", "invalid_request", "already_used", "not_found", "rate_limited", "unavailable", "conflict"}
            mapping = {"request_reuse": "already_used", "request_reuse_conflict": "already_used", "invalid_editor_save": "invalid_request", "invalid_request_id": "invalid_request", "invalid_revision": "invalid_request", "invalid_base_digest": "invalid_request", "revision_exhausted": "conflict", "credential_unavailable": "unavailable", "editor_unavailable": "unavailable"}
            code = mapping.get(result["error"], result["error"])
            return {"ok": False, "error": code if code in accepted else "unavailable"}
        return result

    @staticmethod
    def _dispatch_checked(request: object) -> dict:
        if not isinstance(request, dict) or not isinstance(request.get("op"), str):
            return {"ok": False, "error": "invalid_request"}
        op = request["op"]
        if op == "list" and set(request) == {"op"}:
            return ApiHandler.editor_admin_list()
        profile = request.get("profileName")
        if not isinstance(profile, str) or profile not in PROFILE_CFG_FILES:
            return {"ok": False, "error": "invalid_request"}
        if op == "get" and set(request) == {"op", "profileName"}:
            return ApiHandler.editor_admin_get(profile)
        if op == "save" and set(request) == {"op", "profileName", "requestId", "expectedRevision", "baseDigest", "profile", "graphics", "cfg"}:
            return ApiHandler.editor_admin_save(profile, {name: value for name, value in request.items() if name not in ("op", "profileName")})
        if op in ("issue-reset", "cancel-reset") and set(request) == {"op", "profileName", "requestId"}:
            return ApiHandler.editor_admin_reset(op, profile, request["requestId"])
        return {"ok": False, "error": "invalid_request"}

    def _handle(self, connection: socket.socket) -> None:
        connection.settimeout(3)
        try:
            peer_pid, peer_uid, _peer_gid = struct.unpack("3i", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
            # Group ACL controls who can reach the socket; exact kernel peer
            # UID, not caller-submitted identity or arbitrary group, authorizes.
            if peer_pid <= 0 or peer_uid != self.admin_uid:
                return
            data = bytearray()
            deadline = time.monotonic() + 3
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                connection.settimeout(remaining)
                chunk = connection.recv(min(65536, self.MAX_MESSAGE + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > self.MAX_MESSAGE:
                    return
            if not data.endswith(b"\n") or data.count(b"\n") != 1:
                return
            def unique(pairs):
                values = {}
                for k, v in pairs:
                    if k in values:
                        raise ValueError("duplicate field")
                    values[k] = v
                return values
            request = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_json_constant)
            # No logging of request, response, grant, identity or payload.
            response = self.dispatch(request)
            encoded = _json_bytes(response) + b"\n"
            if len(encoded) > self.MAX_MESSAGE:
                encoded = b'{"ok":false,"error":"unavailable"}\n'
            connection.sendall(encoded)
        except (OSError, ValueError, TypeError, RecursionError, sqlite3.Error):
            # Generic fixed refusal where a response can still be written.
            try:
                connection.sendall(b'{"ok":false,"error":"invalid_request"}\n')
            except OSError:
                pass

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
                if stat.S_ISSOCK(current.st_mode) and (current.st_dev, current.st_ino) == self.identity and current.st_uid == os.geteuid():
                    self.path.unlink()
            except OSError:
                pass


def main() -> None:
    _initialize()
    host = os.environ.get("CAFELAUNCHER_BIND", "127.0.0.1")
    if host.lower() != "localhost":
        try:
            bind_address = ipaddress.ip_address(host)
            if bind_address.version != 4 or not bind_address.is_loopback:
                raise SystemExit("CAFELAUNCHER_BIND must be an IPv4 loopback address; expose it through Funnel or another HTTPS proxy.")
        except ValueError as error:
            raise SystemExit("CAFELAUNCHER_BIND must be localhost or an IPv4 loopback address.") from error
    sync_token = os.environ.get("CAFELAUNCHER_SYNC_TOKEN", "")
    publish_token = os.environ.get("CAFELAUNCHER_PUBLISH_TOKEN", "")
    if len(sync_token) < 32 or len(publish_token) < 32:
        raise SystemExit("Configure separate CAFELAUNCHER_SYNC_TOKEN and CAFELAUNCHER_PUBLISH_TOKEN values, each at least 32 characters.")
    if hmac.compare_digest(sync_token, publish_token):
        raise SystemExit("CAFELAUNCHER_SYNC_TOKEN and CAFELAUNCHER_PUBLISH_TOKEN must be different.")
    try:
        port = int(os.environ.get("CAFELAUNCHER_PORT", "8090"))
    except ValueError as error:
        raise SystemExit("CAFELAUNCHER_PORT must be an integer.") from error
    if not 1 <= port <= 65535:
        raise SystemExit("CAFELAUNCHER_PORT must be between 1 and 65535.")
    terminate = False
    def request_termination(_signum, _frame):
        # The signal callback only records intent. In particular, do not
        # interrupt bind/lstat/ACL admission between creating the node and
        # recording its exact owned inode, or run shutdown() in this thread.
        nonlocal terminate
        terminate = True

    previous_sigterm = signal.signal(signal.SIGTERM, request_termination)
    httpd = None
    admin_socket = None
    admin_thread = None
    mirror_health_socket = None
    mirror_health_thread = None
    try:
        httpd = BoundedHTTPServer((host, port), ApiHandler)
        httpd.termination_requested = lambda: terminate
        print(f"CafeLauncher Backend {APP_VERSION} listening on http://{host}:{port}")
        print(f"SQLite data: {_db_path()}")
        if not terminate and os.environ.get("CAFELAUNCHER_EDITOR_ENABLED") == "1" and os.environ.get("CAFELAUNCHER_EDITOR_AUTH_MODE") == "profile-password-v1":
            try:
                if os.environ.get("CAFELAUNCHER_EDITOR_ADMIN_ENABLED") != "1":
                    raise ValueError("Private admin bridge not enabled")
                admin_socket = ProfileAdminSocket(PROFILE_ADMIN_SOCKET_PATH,
                                                  int(os.environ["CAFELAUNCHER_EDITOR_ADMIN_UID"]),
                                                  int(os.environ["CAFELAUNCHER_EDITOR_ADMIN_GID"]))
                admin_thread = threading.Thread(target=admin_socket.serve, daemon=True)
                admin_thread.start()
            except (OSError, ValueError, KeyError):
                # Keep the working backend/Runner available; fail the new editor
                # closed for this process rather than exposing it without admin.
                os.environ["CAFELAUNCHER_EDITOR_ENABLED"] = "0"
                print("Profile editor disabled: verified private admin socket unavailable.")
        if not terminate and os.environ.get("CAFELAUNCHER_MIRROR_HEALTH_RPC_ENABLED") == "1":
            try:
                from backend_health_alerts import MirrorHealthSocket, MIRROR_RPC_PATH
                mirror_health_socket = MirrorHealthSocket(MIRROR_RPC_PATH, _db_path())
                mirror_health_thread = threading.Thread(target=mirror_health_socket.serve, daemon=True)
                mirror_health_thread.start()
            except Exception:
                # Optional monitoring must never deny ordinary API availability.
                if mirror_health_socket is not None:
                    mirror_health_socket.close()
                print("Optional mirror health IPC unavailable.")
        if not terminate:
            httpd.serve_forever()
    except (KeyboardInterrupt, BackendGracefulStop):
        print("Stopping CafeLauncher Backend.")
    finally:
        try:
            if httpd is not None:
                httpd.server_close()
        finally:
            try:
                if admin_socket is not None:
                    admin_socket.close()
                if admin_thread is not None and admin_thread.ident is not None:
                    admin_thread.join(timeout=4)
            finally:
                try:
                    if mirror_health_socket is not None:
                        mirror_health_socket.close()
                    if mirror_health_thread is not None and mirror_health_thread.ident is not None:
                        mirror_health_thread.join(timeout=4)
                finally:
                    signal.signal(signal.SIGTERM, previous_sigterm)


if __name__ == "__main__":
    main()
