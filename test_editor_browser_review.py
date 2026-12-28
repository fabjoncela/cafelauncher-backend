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
            password = "é1234567"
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
                    source_graphics=graphics_payload("ArliMode")
                    source_graphics["RefreshPolicy"]="Highest";source_graphics["ScalingMode"]=5
                    source_graphics["Settings"].update(Width=1600,Height=900);source_graphics["Settings"].pop("RefreshHz")
                    db.execute("INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) VALUES (?, 1, ?, ?, ?, ?)", ("ArliMode", server._utc_now(), json.dumps(profile_payload("ArliMode")), json.dumps(source_graphics), 'sensitivity "2.5"\n'))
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
                                reset_page.set_viewport_size({"width": 390, "height": 844})
                                reset_page.goto(grant["data"]["resetUrl"])
                                expect(reset_page.locator("#reset-panel")).to_be_visible()
                                self.assertEqual(reset_page.url, origin+"/profile-reset")
                                attempted=[]
                                def collect_reset(request):
                                    if request.url==origin+"/v1/editor/reset": attempted.append(request.method)
                                reset_page.on("request",collect_reset)
                                reset_page.locator("#reset-password").fill("short77")
                                reset_page.locator("#reset-confirm").fill("short77")
                                reset_page.locator("#reset-submit").click()
                                expect(reset_page.locator("#reset-status")).to_contain_text("too short")
                                reset_page.locator("#reset-password").fill(value)
                                reset_page.locator("#reset-confirm").fill(value+"x")
                                reset_page.locator("#reset-submit").click()
                                expect(reset_page.locator("#reset-status")).to_contain_text("do not match")
                                reset_page.locator("#reset-show-passwords").check()
                                expect(reset_page.locator("#reset-password")).to_have_attribute("type","text")
                                expect(reset_page.locator("#reset-confirm")).to_have_attribute("type","text")
                                reset_page.locator("#reset-show-passwords").uncheck()
                                expect(reset_page.locator("#reset-password")).to_have_attribute("type","password")
                                expect(reset_page.locator("#reset-confirm")).to_have_attribute("type","password")
                                reset_page.locator("#reset-password").fill("😀"*65)
                                reset_page.locator("#reset-confirm").fill("😀"*65)
                                reset_page.locator("#reset-submit").click()
                                expect(reset_page.locator("#reset-status")).to_contain_text("256 UTF-8 bytes")
                                self.assertEqual(attempted, [])
                                reset_page.remove_listener("request",collect_reset)
                                reset_page.locator("#reset-password").fill(value)
                                import unicodedata
                                reset_page.locator("#reset-confirm").fill(unicodedata.normalize("NFD",value))
                                reset_page.once("dialog",lambda dialog:dialog.accept())
                                with reset_page.expect_response(lambda r:r.url==origin+"/v1/editor/reset" and r.request.method=="POST") as reset:
                                    reset_page.locator("#reset-submit").click()
                                self.assertEqual(reset.value.status,200)
                                expect(reset_page.locator("#reset-status")).to_contain_text("Password changed")
                            page = context.new_page()
                            reset_profile(page,password)
                            # Actual dashboard link, including minimum viewport;
                            # navigation itself must not issue an action ticket.
                            page.goto(origin + "/")
                            edit_link = page.get_by_role("link", name="Edit Profile", exact=True)
                            expect(edit_link).to_be_visible()
                            expect(edit_link).to_have_attribute("href", "/editor")
                            page.set_viewport_size({"width": 320, "height": 720})
                            edit_link.scroll_into_view_if_needed()
                            expect(edit_link).to_be_in_viewport()
                            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                            page.set_viewport_size({"width": 1280, "height": 720})
                            edit_link.click()
                            self.assertEqual(page.url, origin + "/editor")
                            expect(page.locator("#auth-panel")).to_be_visible()
                            # Public optional preview is independent of identity, local
                            # profile state and action APIs. Wait for all static modules
                            # before observing any request caused by user interaction.
                            expect(page.locator("#local-previews-ready")).to_contain_text("tools ready")
                            page.wait_for_load_state("networkidle")
                            with server._connect() as db:
                                preview_before = tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                                                       for table in ("profile_revisions", "action_requests", "editor_sessions", "editor_receipts"))
                            preview_requests=[]
                            def track_preview(request):
                                preview_requests.append((request.method, request.url))
                            page.on("request", track_preview)
                            page.set_viewport_size({"width": 320, "height": 720})
                            page.locator("#local-cs2-previews summary").click()
                            self.assertTrue(page.evaluate("document.querySelector('#local-cs2-previews').scrollWidth <= document.querySelector('#local-cs2-previews').clientWidth"))
                            code="CSvbPubOq37zTGqtsPTP5QTrp5CB4xFXiKRLfzJsm49ZRe"
                            page.locator("#local-crosshair-code").fill(code)
                            page.locator("#local-crosshair-preview").click()
                            expect(page.locator("#local-crosshair-status")).to_contain_text("Preview ready")
                            expect(page.locator("#local-crosshair-values")).to_contain_text("255, 0, 0, 255")
                            expect(page.locator("#local-crosshair-canvas")).to_be_visible()
                            self.assertTrue(page.locator("#local-crosshair-canvas").evaluate("(c)=>{const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;for(let i=0;i<d.length;i+=4)if(d[i]>200&&d[i+1]<80&&d[i+2]<80)return true;return false;}"))
                            page.locator("#local-crosshair-code").fill("unsupported fixture")
                            expect(page.locator("#local-crosshair-result")).to_be_hidden()
                            page.locator("#local-crosshair-preview").click()
                            expect(page.locator("#local-crosshair-status")).to_contain_text("Invalid or unsupported")
                            page.locator("#local-viewmodel-text").fill("viewmodel_presetpos 1; bind V switchhands")
                            page.locator("#local-viewmodel-preview").click()
                            expect(page.locator("#local-viewmodel-values")).to_contain_text("Restore default")
                            expect(page.locator("#local-viewmodel-values")).to_contain_text("Hand-switch key V")
                            page.locator("#local-viewmodel-text").fill('exec <script>fixture-secret</script>')
                            expect(page.locator("#local-viewmodel-result")).to_be_hidden()
                            page.locator("#local-viewmodel-preview").click()
                            expect(page.locator("#local-viewmodel-status")).to_contain_text("Only supported")
                            self.assertNotIn("fixture-secret", page.locator("#local-viewmodel-status").inner_text())
                            page.locator("#local-cs2-previews summary").click()
                            expect(page.locator("#local-viewmodel-text")).to_have_value("")
                            expect(page.locator("#local-crosshair-code")).to_have_value("")
                            page.remove_listener("request", track_preview)
                            self.assertEqual(preview_requests, [])
                            self.assertFalse(any(c["name"] == server.EDITOR_SESSION_COOKIE for c in context.cookies()))
                            with server._connect() as db:
                                preview_after = tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                                                      for table in ("profile_revisions", "action_requests", "editor_sessions", "editor_receipts"))
                            self.assertEqual(preview_before, preview_after)
                            page.set_viewport_size({"width": 1280, "height": 720})
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0], 0)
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
                            # Local preview does not alter signed-in editor draft or
                            # create a request; its own controls are not profile fields.
                            expect(page.locator("#apply-profile")).to_be_enabled()
                            preview_requests.clear()
                            page.on("request", track_preview)
                            page.locator("#local-cs2-previews summary").click()
                            page.locator("#local-viewmodel-text").fill("viewmodel_fov 68")
                            page.locator("#local-viewmodel-preview").click()
                            expect(page.locator("#local-viewmodel-values")).to_contain_text("68")
                            expect(page.locator("#apply-profile")).to_be_enabled()
                            expect(page.locator("#revision")).to_contain_text("Revision 1")
                            page.locator("#local-viewmodel-clear").click()
                            expect(page.locator("#local-viewmodel-text")).to_have_value("")
                            page.locator("#local-cs2-previews summary").click()
                            page.remove_listener("request", track_preview)
                            self.assertEqual(preview_requests, [])
                            self.assertEqual(page.locator('input[name="graphics.DisplayPolicy"]').count(),0)
                            # Explicit typed viewmodel staging is separate from anonymous preview.
                            page.locator("#editor-viewmodel-text").fill("viewmodel_fov 68; bind V switchhands")
                            page.locator("#stage-viewmodel").click()
                            expect(page.locator("#viewmodel-stage-status")).to_contain_text("staged for FabMode")
                            crosshair_code="CSvbPubOq37zTGqtsPTP5QTrp5CB4xFXiKRLfzJsm49ZRe"
                            page.locator("#editor-crosshair-code").fill(crosshair_code)
                            page.locator("#stage-crosshair").click()
                            expect(page.locator("#crosshair-stage-status")).to_contain_text("staged for FabMode")
                            page.locator("#editor-crosshair-code").fill("invalid fixture")
                            page.locator("#stage-crosshair").click()
                            expect(page.locator("#crosshair-stage-status")).to_contain_text("Existing staged changes remain unchanged")
                            expect(page.locator("#apply-profile")).to_be_disabled()
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT MAX(revision) FROM profile_revisions").fetchone()[0], 1)
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0], 0)
                            # Copy only public saved source graphics into controls in place.
                            page.locator('input[name="profile.Width"]').fill("invalid 0016")
                            page.locator('input[name="profile.LaunchApps"]').uncheck()
                            page.locator("#copy-graphics-source").select_option("ArliMode")
                            with page.expect_response(lambda r: r.url == origin+"/v1/graphics/ArliMode") as copy_response:
                                page.locator("#copy-graphics").click()
                            self.assertEqual(copy_response.value.status,200)
                            self.assertEqual(copy_response.value.request.method,"GET")
                            self.assertNotIn("cookie",copy_response.value.request.all_headers())
                            expect(page.locator("#copy-graphics-status")).to_contain_text("ArliMode revision 1")
                            expect(page.locator('input[name="profile.Width"]')).to_have_value("invalid 0016")
                            expect(page.locator('input[name="profile.LaunchApps"]')).not_to_be_checked()
                            expect(page.locator('input[name="settings.Width"]')).to_have_value("1600")
                            expect(page.locator('input[name="settings.Height"]')).to_have_value("900")
                            expect(page.locator('input[name="settings.RefreshHz"]')).to_have_value("")
                            expect(page.locator('input[name="graphics.RefreshPolicy"]')).to_have_value("Highest")
                            expect(page.locator('input[name="graphics.ScalingMode"]')).to_have_value("5")
                            expect(page.locator("#viewmodel-stage-status")).to_contain_text("staged for FabMode")
                            expect(page.locator("#crosshair-stage-status")).to_contain_text("Existing staged changes remain unchanged")
                            expect(page.locator("#apply-profile")).to_be_disabled()
                            with server._connect() as db:
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()[0],2)
                                self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0],0)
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
                                row = db.execute("SELECT profile_json, graphics_json, cfg_text FROM profile_revisions ORDER BY revision DESC LIMIT 1").fetchone()
                                from validation import apply_editor_cfg_edits
                                self.assertEqual(row["cfg_text"], apply_editor_cfg_edits('sensitivity "1.2"\nviewmodel_fov "68"\nviewmodel_presetpos "0"\n', {"crosshair":{"shareCode":crosshair_code},"handSwitch":{"key":"V","action":"switchhands"}}, voice_keys=("", "")))
                                self.assertEqual(json.loads(row["profile_json"])["Width"], 1600)
                                self.assertEqual(json.loads(row["graphics_json"])["Settings"]["Width"], 1024)
                                self.assertEqual(json.loads(row["graphics_json"])["DisplayPolicy"], "ApplyPreset")
                                self.assertEqual(json.loads(row["graphics_json"])["Settings"]["Height"],900)
                                self.assertNotIn("RefreshHz",json.loads(row["graphics_json"])["Settings"])
                                self.assertFalse(json.loads(row["profile_json"])["LaunchApps"])
                                source_row=db.execute("SELECT graphics_json,cfg_text FROM profile_revisions WHERE profile_name='ArliMode'").fetchone()
                                self.assertEqual(json.loads(source_row["graphics_json"]),source_graphics)
                                self.assertEqual(source_row["cfg_text"],'sensitivity "2.5"\n')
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


