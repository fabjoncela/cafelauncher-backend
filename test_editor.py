"""Disposable per-profile editor auth, reset, and scope tests. No live credentials."""
import base64
import hashlib
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlsplit

from test_backend import graphics_payload, profile_payload
import server


class PrivateEditorTests(unittest.TestCase):
    origin = "https://editor.cafelauncher.example"
    fab_password = "fixture-fab-passphrase-" + "f"*20
    oli_password = "fixture-oli-passphrase-" + "o"*20

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        environment = patch.dict(os.environ, {
            "CAFELAUNCHER_DATA_DIR": self.temp.name,
            "CAFELAUNCHER_SYNC_TOKEN": "sync-token-" + "s"*40,
            "CAFELAUNCHER_PUBLISH_TOKEN": "publish-token-" + "p"*40,
            "CAFELAUNCHER_EDITOR_ENABLED": "1",
            "CAFELAUNCHER_EDITOR_AUTH_MODE": "profile-password-v1",
            "CAFELAUNCHER_EDITOR_ORIGIN": self.origin,
            "CAFELAUNCHER_ACTION_ORIGIN": self.origin,
            "CAFELAUNCHER_EDITOR_OWNER_TOKEN": "obsolete-owner-token-" + "x"*40,
        })
        environment.start()
        self.addCleanup(environment.stop)
        # Cheap parameters ONLY for disposable functional fixture. Production
        # defaults and native real-KDF measurement are separate evidence.
        kdf = patch.object(server, "EDITOR_PASSWORD_SCRYPT_N", 1 << 10)
        kdf.start()
        self.addCleanup(kdf.stop)
        slots=patch.object(server,"EDITOR_PASSWORD_KDF_SLOTS",threading.BoundedSemaphore(2))
        slots.start()
        self.addCleanup(slots.stop)
        server._initialize()
        with server._connect() as db:
            for name in ("FabMode", "OliMode"):
                db.execute("INSERT INTO profile_revisions(profile_name, revision, created_utc, profile_json, graphics_json, cfg_text) VALUES (?,1,?,?,?,?)", (name, server._utc_now(), json.dumps(profile_payload(name)), json.dumps(graphics_payload(name)), 'sensitivity "1.2"\n'))
        self.httpd = server.BoundedHTTPServer(("127.0.0.1",0), server.ApiHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.addCleanup(self.stop_http)
        for profile,password in (("FabMode",self.fab_password),("OliMode",self.oli_password)):
            self.assertEqual(self.reset(self.issue(profile),password)[0],200)

    def test_profile_password_minimum_eight_normalized_codepoints(self):
        self.assertIsNone(server.ApiHandler._editor_password_bytes("seven77"))
        self.assertEqual(server.ApiHandler._editor_password_bytes("eight888"), b"eight888")
        self.assertEqual(server.ApiHandler._editor_password_bytes("é1234567"), "é1234567".encode())
        self.assertEqual(server.ApiHandler._editor_password_bytes("e\u03011234567"), "é1234567".encode())
        self.assertIsNone(server.ApiHandler._editor_password_bytes("😀"*65))
        self.assertIsNone(server.ApiHandler._editor_password_bytes("eight888\x00"))
        self.assertIsNone(server.ApiHandler._editor_password_bytes("eight888\ud800"))
        self.assertEqual(self.reset(self.issue("FabMode"), "eight888")[0], 200)
        self.assertEqual(self.login("FabMode", "eight888")[0], 200)

    def test_public_edit_profile_link_matches_actual_editor_gate(self):
        link = b'<a class="profile-editor-link" href="/editor">Edit Profile</a>'
        with server._connect() as db:
            before = tuple(db.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()) + tuple(db.execute("SELECT COUNT(*) FROM action_requests").fetchone())
        status, headers, body = self.request("/", headers={"Host": "editor.cafelauncher.example"})
        self.assertEqual(status, 200)
        self.assertEqual(body.count(link), 1)
        self.assertNotIn(b"PROFILE_EDITOR_LINK", body)
        self.assertIn(b'id="do-all-button"', body)
        self.assertEqual(headers["Cache-Control"], "no-cache")
        self.assertEqual(self.request("/editor", headers={"Host": "editor.cafelauncher.example"})[0], 200)
        for host in ("other.example", "editor.cafelauncher.example:9444"):
            status, _, body = self.request("/", headers={"Host": host})
            self.assertEqual(status, 200)
            self.assertNotIn(link, body)
            self.assertEqual(self.request("/editor", headers={"Host": host})[0], 403)
        for bad in ({"CAFELAUNCHER_EDITOR_ENABLED": "0"},
                    {"CAFELAUNCHER_EDITOR_AUTH_MODE": "obsolete"},
                    {"CAFELAUNCHER_EDITOR_ORIGIN": "http://editor.cafelauncher.example"}):
            with patch.dict(os.environ, bad):
                status, _, body = self.request("/", headers={"Host": "editor.cafelauncher.example"})
                self.assertEqual(status, 200)
                self.assertNotIn(link, body)
                self.assertEqual(self.request("/editor", headers={"Host": "editor.cafelauncher.example"})[0], 404)
        with server._connect() as db:
            after = tuple(db.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()) + tuple(db.execute("SELECT COUNT(*) FROM action_requests").fetchone())
        self.assertEqual(before, after)

    def test_local_preview_assets_exact_static_editor_gate(self):
        from pathlib import Path
        directory = Path(__file__).resolve().parent / "web" / "editor-local-previews"
        names = ("local-cs2-previews.mjs", "browser_crosshair_preview_review.mjs",
                 "browser_viewmodel_preview_review.mjs")
        host = {"Host": "editor.cafelauncher.example"}
        with server._connect() as db:
            before = tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                           for table in ("profile_revisions", "action_requests", "editor_sessions", "editor_receipts"))
        for name in names:
            endpoint = "/editor/" + name
            status, headers, body = self.request(endpoint, headers=host)
            self.assertEqual(status, 200)
            self.assertEqual(body, (directory / name).read_bytes())
            self.assertEqual(headers["Content-Type"], "text/javascript; charset=utf-8")
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Referrer-Policy"], "no-referrer")
            self.assertEqual(self.request(endpoint, headers={"Host": "foreign.example"})[0], 403)
            self.assertEqual(self.request(endpoint + "?other=1", headers=host)[0], 404)
            self.assertEqual(self.request("/editor//" + name, headers=host)[0], 404)
            self.assertEqual(self.request("/editor/%" + format(ord(name[0]), "02x") + name[1:], headers=host)[0], 404)
            self.assertEqual(self.request(endpoint, method="POST", body=b"{}", headers=host)[0], 404)
            with patch.dict(os.environ, {"CAFELAUNCHER_EDITOR_ENABLED": "0"}):
                self.assertEqual(self.request(endpoint, headers=host)[0], 404)
        self.assertEqual(self.request("/editor/source-manifest.json", headers=host)[0], 404)
        with server._connect() as db:
            after = tuple(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0]
                          for table in ("profile_revisions", "action_requests", "editor_sessions", "editor_receipts"))
        self.assertEqual(before, after)

    def stop_http(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(2)

    @staticmethod
    def request_id():
        return base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip("=")

    def headers(self,cookie=None,csrf=None):
        result = {"Origin": self.origin,"Host":"editor.cafelauncher.example","Sec-Fetch-Site":"same-origin"}
        if cookie: result["Cookie"]=cookie
        if csrf: result["X-Cafe-Editor-CSRF"]=csrf
        return result

    def request(self,path,*,method="GET",body=None,headers=None,token=None):
        headers=dict(headers or {})
        if token: headers["Authorization"]="Bearer "+token
        if body is not None: headers["Content-Type"]="application/json"
        try:
            with urlopen(Request(self.base+path,data=body,headers=headers,method=method),timeout=5) as response:
                return response.status,response.headers,response.read()
        except HTTPError as error:
            return error.code,error.headers,error.read()

    def login(self,profile,password):
        return self.request("/v1/editor/session",method="POST",headers=self.headers(),body=json.dumps({"profileName":profile,"password":password}).encode())

    def authenticate(self,profile="FabMode",password=None):
        status,headers,body=self.login(profile,password or (self.fab_password if profile=="FabMode" else self.oli_password))
        self.assertEqual(status,200,body)
        result=json.loads(body)
        self.assertEqual(result["profileName"],profile)
        self.assertEqual([p["name"] for p in result["schema"]["profiles"]],[profile])
        from validation import GRAPHICS_RULES, GRAPHICS_REQUIRED_SETTINGS, PROFILE_CFG_FILES
        self.assertEqual(result["schema"]["graphicsCopy"],json.loads(json.dumps({"profiles":list(PROFILE_CFG_FILES),"rules":GRAPHICS_RULES,"required":sorted(GRAPHICS_REQUIRED_SETTINGS)})))
        return headers["Set-Cookie"].split(";",1)[0],result["csrfToken"]

    def issue(self,profile,request_id=None):
        result=server.ApiHandler.editor_admin_reset("issue-reset",profile,request_id or self.request_id())
        self.assertTrue(result["ok"],result)
        url=urlsplit(result["data"]["resetUrl"])
        self.assertEqual(url.path,"/profile-reset")
        self.assertFalse(url.query)
        self.assertRegex(url.fragment,r"^[A-Za-z0-9_-]{43}$")
        return url.fragment

    def reset(self,grant,password,headers=None):
        return self.request("/v1/editor/reset",method="POST",headers=headers or {**self.headers(),"X-Cafe-Reset-Intent":"reset-password"},body=json.dumps({"grant":grant,"password":password}).encode())

    def current(self,cookie,profile="FabMode"):
        status,_,body=self.request("/v1/editor/profiles/"+profile,headers=self.headers(cookie))
        self.assertEqual(status,200,body)
        return json.loads(body)

    def save_payload(self,current,request_id=None):
        return {"requestId":request_id or self.request_id(),"expectedRevision":current["revision"],"baseDigest":current["baseDigest"],"profile":{**current["profile"],"PointerSpeed":11},"graphics":current["graphics"],"cfg":current["cfg"]}

    def save(self,profile,cookie,csrf,payload):
        return self.request("/v1/editor/profiles/"+profile+"/save",method="PUT",headers=self.headers(cookie,csrf),body=json.dumps(payload).encode())

    def test_default_off_legacy_tokens_and_generic_invalid_login(self):
        with patch.dict(os.environ,{"CAFELAUNCHER_EDITOR_AUTH_MODE":"owner-bearer-old"}):
            self.assertEqual(self.login("FabMode",self.fab_password)[0],404)
            self.assertEqual(self.request("/profile-reset",headers=self.headers())[0],404)
        with patch.dict(os.environ,{"CAFELAUNCHER_EDITOR_ENABLED":"0"}):
            self.assertEqual(self.login("FabMode",self.fab_password)[0],404)
        for token in ("sync-token-"+"s"*40,"publish-token-"+"p"*40,os.environ["CAFELAUNCHER_EDITOR_OWNER_TOKEN"]):
            self.assertEqual(self.request("/v1/editor/session",method="POST",headers=self.headers(),token=token,body=b"{}")[0],401)
        a=self.login("Unknown",self.fab_password)
        b=self.login("ArliMode",self.fab_password)
        c=self.login("FabMode","wrong-fixture-password-"+"z"*30)
        self.assertEqual([a[0],b[0],c[0]],[401,401,401])
        self.assertEqual(a[2],b[2])
        self.assertEqual(b[2],c[2])
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers("CafeLauncherActionSession="+"x"*43))[0],401)
        self.assertEqual(self.request("/v1/editor/admin")[0],404)
        self.assertEqual(self.request("/v1/editor/issue-reset",method="POST",headers=self.headers(),body=b"{}")[0],404)

    def test_logout_scope_origin_csrf_and_nonfinite_json(self):
        cookie,csrf=self.authenticate(); other,other_csrf=self.authenticate("OliMode")
        path="/v1/editor/logout"
        self.assertEqual(self.request(path,method="POST",headers=self.headers(cookie),body=b"{}")[0],403)
        self.assertEqual(self.request(path,method="POST",headers={**self.headers(cookie,csrf),"Origin":"https://other.example"},body=b"{}")[0],403)
        for raw in (b'{"extra":NaN}',b'{"extra":Infinity}',b'{"extra":-Infinity}'):
            self.assertEqual(self.request(path,method="POST",headers=self.headers(cookie,csrf),body=raw)[0],400)
            with self.assertRaises(ValueError):
                json.loads(raw,parse_constant=server.reject_json_constant)
        self.assertEqual(self.request(path,method="POST",headers=self.headers(cookie,csrf),body=b'{"profileName":"OliMode"}')[0],400)
        self.assertEqual(self.request("/v1/editor/session",headers=self.headers(cookie))[0],200)
        status,headers,body=self.request(path,method="POST",headers=self.headers(cookie,csrf),body=b"{}")
        self.assertEqual((status,json.loads(body)),(200,{"signedOut":True}))
        self.assertIn("Max-Age=0",headers["Set-Cookie"])
        self.assertEqual(self.request("/v1/editor/session",headers=self.headers(cookie))[0],401)
        self.assertEqual(self.request("/v1/editor/session",headers=self.headers(other))[0],200)
        self.assertEqual(self.request("/v1/editor/profiles/OliMode",headers=self.headers(other))[0],200)
        self.assertEqual(self.request("/v1/editor/session",headers=self.headers(self.authenticate()[0]))[0],200)

    def test_exact_profile_scope_for_every_route_and_receipt(self):
        cookie,csrf=self.authenticate()
        current=self.current(cookie)
        payload=self.save_payload(current)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
        for path in ("OliMode","OliMode/history","OliMode/history/1","OliMode/graphics-history?limit=2"):
            self.assertEqual(self.request("/v1/editor/profiles/"+path,headers=self.headers(cookie))[0],403)
        self.assertEqual(self.save("OliMode",cookie,csrf,payload)[0],403)
        current=self.current(cookie)
        override=self.save_payload(current)
        override["profile"]["ProfileName"]="OliMode"
        self.assertEqual(self.save("FabMode",cookie,csrf,override)[0],422)
        override=self.save_payload(current);override["graphics"]={**override["graphics"],"ProfileName":"OliMode"}
        self.assertEqual(self.save("FabMode",cookie,csrf,override)[0],422)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode?profileName=OliMode",headers=self.headers(cookie))[0],404)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/graphics-history?profileName=OliMode",headers=self.headers(cookie))[0],400)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers={**self.headers(cookie),"X-Profile-Name":"OliMode"})[0],403)
        other,_=self.authenticate("OliMode")
        self.assertEqual(self.current(other,"OliMode")["revision"],1)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(other))[0],403)
        self.assertEqual(json.loads(self.request("/v1/editor/session",headers=self.headers(cookie))[2])["profileName"],"FabMode")

    def test_cas_idempotence_history_origin_and_expiry(self):
        cookie,csrf=self.authenticate()
        current=self.current(cookie)
        payload=self.save_payload(current)
        result=self.save("FabMode",cookie,csrf,payload)
        self.assertEqual(result[0],200)
        self.assertEqual(json.loads(result[2])["revision"],2)
        replay=self.save("FabMode",cookie,csrf,payload)
        self.assertEqual(replay[1]["Idempotent-Replay"],"true")
        self.assertEqual(replay[2],result[2])
        self.assertEqual(self.save("FabMode",cookie,csrf,self.save_payload(current))[0],409)
        changed={**payload,"cfg":'sensitivity "2"\n'}
        self.assertEqual(self.save("FabMode",cookie,csrf,changed)[0],409)
        for route in ("history","graphics-history"):
            status,_,body=self.request("/v1/editor/profiles/FabMode/"+route,headers=self.headers(cookie))
            self.assertEqual(status,200)
            self.assertEqual([r["revision"] for r in json.loads(body)["revisions"]],[2,1])
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/history/1",headers=self.headers(cookie))[0],200)
        self.assertEqual(self.current(cookie)["revision"],2)
        headers=self.headers(cookie);del headers["Origin"]
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=headers)[0],200)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers={**headers,"Sec-Fetch-Site":"cross-site"})[0],403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers={**headers,"Host":"wrong.invalid"})[0],403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers={**self.headers(cookie),"Sec-Fetch-Site":""})[0],403)
        self.assertEqual(self.request("/editor",headers={**self.headers(),"Host":"wrong.invalid"})[0],403)
        self.assertEqual(self.request("/profile-reset",headers={**self.headers(),"Host":"wrong.invalid"})[0],403)
        self.assertEqual(self.save("FabMode",cookie,"x"*43,payload)[0],403)
        with server._connect() as db: db.execute("UPDATE editor_sessions SET expires_at=?",(time.time()-1,))
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],401)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],401)

    def test_hash_only_reset_grant_atomic_one_use_and_old_session_revocation(self):
        old_cookie,old_csrf=self.authenticate()
        other_cookie,_=self.authenticate("OliMode")
        rid=self.request_id()
        grant=self.issue("FabMode",rid)
        self.assertFalse(server.ApiHandler.editor_admin_reset("issue-reset","FabMode",rid)["ok"])
        with server._connect() as db:
            row=db.execute("SELECT * FROM editor_reset_grants WHERE profile_name='FabMode'").fetchone()
            self.assertEqual(row["grant_hash"],hashlib.sha256(grant.encode()).hexdigest())
            self.assertNotIn(grant,str(tuple(row)))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_reset_grants").fetchone()[0],1)
        self.assertEqual(self.request("/profile-reset",headers=self.headers())[0],200)
        self.assertEqual(self.request("/v1/editor/reset")[0],404)
        self.assertIn(self.request("/profile-reset",method="HEAD")[0],(200,405,501))
        self.assertEqual(self.reset(grant,self.fab_password,headers={**self.headers(),"Origin":"https://evil.invalid","X-Cafe-Reset-Intent":"reset-password"})[0],403)
        password="new-fixture-fab-password-"+"n"*24
        other="alternative-fixture-password-"+"a"*24
        # Both valid requests must reach the KDF before either can commit.
        ready=threading.Barrier(2)
        native=server.ApiHandler._editor_password_hash
        def racing(value,salt):
            ready.wait(timeout=3)
            return native(value,salt)
        with patch.object(server.ApiHandler,"_editor_password_hash",staticmethod(racing)), ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(lambda p:self.reset(grant,p)[0],(password,other)))
        self.assertEqual(statuses.count(200),1)
        self.assertEqual(statuses.count(400),1)
        winner=(password,other)[statuses.index(200)]
        self.assertEqual(self.reset(grant,winner)[0],400)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(old_cookie))[0],401)
        self.assertEqual(self.save("FabMode",old_cookie,old_csrf,self.save_payload(self.current(other_cookie,"OliMode")))[0],401)
        self.assertEqual(self.current(other_cookie,"OliMode")["revision"],1)
        self.assertEqual(self.login("FabMode",self.fab_password)[0],401)
        self.authenticate("FabMode",winner)
        with server._connect() as db:
            credential=db.execute("SELECT * FROM editor_profile_credentials WHERE profile_name='FabMode'").fetchone()
            self.assertEqual(credential["generation"],2)
            self.assertEqual(len(credential["salt"]),32)
            self.assertEqual(len(credential["verifier"]),32)
            self.assertNotIn(winner,str(tuple(credential)))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_reset_grants").fetchone()[0],0)

    def test_reset_between_session_check_and_save_commit_refuses(self):
        cookie,csrf=self.authenticate()
        payload=self.save_payload(self.current(cookie))
        new_password="race-fixture-password-"+"q"*30
        grant=self.issue("FabMode")
        original=server.ApiHandler._editor_closed_json
        fixture=self
        fired=[]
        def reset_during_parse(handler,maximum):
            result=original(handler,maximum)
            if handler.path.endswith("/save") and not fired:
                fired.append(True)
                fixture.assertEqual(fixture.reset(grant,new_password)[0],200)
            return result
        with patch.object(server.ApiHandler,"_editor_closed_json",reset_during_parse):
            self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],401)
        self.assertEqual(len(fired),1)
        fresh,_=self.authenticate("FabMode",new_password)
        self.assertEqual(self.current(fresh)["revision"],1)

    def test_private_dispatch_closed_ops_and_shared_admin_save_receipt(self):
        dispatch=server.ProfileAdminSocket.dispatch
        self.assertEqual(dispatch({"op":"list","extra":"x"}),{"ok":False,"error":"invalid_request"})
        self.assertEqual(dispatch({"op":"sql","query":"profiles"}),{"ok":False,"error":"invalid_request"})
        entries=dispatch({"op":"list"})["data"]["profiles"]
        self.assertEqual(set(e["name"] for e in entries),set(server.PROFILE_CFG_FILES))
        self.assertTrue(all(set(e)=={"name","passwordConfigured","resetPending"} for e in entries))
        current=dispatch({"op":"get","profileName":"FabMode"})["data"]
        payload=self.save_payload(current)
        request={"op":"save","profileName":"FabMode",**payload}
        saved=dispatch(request)
        self.assertTrue(saved["ok"])
        self.assertEqual(set(saved["data"]),{"profileName","requestId","expectedRevision","baseDigest","revision","savedBaseDigest","createdUtc","unchanged"})
        self.assertEqual(saved["data"]["profileName"],"FabMode")
        self.assertEqual(saved["data"]["requestId"],payload["requestId"])
        self.assertEqual(saved["data"]["revision"],2)
        self.assertEqual(dispatch(request),saved)
        self.assertEqual(dispatch({**request,"profileName":"OliMode"})["error"],"already_used")
        self.assertEqual(dispatch({**request,"requestId":self.request_id()})["error"],"revision_conflict")
        current=dispatch({"op":"get","profileName":"FabMode"})["data"]
        self.assertEqual(current["revision"],2)
        malformed={"op":"save","profileName":"FabMode",**self.save_payload(current)}
        malformed["cfg"]="malformed"
        self.assertEqual(dispatch(malformed)["error"],"invalid_request")

    def test_exact_private_client_parser_against_backend_writer(self):
        import importlib.util
        from pathlib import Path
        import sys
        module_path=Path(__file__).resolve().parent/"home-remote"/"dashboard.py"
        spec=importlib.util.spec_from_file_location("profile_admin_review_dashboard",module_path)
        dashboard=importlib.util.module_from_spec(spec)
        sys.modules[spec.name]=dashboard
        try:
            spec.loader.exec_module(dashboard)
            client=dashboard.ProfileAdmin(self.origin,21001,call=server.ProfileAdminSocket.dispatch)
            self.assertEqual(len(client.request("list")["profiles"]),len(server.PROFILE_CFG_FILES))
            current=client.request("get",profileName="FabMode")
            request={"profileName":"FabMode",**self.save_payload(current)}
            receipt=client.request("save",**request)
            self.assertEqual(receipt["revision"],2)
            self.assertEqual(client.request("save",**request),receipt)
            with self.assertRaises(ValueError):
                client.request("save",**{**request,"profileName":"OliMode"})
            grant=client.request("issue-reset",profileName="FabMode",requestId=self.request_id())
            self.assertTrue(grant["resetUrl"].startswith(self.origin+"/profile-reset#"))
            self.assertTrue(client.request("cancel-reset",profileName="FabMode",requestId=self.request_id())["revoked"])
        finally:
            sys.modules.pop(spec.name,None)

    def test_reset_rotation_expiry_cancel_and_malformed_requests(self):
        first=self.issue("FabMode")
        second=self.issue("FabMode")
        self.assertEqual(self.reset(first,self.fab_password)[0],400)
        self.assertEqual(self.reset(second,self.fab_password,headers=self.headers())[0],400)
        self.assertEqual(self.reset(second,"short")[0],400)
        with server._connect() as db: db.execute("UPDATE editor_reset_grants SET expires_at=?",(time.time()-1,))
        self.assertEqual(self.reset(second,self.fab_password)[0],400)
        third=self.issue("FabMode")
        rid=self.request_id()
        result=server.ApiHandler.editor_admin_reset("cancel-reset","FabMode",rid)
        self.assertTrue(result["ok"])
        self.assertTrue(server.ApiHandler.editor_admin_reset("cancel-reset","FabMode",rid)["ok"])
        self.assertFalse(server.ApiHandler.editor_admin_reset("cancel-reset","OliMode",rid)["ok"])
        self.assertEqual(self.reset(third,self.fab_password)[0],400)
        self.assertEqual(self.current(self.authenticate()[0])["revision"],1)

    def test_bounded_password_kdf_unknown_dummy_and_fixed_buckets(self):
        original=server.ApiHandler._editor_password_hash
        salts=[]
        def observed(password,salt):
            salts.append(salt)
            return original(password,salt)
        with patch.object(server.ApiHandler,"_editor_password_hash",staticmethod(observed)), patch.object(server,"EDITOR_PASSWORD_PROFILE_LIMIT",2):
            self.assertEqual(self.login("made-up-A",self.fab_password)[0],401)
            self.assertEqual(self.login("made-up-B",self.fab_password)[0],401)
            self.assertEqual(self.login("made-up-C",self.fab_password)[0],429)
            self.assertEqual(salts,[server.EDITOR_PASSWORD_DUMMY_SALT]*2)
            self.assertEqual(self.login("FabMode","wrong-"+"z"*30)[0],401)
            self.assertEqual(self.login("FabMode",self.fab_password)[0],200)
            self.assertEqual(self.login("FabMode",self.fab_password)[0],429)
            self.assertEqual(len(salts),4)
            self.assertFalse(any(salt==server.EDITOR_PASSWORD_DUMMY_SALT for salt in salts[2:]))
        with server._connect() as db:
            buckets={r[0] for r in db.execute("SELECT bucket FROM editor_password_attempts")}
            self.assertIn("login-unknown",buckets)
            self.assertNotIn("login-made-up-A",buckets)
            db.execute("DELETE FROM editor_password_attempts WHERE bucket LIKE 'login-%'")
        acquired=0
        try:
            for _ in range(2):
                self.assertTrue(server.EDITOR_PASSWORD_KDF_SLOTS.acquire(timeout=2))
                acquired+=1
            with patch.object(server.ApiHandler,"_editor_password_hash",side_effect=AssertionError("must not KDF")):
                self.assertEqual(self.login("FabMode",self.fab_password)[0],429)
        finally:
            for _ in range(acquired):
                server.EDITOR_PASSWORD_KDF_SLOTS.release()
        self.assertEqual(self.login("FabMode",self.fab_password)[0],200)

    def test_global_kdf_quota_and_password_duplicate_json(self):
        with patch.object(server,"EDITOR_PASSWORD_GLOBAL_LIMIT",3):
            with ThreadPoolExecutor(max_workers=6) as pool:
                results=list(pool.map(lambda i:self.login("unknown-"+str(i),self.fab_password)[0],range(8)))
            # KDF slots may refuse concurrent arrivals before quota consumption.
            self.assertTrue(1 <= results.count(401) <= 3)
            self.assertTrue(all(status in (401,429) for status in results))
            for i in range(3-results.count(401)):
                self.assertEqual(self.login("unknown-fill-"+str(i),self.fab_password)[0],401)
            self.assertEqual(self.login("unknown-final",self.fab_password)[0],429)
        bad=b'{"profileName":"FabMode","profileName":"OliMode","password":"fixture-fake-password-fake"}'
        self.assertEqual(self.request("/v1/editor/session",method="POST",headers=self.headers(),body=bad)[0],400)
        self.assertEqual(self.login("FabMode","z"*257)[0],401)

    def test_rejected_audit_bounds_and_owner_save(self):
        cookie,csrf=self.authenticate()
        payload=self.save_payload(self.current(cookie))
        def reject(kind):
            if kind=="origin":return self.request("/v1/editor/session",method="POST",headers={**self.headers(),"Origin":"https://evil.invalid"},body=b"{}")[0]
            if kind=="cookie":return self.request("/v1/editor/profiles/FabMode",headers=self.headers("CafeLauncherEditorSession="+"z"*43))[0]
            return self.save("FabMode",cookie,"x"*43,payload)[0]
        with patch.object(server,"EDITOR_REJECTED_AUDIT_WINDOW_LIMIT",6),patch.object(server,"EDITOR_REJECTED_AUDIT_RETAIN_LIMIT",8):
            for kind,status in (("origin",403),("cookie",401),("csrf",403)):self.assertEqual(reject(kind),status)
            kinds=["origin","cookie","csrf"]*8
            with ThreadPoolExecutor(max_workers=8) as pool:
                results=list(pool.map(reject,kinds))
                self.assertTrue(all(got in (expected,429) for got,expected in zip(results,[403,401,403]*8)))
            with server._connect() as db:
                self.assertEqual(db.execute("SELECT written FROM editor_rejected_audit_budget").fetchone()[0],6)
                rows=db.execute("SELECT detail_code,subject_hash,profile_name FROM editor_audit_events WHERE outcome='rejected'").fetchall()
                self.assertEqual(len(rows),6)
                self.assertTrue({"origin_or_fetch_metadata","expired_or_unknown","csrf"}<={r["detail_code"] for r in rows})
                self.assertTrue(all(r["subject_hash"] is None and r["profile_name"] is None for r in rows))
                accepted=db.execute("SELECT COUNT(*) FROM editor_audit_events WHERE outcome='accepted'").fetchone()[0]
            self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
            with server._connect() as db:db.execute("UPDATE editor_rejected_audit_budget SET window_started=?",(time.time()-server.EDITOR_REJECTED_AUDIT_WINDOW_SECONDS-1,))
            for kind in kinds:self.assertIn(reject(kind),(401,403))
            with server._connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_audit_events WHERE outcome='rejected'").fetchone()[0],8)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_audit_events WHERE outcome='accepted'").fetchone()[0],accepted+1)

    def test_retention_report_aggregate_read_only(self):
        from tools.editor_retention_report import report
        cookie,csrf=self.authenticate();payload=self.save_payload(self.current(cookie))
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
        with server._connect() as db:
            db.execute("UPDATE editor_receipts SET expires_at=?",(time.time()-1,))
            db.execute("DELETE FROM editor_sessions")
            before=db.execute("SELECT COUNT(*) FROM editor_receipts").fetchone()[0]
        result=report(server._db_path())
        self.assertFalse(result["deletionPerformed"]);self.assertEqual(result["saveReceipts"]["expiredRows"],1)
        self.assertEqual(result["saveReceipts"]["expiredPlayerRowsWithoutSession"],1)
        self.assertNotIn(cookie,json.dumps(result));self.assertNotIn("FabMode",json.dumps(result))
        with server._connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_receipts").fetchone()[0],before)

    def test_player_cfg_opaque_admin_explicit_replacement(self):
        cookie,csrf=self.authenticate()
        current=self.current(cookie)
        payload=self.save_payload(current)
        altered={**payload,"cfg":current["cfg"]+"// fixture only\n"}
        status,_,body=self.save("FabMode",cookie,csrf,altered)
        self.assertEqual(status,422);self.assertEqual(json.loads(body)["error"],"editor_cfg_opaque")
        self.assertEqual(self.current(cookie),current)
        with server._connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM editor_receipts").fetchone()[0],0)
        admin=server.ApiHandler.editor_admin_save("FabMode",altered)
        self.assertTrue(admin["ok"])
        after=self.current(cookie);self.assertEqual(after["cfg"],altered["cfg"])
        stale=self.save("FabMode",cookie,csrf,payload)
        self.assertEqual(stale[0],409)
        self.assertEqual(self.save("FabMode",cookie,csrf,self.save_payload(after))[0],200)

    def test_typed_viewmodel_save_preserves_opaque_cfg_and_revision_guards(self):
        cookie,csrf=self.authenticate()
        current=self.current(cookie)
        patch={"viewmodel":{"viewmodel_fov":{"kind":"set","value":"68"},
                            "viewmodel_presetpos":{"kind":"set","value":"0"}}}
        payload={**self.save_payload(current),"cfgEdits":patch}
        self.assertEqual(self.save("OliMode",cookie,csrf,payload)[0],403)
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"cfg":current["cfg"]+"// unsafe"})[0],422)
        self.assertEqual(self.current(cookie),current)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
        after=self.current(cookie)
        self.assertEqual(after["revision"],current["revision"]+1)
        self.assertEqual(after["cfg"],current["cfg"]+'viewmodel_fov "68"\nviewmodel_presetpos "0"\n')
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[1]["Idempotent-Replay"],"true")
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"requestId":self.request_id()})[0],409)
        malformed={**self.save_payload(after),"cfgEdits":{"viewmodel":{"viewmodel_fov":{"kind":"set","value":"68;exec malicious"},"viewmodel_presetpos":{"kind":"set","value":"0"}}}}
        self.assertEqual(self.save("FabMode",cookie,csrf,malformed)[0],422)
        self.assertEqual(self.current(cookie),after)

    def test_crosshair_decoder_matches_existing_native_parity_browser(self):
        import random
        import subprocess
        from validation import decode_editor_crosshair
        alphabet="ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789"
        def encode(data, legacy):
            value=int.from_bytes(data,"big");digits=[]
            for _ in range(25 if legacy else 44):
                value,index=divmod(value,57);digits.append(alphabet[index])
            if value: raise AssertionError("fixture overflow")
            text="".join(digits)
            return "CSGO-"+"-".join(text[i:i+5] for i in range(0,25,5)) if legacy else "CS"+text
        codes=[];rng=random.Random(933)
        for legacy,version in ((True,1),(True,3),(True,4),(False,1)):
            for _ in range(16):
                b=bytearray(rng.randrange(256) for i in range(18 if legacy else 32));b[1]=version
                if not legacy and b[2]==b[3]==0:b[2]=1
                b[0]=sum(b[1:])&255
                codes.append(encode(b,legacy))
        codes.extend(["CSvbPubOq37zTGqtsPTP5QTrp5CB4xFXiKRLfzJsm49ZRe", "CShaXdKBo9S7q5HVUqoW2JvcJodRzmSaGBFN7TTUr6OVPH"])
        # Browser decoder already has a native source parity fixture. Compare the
        # server's independent closed result over all supported formats.
        script='import {decodeCrosshairReview} from "./web/editor-local-previews/browser_crosshair_preview_review.mjs"; let input=""; for await(const x of process.stdin)input+=x; console.log(JSON.stringify(JSON.parse(input).map(c=>decodeCrosshairReview(c).Values)));'
        result=subprocess.run(["node","--input-type=module","-e",script],input=json.dumps(codes),capture_output=True,text=True,check=True)
        self.assertEqual([decode_editor_crosshair(c) for c in codes],json.loads(result.stdout))
        for code in ("CS"+"A"*44,"CS"+"9"*44,"CS"+"I"*44,"CSGO-AAAAA-AAAAA-AAAAA-AAAAA-AAAAA",codes[0]+";exec x",None):
            with self.assertRaises(ValueError):decode_editor_crosshair(code)
        for legacy,version in ((True,2),(False,2),(False,1)):
            b=bytearray(18 if legacy else 32);b[1]=version;b[0]=sum(b[1:])&255
            with self.assertRaises(ValueError):decode_editor_crosshair(encode(b,legacy))

    def test_crosshair_exact_save_scope_and_legacy_retirement(self):
        from validation import apply_editor_cfg_edits, decode_editor_crosshair
        valid="CSvbPubOq37zTGqtsPTP5QTrp5CB4xFXiKRLfzJsm49ZRe"
        patch={"crosshair":{"shareCode":valid}}
        cfg='sensitivity "1.25"\r\n// opaque untouched\r\ncl_crosshairgap "5"\r\ncl_crosshaircolor 2\r\nbind "MOUSE4" "other"\n'
        result=apply_editor_cfg_edits(cfg,patch)
        self.assertTrue(result.startswith(cfg.replace('cl_crosshairgap "5"\r\ncl_crosshaircolor 2\r\n','')))
        for key,value in decode_editor_crosshair(valid).items():
            self.assertIn(key+' "'+value+'"\r\n',result)
        for suffix in ('cl_crosshairgap 3\n','alias bad "cl_crosshaircolor_r 100"\n', 'cl_crosshair_length 2;echo hi\n','cl_crosshair_length 2 //comment\u2029cl_crosshair_length 3\n'):
            with self.assertRaises(ValueError):apply_editor_cfg_edits(cfg+suffix,patch)
        cookie,csrf=self.authenticate();current=self.current(cookie)
        payload={**self.save_payload(current),"cfgEdits":patch}
        self.assertEqual(self.save("OliMode",cookie,csrf,payload)[0],403)
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"cfg":current["cfg"]+"// unsafe"})[0],422)
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"cfgEdits":{"crosshair":{"shareCode":valid,"arbitrary":"exec"}}})[0],422)
        self.assertEqual(self.current(cookie),current)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
        after=self.current(cookie);self.assertEqual(after["cfg"],apply_editor_cfg_edits(current["cfg"],patch))
        self.assertEqual(after["revision"],current["revision"]+1)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[1]["Idempotent-Replay"],"true")
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"requestId":self.request_id()})[0],409)
        with server._connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0],0)

    def test_hand_switch_scoped_exact_existing_bind_and_collision_refusal(self):
        from validation import apply_editor_cfg_edits
        patch={"handSwitch":{"key":"V","action":"switchhands"}}
        cfg='sensitivity "1.25"\r\nbind "MOUSE4" "+voicerecord"\r\nbind "K" "other;safe"\n'
        new=apply_editor_cfg_edits(cfg,patch,voice_keys=("MOUSE4","MOUSE4"))
        self.assertEqual(new,cfg+'bind "V" "switchhands"\r\n')
        self.assertEqual(apply_editor_cfg_edits(new,patch,voice_keys=("MOUSE4","MOUSE4")),new)
        for bad in ('bind "v" "+voicerecord"\n','bind V jump\n','unbind V\n','bind V "switchhands"\nbind v switchhands\n','alias x "bind V switchhands"\n','bind K "bind V switchhands"\n','unbindall\n','bindtoggle V convar\n','binddefaults\n','exec custom\n','execifexists custom\n','alias switchhands "echo other"\n','alias x "other"\n','bind "\\V" "+attack"\n','bind "V " "+attack"\n','echo x; bind V switchhands\n','bind V switchhands //comment\u2028bind V +attack\n'):
            with self.assertRaises(ValueError):apply_editor_cfg_edits(cfg+bad,patch,voice_keys=("", ""))
        for edit in ({"key":"v","action":"switchhands"},{"key":"V","action":"exec"},{"key":"V;X","action":"switchhands"},{"key":"V","action":"switchhands","other":1}):
            with self.assertRaises(ValueError):apply_editor_cfg_edits(cfg,{"handSwitch":edit},voice_keys=("", ""))
        for context in (("V",""),("","V"),None):
            with self.assertRaises(ValueError):apply_editor_cfg_edits(cfg,patch,voice_keys=context)
        cookie,csrf=self.authenticate();current=self.current(cookie)
        payload={**self.save_payload(current),"cfgEdits":patch}
        self.assertEqual(self.save("OliMode",cookie,csrf,payload)[0],403)
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"profile":{**payload["profile"],"VoicePushToTalkKey":"V"}})[0],422)
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"cfg":current["cfg"]+'bind V jump\n'})[0],422)
        self.assertEqual(self.current(cookie),current)
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
        after=self.current(cookie);self.assertEqual(after["cfg"],current["cfg"]+'bind "V" "switchhands"\n')
        self.assertEqual(self.save("FabMode",cookie,csrf,payload)[1]["Idempotent-Replay"],"true")
        self.assertEqual(self.save("FabMode",cookie,csrf,{**payload,"requestId":self.request_id()})[0],409)
        with server._connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0],0)

    def test_viewmodel_typed_exact_line_preservation_and_refusal(self):
        from validation import apply_editor_viewmodel_edits
        custom={"viewmodel":{"viewmodel_fov":{"kind":"set","value":"67.5"},"viewmodel_presetpos":{"kind":"set","value":"0"}}}
        cfg='// untouched\r\nsensitivity "1.25"\r\n  VIEWMODEL_FOV 60  // kept\r\nbind "K" "other"\n'
        self.assertEqual(apply_editor_viewmodel_edits(cfg,custom),
                         cfg.replace("60  // kept",'"67.5"  // kept')+'viewmodel_presetpos "0"\r\n')
        for ambiguous in ('viewmodel_fov 60\nviewmodel_fov 61\n','alias test "viewmodel_fov 60"\n','viewmodel_fov 60; echo hi\n'):
            with self.assertRaises(ValueError):apply_editor_viewmodel_edits(cfg+ambiguous,custom)
        for separator in ("\u0085", "\u2028", "\u2029", "\v", "\f", "\x1c", "\x1d", "\x1e", "\r"):
            hidden = 'sensitivity "1.25"\nviewmodel_fov 60 //comment' + separator + 'viewmodel_fov 67\n'
            with self.assertRaises(ValueError):apply_editor_viewmodel_edits(hidden,custom)
        with self.assertRaises(ValueError):apply_editor_viewmodel_edits('sensitivity "1.25"\nviewmodel_fov 60\r',custom)
        for opaque in ('alias test "open\nviewmodel_fov 60\n"\n', '/* begin\nviewmodel_fov 60\n*/\n', 'echo continued\\\nviewmodel_fov 60\n'):
            with self.assertRaises(ValueError):apply_editor_viewmodel_edits(cfg+opaque,custom)
        with self.assertRaises(ValueError):apply_editor_viewmodel_edits(cfg,{"viewmodel":{"viewmodel_fov":{"kind":"set","value":"69"},"viewmodel_presetpos":{"kind":"set","value":"0"}}})
        with self.assertRaises(ValueError):apply_editor_viewmodel_edits(cfg,{"viewmodel":{"viewmodel_fov":{"kind":"restore-default"}}})
        with self.assertRaises(ValueError):apply_editor_viewmodel_edits(cfg,{"viewmodel":{"bind":{"kind":"set","value":"switchhands"}}})
        reset={"viewmodel":{"viewmodel_presetpos":{"kind":"set","value":"2"},**{k:{"kind":"restore-default"} for k in ("viewmodel_fov","viewmodel_offset_x","viewmodel_offset_y","viewmodel_offset_z")}}}
        self.assertEqual(apply_editor_viewmodel_edits(cfg,reset),cfg.replace("  VIEWMODEL_FOV 60  // kept\r\n","")+'viewmodel_presetpos "2"\r\n')

    def test_authenticated_profile_quota_and_exact_replay(self):
        cookie,csrf=self.authenticate();other,other_csrf=self.authenticate("OliMode")
        current=self.current(cookie);payload=self.save_payload(current)
        with patch.object(server,"EDITOR_PROFILE_SAVE_LIMIT",2):
            self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
            self.assertEqual(self.save("FabMode",cookie,csrf,payload)[0],200)
            status,_,body=self.save("FabMode",cookie,csrf,payload)
            self.assertEqual(status,429);self.assertEqual(json.loads(body)["error"],"editor_profile_rate_limited")
            self.assertEqual(self.save("OliMode",other,other_csrf,self.save_payload(self.current(other,"OliMode")))[0],200)
            # Window reopens. The exact original receipt still replays, not a second write.
            with self.httpd._editor_profile_lock:self.httpd._editor_profile_windows[("FabMode","save")]=(time.monotonic()-61,2)
            self.assertEqual(self.save("FabMode",cookie,csrf,payload)[1]["Idempotent-Replay"],"true")
        with patch.object(server,"EDITOR_PROFILE_READ_LIMIT",2):
            self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],200)
            self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],429)
            self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers("CafeLauncherEditorSession="+"z"*43))[0],401)
            self.assertEqual(self.request("/v1/editor/profiles/Unknown",headers=self.headers(cookie))[0],403)
        self.assertEqual(set(self.httpd._editor_profile_windows),{(name,k) for name in server.PROFILE_CFG_FILES for k in ("read","save")})
        self.assertEqual(self.request("/v1/editor/logout",method="POST",headers=self.headers(cookie,csrf),body=b"{}")[0],200)

    def test_editor_slow_body_deadline_and_route_slots(self):
        cookie,csrf=self.authenticate()
        port=self.httpd.server_address[1]
        def partial(path, headers):
            c=http.client.HTTPConnection("127.0.0.1",port,timeout=3)
            method="POST" if path.endswith("session") else "PUT"
            c.putrequest(method,path,skip_host=True)
            for k,v in headers.items():c.putheader(k,v)
            c.putheader("Content-Type","application/json");c.putheader("Content-Length","30")
            c.endheaders(b"{")
            return c
        def wait_slots(n):
            end=time.monotonic()+1
            while time.monotonic()<end:
                if self.httpd._editor_slots._value==n:return
                time.sleep(.01)
            self.fail("editor route slots not acquired")
        children=[]
        with patch.object(server,"EDITOR_BODY_DEADLINE_SECONDS",.8):
            try:
                for _ in range(2):children.append(partial("/v1/editor/session",self.headers()))
                wait_slots(2)
                self.assertEqual(self.login("OliMode",self.oli_password)[0],429)
                self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],200)
                for _ in range(2):children.append(partial("/v1/editor/profiles/FabMode/save",self.headers(cookie,csrf)))
                wait_slots(0)
                self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],429)
                self.assertEqual(self.request("/v1/actions/session",headers=self.headers())[0],200)
                self.assertTrue(server.ApiHandler.editor_admin_get("FabMode")["ok"])
                began=time.monotonic()
                # Each trickled byte arrives before the old idle timeout; the
                # absolute route deadline still closes each incomplete request.
                for _ in range(4):
                    time.sleep(.12)
                    for c in children:
                        try:c.send(b" ")
                        except OSError:pass
                for c in children:
                    response=c.getresponse();self.assertEqual(response.status,408);response.read()
                self.assertLess(time.monotonic()-began,2)
            finally:
                for c in children:c.close()
        wait_slots(4)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode",headers=self.headers(cookie))[0],200)

    def test_access_log_redacts_editor_and_reset_path_aliases(self):
        canary="FIXTURE-SECRET-PATH-CANARY"
        paths=("/v1//editor/profiles/"+canary,
               "/v1///%65ditor/profiles/"+canary,
               "/%65ditor//"+canary,
               "/profile-reset///"+canary,
               "/%70rofile-reset//"+canary,
               "/profile-reset?grant="+canary,
               "/profile-reset/reset.js?grant="+canary)
        with patch.object(server,"print",create=True) as emitted:
            for path in paths:
                self.assertIn(self.request(path,headers=self.headers())[0],(401,404))
            for method in ("POST","PUT"):
                self.assertIn(self.request("/v1///editor/"+canary,method=method,headers=self.headers(),body=b"{}")[0],(401,404))
        lines=[str(call.args[0]) for call in emitted.call_args_list if call.args]
        self.assertEqual(len(lines),len(paths)+2)
        self.assertTrue(all("/[request]" in line and canary not in line for line in lines))
        self.assertTrue(any("/profile-reset/[request]" in line for line in lines))
        self.assertTrue(any("/editor/[request]" in line for line in lines))

    def test_duplicate_headers_and_cookie_names(self):
        cookie,csrf=self.authenticate()
        payload=json.dumps(self.save_payload(self.current(cookie))).encode()
        def duplicate(name,value,method,path,body=None):
            conn=http.client.HTTPConnection("127.0.0.1",self.httpd.server_address[1],timeout=5)
            try:
                conn.putrequest(method,path,skip_host=True)
                for header,val in self.headers(cookie,csrf).items():conn.putheader(header,val)
                conn.putheader(name,value)
                if body is not None:
                    conn.putheader("Content-Length",str(len(body)));conn.putheader("Content-Type","application/json")
                conn.endheaders(body)
                response=conn.getresponse();status=response.status;response.read();return status
            finally:conn.close()
        self.assertEqual(duplicate("Cookie",cookie,"GET","/v1/editor/profiles/FabMode"),403)
        self.assertEqual(duplicate("X-Cafe-Editor-CSRF",csrf,"PUT","/v1/editor/profiles/FabMode/save",payload),403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/save",method="PUT",headers=self.headers(cookie+"; "+cookie,csrf),body=payload)[0],403)
        self.assertEqual(self.request("/v1/editor/profiles/FabMode/save",method="PUT",headers=self.headers(cookie,csrf),body=payload)[0],200)

if __name__ == "__main__":
    unittest.main()
