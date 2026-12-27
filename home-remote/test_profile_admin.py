"""Disposable HTTP route + typed private bridge tests; no real socket or Tailscale."""
import http.client
import json
import re
import threading
import unittest
from datetime import datetime, timezone, timedelta
import os
import socket
import tempfile
from pathlib import Path
from unittest.mock import patch
from http.server import HTTPServer
from urllib.parse import urlencode, parse_qs as std_parse_qs
from dashboard import Handler, ProfileAdmin, profile_admin_json, profile_admin_digest, PROFILE_ADMIN_GRAPHICS_ENUMS
from validation import normalize_profile, normalize_graphics

ORIGIN = "https://owner.test.ts.net:9443"
PUBLIC = "https://public.test.ts.net:10000"
PROFILE = "FabMode"
PROFILE_OBJ = normalize_profile(PROFILE, {"SchemaVersion":1,"ProfileName":PROFILE})
GRAPHICS_OBJ = normalize_graphics(PROFILE, {"SchemaVersion":1,"ProfileName":PROFILE,"Settings":{k:vals[0] for k,vals in PROFILE_ADMIN_GRAPHICS_ENUMS.items()}},PROFILE_OBJ)
CFG="sensitivity 1.2\n// original\n// </textarea><script>evil</script>\n"
DIGEST=profile_admin_digest(PROFILE_OBJ,GRAPHICS_OBJ,CFG)
CREATED="2026-12-27T00:00:00Z"
RESET = PUBLIC + "/profile-reset#" + "b" * 43

class PrivateProfileAdminTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.now = 10
        self.server = HTTPServer(("127.0.0.1",0),Handler)
        self.server.owner = "owner@test"
        self.server.origin = ORIGIN
        self.server.verify_starter_serve = lambda *_: True
        self.admin = ProfileAdmin(PUBLIC, 1001, clock=lambda:self.now, call=self.rpc)
        self.server.profile_admin = self.admin
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def rpc(self, request):
        self.calls.append(request)
        op = request["op"]
        if op == "list":
            data = {"profiles":[{"name":PROFILE,"passwordConfigured":True,"resetPending":False}]}
        elif op == "get":
            data = {"profile":PROFILE_OBJ,"graphics":GRAPHICS_OBJ,"cfg":CFG,
                    "revision":3,"baseDigest":DIGEST,"createdUtc":CREATED}
        elif op == "save":
            data = {"profileName":PROFILE,"requestId":request["requestId"],"expectedRevision":request["expectedRevision"],"baseDigest":request["baseDigest"],"revision":4,"savedBaseDigest":"f"*64,"createdUtc":CREATED,"unchanged":False}
        elif op == "issue-reset":
            data = {"profileName":PROFILE,"requestId":request["requestId"],"resetUrl":RESET,"expiresUtc":(datetime.now(timezone.utc)+timedelta(seconds=900)).isoformat()}
        elif op == "cancel-reset":
            data = {"profileName":PROFILE,"requestId":request["requestId"],"revoked":True}
        else:
            raise AssertionError("unexpected RPC")
        return {"ok":True,"data":data}

    def request(self, method="GET", path="/admin/profiles", body=None, *, overrides=None):
        headers={"Host":"owner.test.ts.net:9443","Tailscale-User-Login":"owner@test",
                 "Sec-Fetch-Site":"same-origin","Origin":ORIGIN}
        if body is not None: headers["Content-Type"]="application/x-www-form-urlencoded"
        headers.update(overrides or {})
        conn=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=3)
        try:
            conn.request(method,path,body=urlencode(body) if body is not None else None,headers=headers)
            response=conn.getresponse()
            return response.status,response.read().decode(),response.getheader("Cache-Control")
        finally:
            conn.close()

    def test_default_off_owner_host_topology_and_origin(self):
        self.server.profile_admin=None
        self.assertEqual(self.request()[0],404)
        self.server.profile_admin=self.admin
        for headers in ({"Tailscale-User-Login":"other@test"},{"Host":"public.test.ts.net:10000"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.request(overrides=headers)[0],403)
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",{},overrides={"Origin":PUBLIC})[0],403)
        self.server.verify_starter_serve=lambda *_:False
        self.assertEqual(self.request()[0],403)
        self.assertEqual(self.calls,[])

    def test_profile_list_edit_save_preserves_original_cfg_and_cas(self):
        status, body, cache=self.request()
        self.assertEqual(status,200)
        self.assertEqual(cache,"no-store")
        self.assertIn(PROFILE,body)
        status,body,_=self.request(path="/admin/profiles?profile="+PROFILE)
        self.assertEqual(status,200)
        self.assertNotIn("</textarea><script>evil",body)
        csrf=re.search(r'name="csrf" value="([^"]+)"',body)[1]
        form={"csrf":csrf,"profile":PROFILE,"revision":"3","baseDigest":DIGEST,
              "profileData":json.dumps({"ProfileName":PROFILE}),"graphics":json.dumps({"ProfileName":PROFILE}),
              "cfg":"sensitivity 5\r\n"}
        self.assertEqual(self.request("POST","/admin/profiles/save",form)[0],303)
        save=self.calls[-1]
        self.assertEqual(save["op"],"save")
        self.assertEqual(save["cfg"],CFG)
        self.assertEqual(save["expectedRevision"],3)
        self.assertEqual(save["baseDigest"],DIGEST)
        self.assertRegex(save["requestId"],r"^[A-Za-z0-9_-]{43}$")
        count=len(self.calls)
        self.assertEqual(self.request("POST","/admin/profiles/save",form)[0],400)
        self.assertEqual(len(self.calls),count)

    def test_list_empty_query_python310_and_closed_profile_selector(self):
        # CPython 3.10.22 strict parse_qsl iterates [''] on an empty query
        # and raises ValueError. The list route must not invoke that parser.
        def python310_parse(query, **kwargs):
            if not query and kwargs.get("strict_parsing"):
                raise ValueError("bad query field: ''")
            return std_parse_qs(query, **kwargs)
        with patch("dashboard.parse_qs", side_effect=python310_parse) as parser:
            self.assertEqual(self.request()[0],200)
            self.assertEqual(self.request(path="/admin/profiles?")[0],200)
            parser.assert_not_called()
            self.assertEqual(self.request(path="/admin/profiles?profile="+PROFILE)[0],200)
            for query in ("profile=", "unexpected=", "profile", "profile=FabMode&profile=FabMode", "profile=%FF"):
                self.assertEqual(self.request(path="/admin/profiles?"+query)[0],503)
            self.assertEqual([call["op"] for call in self.calls],["list","list","get"])

    def test_reset_one_time_csrf_same_operation_only_no_auto_replay(self):
        t=self.admin.csrf(PROFILE,"issue-reset")
        form={"csrf":t,"profile":PROFILE}
        self.assertEqual(self.request("POST","/admin/profiles/cancel-reset",form)[0],400)
        status,body,cache=self.request("POST","/admin/profiles/issue-reset",form)
        self.assertEqual(status,200)
        self.assertEqual(cache,"no-store")
        self.assertIn(RESET,body)
        self.assertNotIn('href="'+RESET,body)
        self.assertEqual(self.calls[-1]["op"],"issue-reset")
        count=len(self.calls)
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form)[0],400)
        self.assertEqual(len(self.calls),count)
        expired=self.admin.csrf(PROFILE,"cancel-reset")
        self.now+=301
        self.assertEqual(self.request("POST","/admin/profiles/cancel-reset",{"csrf":expired,"profile":PROFILE})[0],400)
        self.assertEqual(len(self.calls),count)
        fresh=self.admin.csrf(PROFILE,"cancel-reset")
        self.assertEqual(self.request("POST","/admin/profiles/cancel-reset",{"csrf":fresh,"profile":PROFILE})[0],303)
        self.assertEqual(self.calls[-1]["op"],"cancel-reset")

    def test_transport_unknown_never_replays_and_bad_reset_url_refused(self):
        def fail(req):
            self.calls.append(req)
            raise TimeoutError("sensitive nonpublic detail")
        self.admin.call=fail
        form={"profile":PROFILE,"csrf":self.admin.csrf(PROFILE,"issue-reset")}
        status,body,_=self.request("POST","/admin/profiles/issue-reset",form)
        self.assertEqual(status,400)
        self.assertNotIn("sensitive",body)
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form)[0],400)
        self.assertEqual(len(self.calls),1)
        self.admin.call=lambda req:{"ok":True,"data":{"profileName":PROFILE,"requestId":req["requestId"],"resetUrl":"https://evil.example/profile-reset#"+"b"*43,"expiresUtc":(datetime.now(timezone.utc)+timedelta(seconds=900)).isoformat()}}
        form["csrf"]=self.admin.csrf(PROFILE,"issue-reset")
        status,body,_=self.request("POST","/admin/profiles/issue-reset",form)
        self.assertEqual(status,400)
        self.assertNotIn("evil.example",body)

    def test_closed_get_bundle_and_receipts_refuse_extras_or_mismatch(self):
        base=self.rpc
        for mutate in (
            lambda d: d.update(secret="SENTINEL-CREDENTIAL"),
            lambda d: d["profile"].update(UnknownSetting="SENTINEL-CREDENTIAL"),
            lambda d: d["graphics"]["Settings"].update(UnknownSetting="SENTINEL-CREDENTIAL"),
            lambda d: d.update(baseDigest="f"*64),
        ):
            def bad(req):
                import copy
                result=copy.deepcopy(base(req))
                if req["op"]=="get": mutate(result["data"])
                return result
            self.admin.call=bad
            status,body,_=self.request(path="/admin/profiles?profile="+PROFILE)
            self.assertEqual(status,503)
            self.assertNotIn("SENTINEL-CREDENTIAL",body)
        for op, mutate in (
            ("issue-reset",lambda d:d.update(extra=RESET)),
            ("issue-reset",lambda d:d.update(requestId="c"*43)),
            ("issue-reset",lambda d:d.update(expiresUtc="9999-01-01T00:00:00Z")),
            ("cancel-reset",lambda d:d.update(profileName="ArliMode")),
            ("cancel-reset",lambda d:d.update(extra="SENTINEL-CREDENTIAL")),
        ):
            def bad(req):
                result=base(req); mutate(result["data"]); return result
            self.admin.call=bad
            form={"profile":PROFILE,"csrf":self.admin.csrf(PROFILE,op)}
            status,body,_=self.request("POST","/admin/profiles/"+op,form)
            self.assertEqual(status,400);self.assertNotIn(RESET,body)
            n=len(self.calls)
            self.assertEqual(self.request("POST","/admin/profiles/"+op,form)[0],400)
            self.assertEqual(len(self.calls),n)
        for mutate in (lambda d:d.update(requestId="c"*43),lambda d:d.update(expectedRevision=2),
                       lambda d:d.update(baseDigest="b"*64),lambda d:d.update(revision=5),
                       lambda d:d.update(extra="SENTINEL-CREDENTIAL"),
                       lambda d:d.update(unchanged=True)):
            def bad(req):
                result=base(req)
                if req["op"]=="save": mutate(result["data"])
                return result
            self.admin.call=bad
            form={"csrf":self.admin.csrf(PROFILE,"save"),"profile":PROFILE,"revision":"3","baseDigest":DIGEST,
                  "profileData":json.dumps(PROFILE_OBJ),"graphics":json.dumps(GRAPHICS_OBJ),"cfg":CFG}
            status,body,_=self.request("POST","/admin/profiles/save",form)
            self.assertEqual(status,400);self.assertNotIn("SENTINEL-CREDENTIAL",body)
            n=len(self.calls)
            self.assertEqual(self.request("POST","/admin/profiles/save",form)[0],400)
            self.assertEqual(len(self.calls),n)

    def test_duplicate_json_rejected(self):
        with self.assertRaises(ValueError): profile_admin_json('{"x":1,"x":2}')
        with self.assertRaises(ValueError): profile_admin_json('{"x":NaN}')

class PrivateSocketTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED") and os.getuid() > 0, "Linux non-root peer fixture")
    def test_disposable_real_socket_and_rejected_uid(self):
        with tempfile.TemporaryDirectory() as directory:
            path=str(Path(directory)/"admin.sock")
            try:
                listener = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            except PermissionError:
                self.skipTest("AF_UNIX unavailable in disposable sandbox")
            with listener:
                listener.bind(path)
                os.chmod(path,0o660)
                listener.listen(1)
                received=[]
                def reply():
                    peer,_=listener.accept()
                    with peer:
                        raw=bytearray()
                        while True:
                            chunk=peer.recv(4096)
                            if not chunk: break
                            raw.extend(chunk)
                        received.append(json.loads(bytes(raw)))
                        peer.sendall(b'{"ok":true,"data":{"profiles":[]}}\n')
                t=threading.Thread(target=reply,daemon=True)
                t.start()
                with patch("dashboard.PROFILE_ADMIN_ROOT",directory), patch("dashboard.PROFILE_ADMIN_SOCKET",path):
                    self.assertEqual(ProfileAdmin(PUBLIC,os.getuid()).request("list"),{"profiles":[]})
                    t.join(timeout=1)
                    self.assertEqual(received,[{"op":"list"}])
                    with self.assertRaises(OSError):
                        ProfileAdmin(PUBLIC,os.getuid()+1).request("list")
                    os.chmod(path,0o666)
                    with self.assertRaises(OSError):
                        ProfileAdmin(PUBLIC,os.getuid()).request("list")


if __name__=="__main__":
    unittest.main()