class DedicatedAdminBrowserReview(unittest.TestCase):
    def test_real_https_cross_port_home_settings_navigation(self):
        # Disposable exact Home renderer and dedicated handler, real Chromium
        # navigation across two HTTPS origins on the same hostname. Tailscale
        # owner identity and topology are inert fixture values only.
        import sys
        from http.server import HTTPServer
        from contextlib import ExitStack
        module_dir = Path(__file__).resolve().parent / "home-remote"
        sys.path.insert(0, str(module_dir))
        try:
            from dashboard import Handler, Remote, ProfileAdmin
            from profile_admin_service import DedicatedProfileAdminHandler
        finally:
            sys.path.remove(str(module_dir))
        with tempfile.TemporaryDirectory(prefix="cafe-admin-browser-") as root, ExitStack() as stack:
            cert, key = Path(root)/"cert.pem", Path(root)/"key.pem"
            subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
                            "-subj","/CN=localhost","-addext","subjectAltName=DNS:localhost",
                            "-keyout",str(key),"-out",str(cert)],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);tls.load_cert_chain(cert,key)
            home=stack.enter_context(HTTPServer(("127.0.0.1",0),Handler))
            admin=stack.enter_context(HTTPServer(("127.0.0.1",0),DedicatedProfileAdminHandler))
            for service in (home,admin):
                service.socket=tls.wrap_socket(service.socket,server_side=True)
                service.owner="fixture-owner@test"
                service.origin=f"https://localhost:{service.server_port}"
            home.profile_admin_link=admin.origin
            calls=[]
            def rpc(request):
                calls.append(request)
                if request["op"]!="list": raise AssertionError("Unexpected browser mutation")
                return {"ok":True,"data":{"profiles":[{"name":"FabMode","passwordConfigured":False,"resetPending":False}]}}
            admin.profile_admin=ProfileAdmin("https://public.fixture.invalid",21001,call=rpc)
            admin.profile_admin.home_origin=home.origin
            admin.verify_starter_serve=lambda *_:True
            ready=threading.Event()
            def serve_home():
                home.remote=Remote(":memory:",lambda:None,lambda:1000)
                ready.set()
                try:home.serve_forever()
                finally:home.remote.db.close()
            ht=threading.Thread(target=serve_home,daemon=True);at=threading.Thread(target=admin.serve_forever,daemon=True)
            ht.start();at.start()
            self.assertTrue(ready.wait(3))
            try:
                with sync_playwright() as playwright:
                    # Local development may point at an already-installed Chromium;
                    # hosted CI uses the existing pinned Playwright Chromium.
                    executable=os.environ.get("CAFE_TEST_CHROMIUM_EXECUTABLE")
                    args={"executable_path":executable} if executable else {}
                    browser=playwright.chromium.launch(headless=True,**args)
                    context=browser.new_context(ignore_https_errors=True,extra_http_headers={"Tailscale-User-Login":"fixture-owner@test"})
                    page=context.new_page()
                    self.assertEqual(page.goto(home.origin+"/?view=settings").status,200)
                    link=page.get_by_role("link",name="Open Profile Admin")
                    self.assertEqual(link.get_attribute("referrerpolicy"),"origin")
                    with page.expect_response(lambda r:r.url==admin.origin+"/admin/profiles") as seen:
                        link.click()
                    response=seen.value
                    self.assertEqual(response.status,200)
                    headers=response.request.all_headers()
                    self.assertEqual(headers.get("sec-fetch-site"),"same-site")
                    self.assertEqual(headers.get("sec-fetch-mode"),"navigate")
                    self.assertEqual(headers.get("sec-fetch-dest"),"document")
                    self.assertEqual(headers.get("sec-fetch-user"),"?1")
                    self.assertEqual(headers.get("referer"),home.origin+"/")
                    expect(page.get_by_role("heading",name="Private Profile Admin")).to_be_visible()
                    self.assertEqual(calls,[{"op":"list"}])
                    browser.close()
            finally:
                home.shutdown();admin.shutdown();ht.join(2);at.join(2)

if __name__ == "__main__":
    unittest.main()
