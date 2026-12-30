import base64
import json
import os
import tempfile
import unittest

from notification_delivery import NotificationStore, validate_endpoint, MAX_ATTEMPTS


PUB = base64.urlsafe_b64encode(b"\x04" + b"x"*64).decode().rstrip("=")
AUTH = base64.urlsafe_b64encode(b"y"*16).decode().rstrip("=")
EP = "https://fcm.googleapis.com/fcm/send/example"


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000000
        self.n = NotificationStore(":memory:", clock=lambda: self.now)
        self.sent = []

    def subscribe(self, suffix="", **prefs):
        return self.n.subscribe(EP+suffix, PUB, AUTH, **prefs)

    def enqueue(self, key="event", kind="action_success", **kwargs):
        return self.n.enqueue(key,kind,"Cafe Remote","Action result",**kwargs)

    def send(self, sub, data):
        self.sent.append((sub,json.loads(data)))
        return 201

    def test_valid_and_invalid_destinations_and_keys(self):
        for url in ("https://web.push.apple.com/test","https://updates.push.services.mozilla.com/test",EP):
            self.assertEqual(validate_endpoint(url),url)
        for url in ("http://fcm.googleapis.com/path","https://127.0.0.1/path",
                    "https://fcm.googleapis.com.evil.test/path","https://user@fcm.googleapis.com/path",
                    "https://fcm.googleapis.com:444/path","https://fcm.googleapis.com/path#secret",
                    "https://fcm.googleapis.com\\@evil.test/path","https://fcm.googleapis.com/path\n",
                    "https://fcm.googleapis.com./path"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_endpoint(url)
        for key in ("x", PUB+"=", "A"*2000):
            with self.assertRaises(ValueError):
                self.n.subscribe(EP,key,AUTH)
        with self.assertRaises(ValueError):
            self.n.subscribe(EP,PUB,"x")
        self.assertIsNotNone(self.subscribe())

    def test_replay_and_no_backfill(self):
        self.assertEqual(self.enqueue(),0)
        sid=self.subscribe()
        self.assertEqual(self.enqueue(),0)
        self.assertEqual(self.enqueue("event2"),1)
        self.assertEqual(self.enqueue("event2"),0)
        self.assertEqual(self.n.run_once(self.send),1)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.enqueue("event2"),0)
        with self.assertRaises(ValueError):
            self.enqueue("event2","action_failure")
        self.assertEqual(self.n.get_subscription(sid)["enabled"],1)

    def test_filters_and_targeted_test(self):
        a=self.subscribe()
        b=self.subscribe("2", mode="action-failures", health=True)
        self.assertEqual(self.enqueue("success"),1)
        self.assertEqual(self.enqueue("fail","action_failure"),2)
        self.assertEqual(self.enqueue("unknown","action_unknown"),2)
        self.assertEqual(self.enqueue("health","health"),1)
        self.assertEqual(self.enqueue("test","test",target_id=b),1)
        with self.assertRaises(ValueError):
            self.enqueue("test2","test")
        with self.assertRaises(ValueError):
            self.enqueue("bad","health",target_id=a)
        self.assertEqual(self.n.run_once(self.send),7)
        self.assertEqual(sum(s[0]["endpoint"]==EP for s in self.sent),3)
        self.assertEqual(sum(s[0]["endpoint"]==EP+"2" for s in self.sent),4)
        self.assertTrue(all("tag" in s[1] and s[1]["url"]=="/?view=activity" for s in self.sent))

    def test_disabled_unsubscribe_preference(self):
        sid=self.subscribe()
        self.enqueue()
        self.assertTrue(self.n.set_enabled(sid,False))
        self.assertEqual(self.n.run_once(self.send),0)
        self.assertEqual(self.enqueue("next"),0)
        self.n.set_enabled(sid,True)
        self.enqueue("next2")
        self.n.set_preferences(sid,"action-failures",False)
        self.assertEqual(self.n.run_once(self.send),0)
        self.assertEqual(self.enqueue("next3","action_failure"),1)
        self.assertTrue(self.n.unsubscribe(sid))
        self.assertEqual(self.n.run_once(self.send),0)
        self.assertIsNone(self.n.get_subscription(sid))
        self.assertFalse(self.n.unsubscribe(sid))

    def test_definitive_retry_and_limit(self):
        self.subscribe()
        self.enqueue()
        calls=[]
        def unavailable(*args):
            calls.append(args)
            return 429
        for _ in range(MAX_ATTEMPTS):
            self.assertEqual(self.n.run_once(unavailable),1)
            self.assertEqual(self.n.run_once(unavailable),0)
            self.now+=300
        self.assertEqual(self.n.run_once(unavailable),0)
        self.assertEqual(len(calls),MAX_ATTEMPTS)

    def test_gone_revokes_and_cancels(self):
        sid=self.subscribe()
        self.enqueue()
        self.enqueue("second")
        self.assertEqual(self.n.run_once(lambda *_:410),1)
        self.assertIsNone(self.n.get_subscription(sid))
        self.assertEqual(self.enqueue("next"),0)

    def test_ambiguous_not_replayed(self):
        self.subscribe()
        self.enqueue()
        def disconnect(*_):
            raise TimeoutError()
        self.assertEqual(self.n.run_once(disconnect),1)
        self.now+=300
        self.assertEqual(self.n.run_once(self.send),0)
        self.enqueue("next")
        self.assertIsNotNone(self.n._claim())
        self.now+=121
        self.assertEqual(self.n.run_once(self.send),0)

    def test_gateway_ambiguity_not_retried(self):
        self.subscribe()
        for status in (502,503,504):
            self.enqueue("gateway-"+str(status))
            self.assertEqual(self.n.run_once(lambda *_:status),1)
            self.now+=301
            self.assertEqual(self.n.run_once(self.send),0)
        with self.assertRaises(ValueError):
            self.subscribe("bad",mode=[])

    def test_stale_expiry(self):
        self.subscribe()
        self.enqueue()
        self.now+=3301
        self.assertEqual(self.n.run_once(self.send),0)

    def test_unsafe_payload_and_url(self):
        self.subscribe()
        with self.assertRaises(ValueError):
            self.enqueue("unsafe","health",url="https://example.test/")
        with self.assertRaises(ValueError):
            self.n.enqueue("unsafe","health","Line\nBreak","Result")
        with self.assertRaises(ValueError):
            self.n.enqueue("unsafe","health","Title","x"*241)

    def test_transport_restricts_session_and_does_not_follow_redirect(self):
        import sys
        import types
        from unittest.mock import patch
        import stat
        import notification_delivery as module
        calls = []
        received = []
        requests = types.ModuleType("requests")
        pywebpush = types.ModuleType("pywebpush")
        class Session:
            trust_env = True
            def __enter__(self):
                return self
            def __exit__(self,*args):
                return False
            def request(self,method,url,**kwargs):
                calls.append((method,url,kwargs,self.trust_env))
                return types.SimpleNamespace(status_code=302)
            def post(self,url,**kwargs):
                return self.request("POST",url,**kwargs)
        class WebPushException(Exception):
            def __init__(self,response):
                self.response=response
        def webpush(**kwargs):
            received.append(kwargs)
            response=kwargs["requests_session"].post(kwargs["subscription_info"]["endpoint"],
                                                      timeout=kwargs["timeout"])
            raise WebPushException(response)
        requests.Session=Session
        pywebpush.webpush=webpush
        pywebpush.WebPushException=WebPushException
        attrs=types.SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_uid=os.getuid(),st_nlink=1)
        public=[(2,1,6,"",("8.8.8.8",443))]
        private=[(2,1,6,"",("127.0.0.1",443))]
        with patch.dict(sys.modules,{"requests":requests,"pywebpush":pywebpush}), \
                patch.object(module.os,"open",return_value=88), \
                patch.object(module.os,"fstat",return_value=attrs), \
                patch.object(module.os,"close"), \
                patch.object(module.socket,"getaddrinfo",return_value=public) as dns:
            sender=module.webpush_sender("/path/to/private/key.pem","mailto:test@example.invalid")
            sub={"endpoint":EP,"keys":{"p256dh":PUB,"auth":AUTH}}
            self.assertEqual(sender(sub,'{}'),302)
            self.assertEqual(len(calls),1)
            self.assertEqual(calls[0][2],{"timeout":(5,8),"allow_redirects":False,
                                          "verify":True,"proxies":{}})
            self.assertFalse(calls[0][3])
            self.assertEqual(received[0]["vapid_claims"],{"sub":"mailto:test@example.invalid"})
            self.assertEqual(received[0]["ttl"],module.PROVIDER_TTL)
            dns.return_value=private
            self.assertIsNone(sender(sub,'{}'))
            self.assertEqual(len(calls),1)
            dns.return_value=public
            self.assertIsNone(sender({"endpoint":"https://127.0.0.1/e","keys":sub["keys"]},'{}'))
            self.assertEqual(len(calls),1)

    @unittest.skipIf(os.environ.get("CAFE_NOTIFICATION_READONLY_TEST")=="1","Filesystem sandbox read-only")
    def test_file_persistence_and_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=os.path.join(tmp,"notifications.sqlite")
            first=NotificationStore(path,clock=lambda:self.now)
            sid=first.subscribe(EP,PUB,AUTH)
            self.assertEqual(first.enqueue("event","action_failure","Cafe Remote","Failed"),1)
            second=NotificationStore(path,clock=lambda:self.now)
            self.assertEqual(first.get_subscription(sid),second.get_subscription(sid))
            self.assertEqual(second.enqueue("event","action_failure","Cafe Remote","Failed"),0)
            self.assertEqual(second.run_once(self.send),1)
            self.assertEqual(first.run_once(self.send),0)
            os.chmod(path,0o644)
            with self.assertRaises(PermissionError):
                NotificationStore(path)


if __name__ == "__main__":
    unittest.main()
