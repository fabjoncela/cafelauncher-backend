"""Dedicated admin route isolation; disposable HTTP only, no production services."""
import http.client
import os
from pathlib import Path
import threading
import unittest
from http.server import HTTPServer
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode

from dashboard import ProfileAdmin, profile_admin_dedicated_origin
from profile_admin_service import DedicatedProfileAdminHandler, configured_admin

HOME = "https://owner.test.ts.net:9443"
ADMIN = "https://owner.test.ts.net:9444"
PUBLIC = "https://public.test.example"


def fixture_env():
    return {
        "CAFE_PROFILE_ADMIN_DEDICATED_ENABLED": "1",
        "CAFE_PROFILE_ADMIN_SERVICE_UID": "21002",
        "CAFE_PROFILE_ADMIN_PEER_UID": "21001",
        "CAFE_PROFILE_ADMIN_HOME_ORIGIN": HOME,
        "CAFE_PROFILE_ADMIN_ORIGIN": ADMIN,
        "CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN": PUBLIC,
        "CAFE_PROFILE_ADMIN_OWNER": "owner@test",
    }


class DedicatedProfileAdminTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.server = HTTPServer(("127.0.0.1",0), DedicatedProfileAdminHandler)
        self.server.owner, self.server.origin, self.server.profile_admin = configured_admin(fixture_env(),21002)
        self.server.profile_admin.call = self.rpc
        self.server.verify_starter_serve = lambda *_: True
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def rpc(self, request):
        self.calls.append(request)
        if request["op"] == "list":
            return {"ok":True,"data":{"profiles":[{"name":"FabMode","passwordConfigured":False,"resetPending":False}]}}
        if request["op"] == "issue-reset":
            return {"ok":True,"data":{"profileName":request["profileName"],"requestId":request["requestId"],
                    "resetUrl":PUBLIC+"/profile-reset#"+"x"*43,
                    "expiresUtc":(datetime.now(timezone.utc)+timedelta(seconds=900)).isoformat()}}
        raise AssertionError("Unexpected fixture operation")

    def request(self, method="GET", path="/admin/profiles", body=None, headers=None):
        hdr={"Host":"owner.test.ts.net:9444","Tailscale-User-Login":"owner@test","Sec-Fetch-Site":"same-origin"}
        if body is not None: hdr.update({"Content-Type":"application/x-www-form-urlencoded","Origin":ADMIN})
        hdr.update(headers or {})
        con=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=4)
        try:
            con.request(method,path,body=urlencode(body) if body is not None else None,headers=hdr)
            r=con.getresponse()
            return r.status,r.read().decode(),r.getheader("Location")
        finally: con.close()

    def test_owner_only_admin_health_and_backlink(self):
        self.assertEqual(self.request(path="/")[0::2],(303,"/admin/profiles"))
        code, body, _=self.request()
        self.assertEqual(code,200)
        self.assertIn('href="'+HOME+'/?view=settings"',body)
        self.assertIn("Private Profile Admin",body)
        self.assertEqual(self.request(path="/healthz")[:2],(200,'{"status":"ok"}'))
        self.assertEqual([x["op"] for x in self.calls],["list","list"])
        for h in ({"Tailscale-User-Login":"other@test"},{"Host":"owner.test.ts.net:9443"},
                  {"Host":"public.test.example"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.request(headers=h)[0],403)
            self.assertEqual(self.request(path="/healthz",headers=h)[0],403)
        self.server.verify_starter_serve=lambda *_:False
        self.assertEqual(self.request()[0],403)
        self.assertEqual(self.request(path="/")[0],403)
        self.assertEqual(len(self.calls),2)

    def test_same_site_home_link_requires_exact_top_level_user_navigation(self):
        nav={"Sec-Fetch-Site":"same-site","Sec-Fetch-Mode":"navigate",
             "Sec-Fetch-Dest":"document","Sec-Fetch-User":"?1","Referer":HOME+"/"}
        self.assertEqual(self.request(headers=nav)[0],200)
        for key,bad in (("Sec-Fetch-Site","cross-site"),("Sec-Fetch-Mode","cors"),
                        ("Sec-Fetch-Dest","empty"),("Sec-Fetch-User",""),
                        ("Referer",HOME+"/private"),("Referer",PUBLIC+"/"),
                        ("Host","owner.test.ts.net:9443"),("Tailscale-User-Login","other@test")):
            self.assertEqual(self.request(headers={**nav,key:bad})[0],403,key)
        for key in ("Sec-Fetch-Mode","Sec-Fetch-Dest","Sec-Fetch-User","Referer"):
            self.assertEqual(self.request(headers={k:v for k,v in nav.items() if k!=key})[0],403,key)
        for path in ("/","/healthz","/admin/profiles?profile=FabMode"):
            self.assertEqual(self.request(path=path,headers=nav)[0],403,path)
        form={"csrf":self.server.profile_admin.csrf("FabMode","issue-reset"),"profile":"FabMode"}
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form,
                                      {**nav,"Origin":ADMIN})[0],403)
        self.assertEqual([x["op"] for x in self.calls],["list"])
        self.server.verify_starter_serve=lambda *_:False
        self.assertEqual(self.request(headers=nav)[0],403)

    def test_no_home_actions_or_public_api_and_csrf(self):
        for path in ("/?view=settings","/status","/jobs","/pair","/v1/actions/session","/v1/editor/session",
                     "/starter-topology","/home-remote.js","/agent/poll","/wake","/admin/profiles/other"):
            self.assertEqual(self.request(path=path)[0],404,path)
            self.assertEqual(self.request("POST",path,{})[0],404,path)
        self.assertEqual(self.calls,[])
        csrf=self.server.profile_admin.csrf("FabMode","issue-reset")
        form={"csrf":csrf,"profile":"FabMode"}
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form,{"Origin":HOME})[0],403)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",{"csrf":"bad","profile":"FabMode"})[0],400)
        self.assertEqual(self.calls,[])
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form)[0],200)
        self.assertEqual(self.request("POST","/admin/profiles/issue-reset",form)[0],400)
        self.assertEqual([x["op"] for x in self.calls],["issue-reset"])

    def test_origin_and_uid_configuration_fail_closed(self):
        self.assertEqual(profile_admin_dedicated_origin(ADMIN,HOME),ADMIN)
        for bad in ("http://owner.test.ts.net:9444","https://other.ts.net:9444",
                    HOME,ADMIN+"/",ADMIN+"?x=1","https://user@owner.test.ts.net:9444",
                    "https://owner.test.ts.net:10000","https://public.test.example:9444"):
            with self.assertRaises(ValueError): profile_admin_dedicated_origin(bad,HOME)
        for key,value in (("CAFE_PROFILE_ADMIN_DEDICATED_ENABLED","0"),("CAFE_PROFILE_ADMIN_PEER_UID","21002"),
                          ("CAFE_PROFILE_ADMIN_PUBLIC_ORIGIN",ADMIN),("CAFE_PROFILE_ADMIN_OWNER","")):
            with self.assertRaises(ValueError): configured_admin({**fixture_env(),key:value},21002)
        with self.assertRaises(ValueError): configured_admin(fixture_env(),0)
        with self.assertRaises(ValueError): configured_admin(fixture_env(),21003)
        unit=(Path(__file__).parent/"cafe-profile-admin.service").read_text()
        for line in ("User=fabjon","Group=fabjon","PrivateUsers=no","PrivateTmp=yes","NoNewPrivileges=yes",
                     "ProtectSystem=strict","ProtectHome=yes"):
            self.assertIn("\n"+line+"\n",unit)
        self.assertNotIn("dashboard.env",unit)


if __name__ == "__main__":
    unittest.main()
