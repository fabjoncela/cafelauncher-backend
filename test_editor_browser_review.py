"""Disposable real Chromium HTTPS editor acceptance; no real credentials or Runner."""
import json
import secrets
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from test_backend import graphics_payload, profile_payload
import server

class EditorBrowserReview(unittest.TestCase):
    def test_real_https_browser_get_and_revoke(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            cert, key = path / "cert.pem", path / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost", "-keyout", str(key), "-out", str(cert)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            password = "disposable-browser-passphrase-" + "a" * 48
            replacement = "disposable-replacement-passphrase-" + "r" * 48
            with patch.dict(os.environ, {
                "CAFELAUNCHER_DATA_DIR": root,
                "CAFELAUNCHER_SYNC_TOKEN": "disposable-sync-" + "s"*40,
                "CAFELAUNCHER_PUBLISH_TOKEN": "disposable-publish-" + "p"*40,
                "CAFELAUNCHER_EDITOR_ENABLED": "1",
                "CAFELAUNCHER_EDITOR_AUTH_MODE": "profile-password-v1",
            }):
                server._initialize()
                with server._connect() as db:
                    db.execute("INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) VALUES (?, 1, ?, ?, ?, ?)", ("FabMode", server._utc_now(), json.dumps(profile_payload()), json.dumps(graphics_payload()), 'sensitivity "1.2"\n'))
                httpd = server.BoundedHTTPServer(("127.0.0.1", 0), server.ApiHandler)
                origin = f"https://localhost:{httpd.server_address[1]}"
                tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                tls.load_cert_chain(cert, key)
                httpd.socket = tls.wrap_socket(httpd.socket, server_side=True)
                th = threading.Thread(target=httpd.serve_forever, daemon=True)
                with patch.dict(os.environ, {"CAFELAUNCHER_EDITOR_ORIGIN": origin, "CAFELAUNCHER_ACTION_ORIGIN": origin}):
                    th.start()
                    try:
                        with sync_playwright() as playwright:
                            browser = playwright.chromium.launch(headless=True)
                            # Only the short-lived local fixture certificate is untrusted.
                            context = browser.new_context(ignore_https_errors=True)
                            def reset_profile(reset_page, value):
                                grant = server.ApiHandler.editor_admin_reset("issue-reset","FabMode",secrets.token_urlsafe(32))
                                self.assertTrue(grant["ok"])
                                reset_page.goto(grant["data"]["resetUrl"])
                                expect(reset_page.locator("#reset-panel")).to_be_visible()
                                self.assertEqual(reset_page.url, origin+"/profile-reset")
                                reset_page.locator("#reset-password").fill(value)
                                reset_page.locator("#reset-confirm").fill(value)
                                reset_page.once("dialog",lambda dialog:dialog.accept())
                                with reset_page.expect_response(lambda r:r.url==origin+"/v1/editor/reset" and r.request.method=="POST") as reset:
                                    reset_page.locator("#reset-submit").click()
                                self.assertEqual(reset.value.status,200)
                                expect(reset_page.locator("#reset-status")).to_contain_text("Password changed")
                            page = context.new_page()
                            reset_profile(page,password)
                            page.goto(origin + "/editor")
                            page.locator("#login-profile").select_option("FabMode")
                            page.locator("#profile-password").fill(password)
                            with page.expect_response(lambda r: r.url.endswith("/v1/editor/profiles/FabMode")) as got:
                                page.locator("#authenticate").click()
                            response = got.value
                            self.assertEqual(response.status, 200)
                            self.assertEqual(response.request.all_headers().get("sec-fetch-site"), "same-origin")
                            self.assertNotIn("origin", response.request.all_headers())
                            expect(page.locator("#revision")).to_contain_text("Revision 1", timeout=5000)
                            expect(page.locator("#display-policy")).to_contain_text("ApplyPreset")
                            self.assertEqual(page.locator('input[name="graphics.DisplayPolicy"]').count(),0)
                            # Actual browser form namespaces and a durable disposable save.
                            page.locator('input[name="profile.Width"]').fill("1600")
                            page.locator('input[name="settings.Width"]').fill("1024")
                            expect(page.locator("#apply-profile")).to_be_disabled()
                            with page.expect_response(lambda r: r.url.endswith("/v1/editor/profiles/FabMode/save")) as saved:
                                page.locator("#save").click()
                            self.assertEqual(saved.value.status, 200)
                            expect(page.locator("#revision")).to_contain_text("Revision 2")
                            expect(page.locator("#save")).to_be_enabled()
                            with server._connect() as db:
                                row = db.execute("SELECT profile_json, graphics_json FROM profile_revisions ORDER BY revision DESC LIMIT 1").fetchone()
                                self.assertEqual(json.loads(row["profile_json"])["Width"], 1600)
                                self.assertEqual(json.loads(row["graphics_json"])["Settings"]["Width"], 1024)
                                self.assertEqual(json.loads(row["graphics_json"])["DisplayPolicy"], "ApplyPreset")
                            page.locator("#history").click()
                            page.locator("#history-list li").filter(has_text="Revision 1").get_by_role("button").click()
                            expect(page.locator("#status")).to_contain_text("unsaved draft")
                            expect(page.locator("#apply-profile")).to_be_disabled()
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT MAX(revision) FROM profile_revisions").fetchone()[0], 2)
                            page.locator("#discard").click()
                            expect(page.locator("#apply-profile")).to_be_enabled()
                            # Create a local disposable action ticket only; no Runner is installed,
                            # invoked or connected, and no action is claimed.
                            page.once("dialog", lambda dialog: dialog.accept())
                            with page.expect_response(lambda r: r.url == origin + "/v1/actions" and r.request.method == "POST") as queued:
                                page.locator("#apply-profile").click()
                            self.assertEqual(queued.value.status, 201)
                            self.assertEqual(queued.value.request.post_data_json["profileRevision"], 2)
                            expect(page.locator("#apply-profile")).to_be_enabled()
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT profile_revision, state FROM action_requests").fetchone()[:], (2, "REQUESTED"))
                                db.execute("INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) SELECT profile_name, 3, created_utc, profile_json, graphics_json, cfg_text FROM profile_revisions WHERE revision=2")
                            page.once("dialog", lambda dialog: dialog.accept())
                            with page.expect_response(lambda r: r.url == origin + "/v1/actions" and r.request.method == "POST") as stale:
                                page.locator("#apply-profile").click()
                            self.assertEqual(stale.value.status, 409)
                            expect(page.locator("#apply-profile")).to_be_enabled()
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0], 1)
                            # Revocation invalidates the existing session prior to public ticket acquisition.
                            reset_page=context.new_page()
                            reset_profile(reset_page,replacement)
                            reset_page.close()
                            page.once("dialog", lambda dialog: dialog.accept())
                            with page.expect_response(lambda r: r.url == origin + "/v1/editor/session" and r.request.method == "GET") as revoked:
                                page.locator("#apply-profile").click()
                            self.assertEqual(revoked.value.status, 401)
                            page.locator("#auth-panel").wait_for(state="visible")
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0], 1)
                            page.locator("#login-profile").select_option("FabMode")
                            page.locator("#profile-password").fill(replacement)
                            page.locator("#authenticate").click()
                            expect(page.locator("#editor-panel")).to_be_visible()
                            with page.expect_response(lambda r:r.url==origin+"/v1/editor/logout" and r.request.method=="POST") as logout:
                                page.locator("#logout").click()
                            self.assertEqual(logout.value.status,200)
                            expect(page.locator("#auth-panel")).to_be_visible()
                            self.assertFalse(any(c["name"]==server.EDITOR_SESSION_COOKIE for c in context.cookies()))
                            browser.close()
                    finally:
                        httpd.shutdown()
                        httpd.server_close()
                        th.join(2)

if __name__ == "__main__":
    unittest.main()
