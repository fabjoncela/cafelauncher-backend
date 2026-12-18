"""Fixed-schema, opt-in Sentry relay for the public Cafe dashboard.

The browser sees and approves the report before submission. There are no SDKs,
attachments, user identifiers, free-form fields, or forwarded request headers.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone

MAX_REQUEST_BYTES = 1024
# Bare DSN is public and send-only (same project as cafe.bat). Deployment must
# opt in explicitly with this exact DSN; no operator-supplied destinations.
CAFE_DSN = "https://0d97a16d9ecacc4ebced5dddd7b4aff1@o4512273562402816.ingest.de.sentry.io/4512273566007376"
_ENDPOINT = "https://o4512273562402816.ingest.de.sentry.io/api/4512273566007376/envelope/"
_SENTRY_KEY = "0d97a16d9ecacc4ebced5dddd7b4aff1"
_EVENT_ID = re.compile(r"[a-f0-9]{32}\Z")
_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}\Z")
ACTIONS = frozenset({"none", "detect-pc", "play-exec", "apply-profile", "apply-graphics", "do-all", "logfc", "rdyrepeek"})
_STEPS = {
    "Dashboard": frozenset({"dashboard", "load-profiles", "request-approval", "queue-action", "read-result", "cancel-action"}),
    "Web Runner": frozenset({"action", "steam-discovery", "cs2-discovery", "apply-profile", "apply-graphics", "play-exec",
                             "do-all", "logfc", "rdyrepeek", "pc-detection", "prepare-launcher", "powershell-host",
                             "validate-local-result", "publish-result", "runner-update"}),
}
_RESULTS = frozenset({"unavailable", "failed", "partial", "expired", "interrupted", "unknown-outcome", "update-required"})


_PUBLIC_REPORTING_ORIGIN = "https://fabjon-hp.tail681ec9.ts.net:10000"


def configured(origin: str | None = None) -> bool:
    override = os.environ.get("CAFELAUNCHER_ERROR_REPORT_DSN")
    if override is not None:
        # An explicit disable or unknown value always fails closed.
        return override == CAFE_DSN
    # Only the reviewed production dashboard is enabled automatically.
    # The caller obtains this value from server configuration, not the client.
    return origin == _PUBLIC_REPORTING_ORIGIN


def validate(payload: object) -> dict:
    if not isinstance(payload, dict) or set(payload) != {
        "reportId", "component", "version", "action", "step", "result", "elapsedMs",
    }:
        raise ValueError("Unsupported report fields.")
    report_id, component, version, action, step, result, elapsed = (
        payload[key] for key in ("reportId", "component", "version", "action", "step", "result", "elapsedMs")
    )
    if (not all(isinstance(field, str) for field in (report_id, component, version, action, step, result))
            or not _EVENT_ID.fullmatch(report_id) or report_id == "0" * 32 or component not in _STEPS
            or not _VERSION.fullmatch(version) or action not in ACTIONS or step not in _STEPS[component]
            or result not in _RESULTS
            or (elapsed is not None and (type(elapsed) is not int or not 0 <= elapsed <= 900_000))):
        raise ValueError("Unsupported report values.")
    return dict(payload)


def build_envelope(payload: dict, *, labeled_test: bool = False) -> bytes:
    # Rebuild the approved envelope from the strict schema, never merge event data.
    report = validate(payload)
    identifier = report.pop("reportId")
    sent_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    event = {
        "event_id": identifier, "timestamp": sent_at, "platform": "other", "level": "error",
        "logger": "CafeLauncher", "message": f"Cafe {report['component']} user error report",
        "release": report["version"], "environment": "production",
        "tags": {"component": report["component"], "action": report["action"], "step": report["step"], "result": report["result"]},
        "extra": {"elapsed_ms": report["elapsedMs"]},
        "fingerprint": ["cafe-user-error-report", identifier],
    }

    # Explicitly called only from a test fixture, never from the public endpoint.
    if labeled_test:
        event["message"] = "[TEST] " + event["message"]
        event["environment"] = "test"

    def packed(value):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii")

    body = packed(event)
    return b"\n".join((packed({"event_id": identifier, "sent_at": sent_at}),
                       packed({"type": "event", "length": len(body), "content_type": "application/json"}),
                       body, b""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post_sentry(envelope: bytes) -> None:
    request = urllib.request.Request(
        _ENDPOINT, data=envelope, method="POST",
        headers={"Content-Type": "application/x-sentry-envelope", "User-Agent": "Cafe-Error-Report",
                 "X-Sentry-Auth": f"Sentry sentry_version=7, sentry_client=cafelauncher/1.0, sentry_key={_SENTRY_KEY}"},
    )
    # Neither browser data nor ambient proxy configuration is used for this request.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=5) as response:
        if not 200 <= response.status < 300:
            raise OSError("Sentry did not accept the report.")


class ReportRelay:
    def __init__(self, post=_post_sentry, clock=time.monotonic):
        self.post = post
        self.clock = clock
        self.lock = threading.Lock()
        self.attempts = deque()
        self.reports = {}
        self.in_flight = 0

    def submit(self, payload: dict) -> tuple[int, str]:
        envelope = build_envelope(payload)
        identifier = payload["reportId"]
        with self.lock:
            now = self.clock()
            while self.attempts and now - self.attempts[0] >= 86400:
                self.attempts.popleft()
            self.reports = {key: record for key, record in self.reports.items()
                            if record[2] == 202 or now - record[0] < 600}
            existing = self.reports.get(identifier)
            if existing:
                if existing[1] != payload:
                    return 409, "Report ID was already used for a different report."
                return self._outcome(existing[2])
            # Public site, no new account requirement: cap outbound time and volume
            # regardless of source IP or caller-provided identifiers.
            if len(self.attempts) >= 24:
                return 429, "The dashboard reached its daily report limit. Try again later."
            if self.in_flight >= 2 or sum(now - attempt < 60 for attempt in self.attempts) >= 4:
                return 429, "Error reporting is busy. Wait a minute and try again."
            self.attempts.append(now)
            self.reports[identifier] = (now, dict(payload), 202)
            self.in_flight += 1
        status = 502
        try:
            self.post(envelope)
            status = 200
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            with self.lock:
                self.in_flight -= 1
                self.reports[identifier] = (now, dict(payload), status)
        return self._outcome(status)

    @staticmethod
    def _outcome(status: int) -> tuple[int, str]:
        if status == 200:
            return 200, "Sentry accepted the report."
        if status == 202:
            return 409, "This report is already being sent."
        # Uncertain transport failures never cause automatic re-transmission.
        return 502, "Sentry did not confirm the report. It was not sent again."


relay = ReportRelay()
