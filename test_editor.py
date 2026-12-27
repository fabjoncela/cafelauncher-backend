import base64
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_backend import graphics_payload, profile_payload
import server


class PrivateEditorTests(unittest.TestCase):
    origin = "https://editor.cafelauncher.example"
    owner_token = "owner-token-" + "o" * 40

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base_environment = patch.dict(os.environ, {
            "CAFELAUNCHER_DATA_DIR": self.temp.name,
            "CAFELAUNCHER_SYNC_TOKEN": "sync-token-" + "s" * 40,
            "CAFELAUNCHER_PUBLISH_TOKEN": "publish-token-" + "p" * 40,
            "CAFELAUNCHER_ACTION_ORIGIN": "https://cafelauncher.example:10000",
        }, clear=False)
        self.base_environment.start()
        server._initialize()
        self.httpd = server.BoundedHTTPServer(("127.0.0.1", 0), server.ApiHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.env = patch.dict(os.environ, {
            "CAFELAUNCHER_EDITOR_ENABLED": "1",
            "CAFELAUNCHER_EDITOR_ORIGIN": self.origin,
            "CAFELAUNCHER_EDITOR_OWNER_TOKEN": self.owner_token,
        })
        self.env.start()
        with server._connect() as db:
            db.execute(
                "INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) VALUES (?, 1, ?, ?, ?, ?)",
                ("FabMode", server._utc_now(), json.dumps(profile_payload()), json.dumps(graphics_payload()), 'sensitivity "1.2"\n'),
            )

    def tearDown(self):
        self.env.stop()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.base_environment.stop()
        self.temp.cleanup()

    def request(self, path, *, method="GET", body=None, token=None, headers=None):
        request_headers = dict(headers or {})
        if token:
            request_headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            request_headers["Content-Type"] = "application/json"
        request = Request(self.base + path, data=body, headers=request_headers, method=method)
        try:
            with urlopen(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def editor_headers(self, cookie=None, csrf=None):
        headers = {"Origin": self.origin, "Host": "editor.cafelauncher.example", "Sec-Fetch-Site": "same-origin"}
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-Cafe-Editor-CSRF"] = csrf
        return headers

    def authenticate(self):
        status, headers, body = self.request(
            "/v1/editor/session", method="POST", token=self.owner_token,
            headers=self.editor_headers(), body=b"{}",
        )
        self.assertEqual(status, 200, body)
        self.auth_result = json.loads(body)
        return headers["Set-Cookie"].split(";", 1)[0], self.auth_result["csrfToken"]

    def current(self, cookie):
        status, _, body = self.request("/v1/editor/profiles/FabMode", headers=self.editor_headers(cookie))
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def save_payload(self, current, request_id=None):
        profile = dict(current["profile"])
        profile["PointerSpeed"] = 11
        return {
            "requestId": request_id or base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("="),
            "expectedRevision": current["revision"],
            "baseDigest": current["baseDigest"],
            "profile": profile,
            "graphics": current["graphics"],
            "cfg": current["cfg"],
        }

    def test_disabled_by_default_and_public_sync_token_cannot_open_editor(self):
        with patch.dict(os.environ, {"CAFELAUNCHER_EDITOR_ENABLED": "0"}):
            self.assertEqual(self.request("/v1/editor", headers=self.editor_headers())[0], 404)
            self.assertEqual(self.request("/v1/editor/session", method="POST", token=self.owner_token, headers=self.editor_headers(), body=b"{}")[0], 404)
        self.assertEqual(self.request("/v1/editor/session", method="POST", token="sync-token-" + "s" * 40, headers=self.editor_headers(), body=b"{}")[0], 401)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode", headers={**self.editor_headers(), "Cookie": "CafeLauncherActionSession=not-an-editor-session"})[0], 401)

    def test_owner_session_origin_csrf_cas_history_and_idempotent_receipt(self):
        cookie, csrf = self.authenticate()
        self.assertFalse(self.auth_result["runnerActionsAvailable"])
        current = self.current(cookie)
        self.assertEqual(len(current["baseDigest"]), 64)
        payload = self.save_payload(current)
        headers = self.editor_headers(cookie, csrf)
        status, _, body = self.request("/v1/editor/profiles/FabMode/save", method="PUT", headers=headers, body=json.dumps(payload).encode())
        self.assertEqual(status, 200, body)
        saved = json.loads(body)
        self.assertEqual(saved["revision"], 2)
        status, replay_headers, replay_body = self.request("/v1/editor/profiles/FabMode/save", method="PUT", headers=headers, body=json.dumps(payload).encode())
        self.assertEqual(status, 200)
        self.assertEqual(replay_headers["Idempotent-Replay"], "true")
        self.assertEqual(json.loads(replay_body), saved)
        changed = self.save_payload(current)
        changed["requestId"] = base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/save", method="PUT", headers=headers, body=json.dumps(changed).encode())[0], 409)
        status, _, history = self.request("/v1/editor/profiles/FabMode/history", headers=self.editor_headers(cookie))
        self.assertEqual(status, 200)
        self.assertEqual([row["revision"] for row in json.loads(history)["revisions"]], [2, 1])
        status, _, graphics_history = self.request("/v1/editor/profiles/FabMode/graphics-history?limit=3", headers=self.editor_headers(cookie))
        self.assertEqual(status, 200)
        self.assertEqual([row["revision"] for row in json.loads(graphics_history)["revisions"]], [2, 1])
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/save", method="PUT", headers=self.editor_headers(cookie, "x" * 43), body=json.dumps(payload).encode())[0], 403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/save", method="PUT", headers={**headers, "Origin": "https://attacker.example"}, body=json.dumps(payload).encode())[0], 403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode", headers={**self.editor_headers(cookie), "Origin": f"{self.origin}/"})[0], 403)

    def test_expired_editor_session_and_same_origin_runner_capability(self):
        cookie, _csrf = self.authenticate()
        with server._connect() as connection:
            connection.execute("UPDATE editor_sessions SET expires_at = ?", (time.time() - 1,))
        self.assertEqual(self.request("/v1/editor/profiles/FabMode", headers=self.editor_headers(cookie))[0], 401)
        with patch.dict(os.environ, {"CAFELAUNCHER_ACTION_ORIGIN": self.origin}):
            status, _, body = self.request(
                "/v1/editor/session", method="POST", token=self.owner_token,
                headers=self.editor_headers(), body=b"{}",
            )
        self.assertEqual(status, 200, body)
        self.assertTrue(json.loads(body)["runnerActionsAvailable"])

    def test_signed_private_bridge_rotates_revokes_and_rate_limits(self):
        identity = "owner@example.tailnet"
        bridge_secret = "bridge-secret-for-disposable-test-" + "b" * 32
        bearer = "rotating-owner-token-" + "r" * 32
        key_path = os.path.join(self.temp.name, "owner-keys.json")
        key_document = {
            "keys": [{
                "id": "owner-key-1",
                "bridgeSecret": bridge_secret,
                "tokenSha256": hashlib.sha256(bearer.encode()).hexdigest(),
                "notBeforeUtc": "2020-01-01T00:00:00Z",
                "expiresUtc": "2099-01-01T00:00:00Z",
            }],
            "revokedIds": [],
        }
        with open(key_path, "w", encoding="utf-8") as stream:
            json.dump(key_document, stream)
        with patch.dict(os.environ, {
            "CAFELAUNCHER_EDITOR_OWNER_KEYS_FILE": key_path,
            "CAFELAUNCHER_EDITOR_OWNER_IDENTITY": identity,
        }, clear=False):
            timestamp = str(int(time.time()))
            nonce = "bridge-nonce-disposable-001"
            canonical = "\n".join(("POST", "/v1/editor/session", self.origin, identity, timestamp, nonce))
            signature = hmac.new(bridge_secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
            headers = {
                **self.editor_headers(),
                "X-Cafe-Editor-Key-Id": "owner-key-1",
                "X-Cafe-Editor-Identity": identity,
                "X-Cafe-Editor-Timestamp": timestamp,
                "X-Cafe-Editor-Nonce": nonce,
                "X-Cafe-Editor-Signature": signature,
            }
            status, _, body = self.request("/v1/editor/session", method="POST", headers=headers, body=b"{}")
            self.assertEqual(status, 200, body)
            self.assertEqual(json.loads(body)["authMethod"], "bridge")
            self.assertEqual(self.request("/v1/editor/session", method="POST", headers=headers, body=b"{}")[0], 401)
            key_document["revokedIds"] = ["owner-key-1"]
            with open(key_path, "w", encoding="utf-8") as stream:
                json.dump(key_document, stream)
            rotated_headers = {**headers, "X-Cafe-Editor-Nonce": "bridge-nonce-disposable-002"}
            self.assertEqual(self.request("/v1/editor/session", method="POST", headers=rotated_headers, body=b"{}")[0], 401)
            status, _, body = self.request("/v1/editor/session", method="POST", token=bearer, headers=self.editor_headers(), body=b"{}")
            self.assertEqual(status, 401, body)
        with server._connect() as connection:
            connection.execute("DELETE FROM editor_auth_limits")
        with patch.object(server, "EDITOR_AUTH_FAILURE_LIMIT", 2):
            self.assertEqual(self.request("/v1/editor/session", method="POST", token="wrong-" + "x" * 40, headers=self.editor_headers(), body=b"{}")[0], 401)
            self.assertEqual(self.request("/v1/editor/session", method="POST", token="wrong-" + "y" * 40, headers=self.editor_headers(), body=b"{}")[0], 401)
            self.assertEqual(self.request("/v1/editor/session", method="POST", token="wrong-" + "z" * 40, headers=self.editor_headers(), body=b"{}")[0], 429)
        with server._connect() as connection:
            events = connection.execute("SELECT event, outcome, detail_code, subject_hash FROM editor_audit_events ORDER BY event_id").fetchall()
        self.assertTrue(any(row["detail_code"] == "owner_authenticated" for row in events))
        self.assertTrue(any(row["detail_code"] == "rate_limited" for row in events))
        self.assertTrue(all(row["subject_hash"] is None or len(row["subject_hash"]) == 64 for row in events))


if __name__ == "__main__":
    unittest.main()
