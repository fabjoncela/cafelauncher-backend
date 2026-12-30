"""Optional real-library offline transport regression. No provider calls."""
import base64
import contextlib
import json
import os
import stat
import tempfile
import types
import unittest
from unittest.mock import patch

import notification_delivery as module

try:
    import requests
    import pywebpush
    import py_vapid
    import http_ece
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization
except ImportError:
    requests = None


@unittest.skipUnless(requests is not None, "Optional pinned Web Push dependency not installed")
class RealTransportOfflineTests(unittest.TestCase):
    def test_real_encryption_and_provider_outcomes(self):
        endpoint = "https://fcm.googleapis.com/fcm/send/example"
        text = json.dumps({"title":"Cafe Remote", "body":"Synthetic", "url":"/?view=activity"})
        subscriber = ec.generate_private_key(ec.SECP256R1())
        pubkey = subscriber.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = os.urandom(16)
        enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")
        sub = {"endpoint":endpoint,"keys":{"p256dh":enc(pubkey),"auth":enc(auth)}}
        vapid = py_vapid.Vapid()
        vapid.generate_keys()
        calls = []
        responses = [201,302,410,429,503,None]

        def request(session, method, url, **kwargs):
            self.assertEqual(url,endpoint)
            self.assertEqual(method,"POST")
            self.assertFalse(session.trust_env)
            self.assertFalse(kwargs["allow_redirects"])
            self.assertTrue(kwargs["verify"])
            self.assertEqual(kwargs["timeout"],(5,8))
            self.assertEqual(kwargs["proxies"],{})
            headers = {str(k).lower():v for k,v in kwargs["headers"].items()}
            self.assertEqual(str(headers["ttl"]), str(module.PROVIDER_TTL))
            self.assertEqual(headers["content-encoding"],"aes128gcm")
            self.assertIn("vapid",headers["authorization"].lower())
            cipher = kwargs["data"]
            self.assertIsInstance(cipher,bytes)
            self.assertNotIn(text.encode(),cipher)
            self.assertEqual(http_ece.decrypt(cipher,private_key=subscriber,auth_secret=auth),
                             text.encode())
            calls.append(cipher)
            status = responses.pop(0)
            if status is None:
                raise requests.Timeout("Mock no-network timeout")
            response=requests.Response()
            response.status_code=status
            response.reason="Mock"
            response._content=b""
            response.headers["Location"]="https://127.0.0.1/forbidden"
            return response

        with contextlib.ExitStack() as stack:
            if os.environ.get("CAFE_NOTIFICATION_READONLY_TEST") == "1":
                # Source-only read-only sandbox variant. Crypto/HTTP libraries remain real.
                key_path = "/synthetic/test-key.pem"
                stack.enter_context(patch.object(module.os,"open",return_value=88))
                stack.enter_context(patch.object(module.os,"fstat",return_value=
                    types.SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_uid=os.getuid(),st_nlink=1)))
                stack.enter_context(patch.object(module.os,"close"))
                stack.enter_context(patch.object(pywebpush.os.path,"isfile",return_value=True))
                stack.enter_context(patch.object(pywebpush.Vapid,"from_file",return_value=vapid))
            else:
                tmp=stack.enter_context(tempfile.TemporaryDirectory())
                key_path=os.path.join(tmp,"synthetic.pem")
                vapid.save_key(key_path)
                os.chmod(key_path,0o600)
            stack.enter_context(patch.object(module.socket,"getaddrinfo",return_value=
                [(2,1,6,"",("8.8.8.8",443))]))
            stack.enter_context(patch.object(requests.Session,"request",new=request))
            stack.enter_context(patch.object(requests.Session,"send",side_effect=
                AssertionError("No real network allowed")))
            send=module.webpush_sender(key_path,"mailto:test@example.invalid")
            observed=[send(sub,text) for _ in range(6)]
            self.assertEqual(observed,[201,302,410,429,503,None])
            self.assertEqual(len(calls),6)
            self.assertEqual(len(set(calls)),6)
            self.assertIsNone(send({"endpoint":"https://127.0.0.1/e","keys":sub["keys"]},text))
            self.assertEqual(len(calls),6)


if __name__ == "__main__":
    unittest.main()
