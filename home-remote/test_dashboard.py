import http.client
import json
import re
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from dashboard import ACTIONS, Handler, Remote, send_wake

class StateTests(unittest.TestCase):
    def setUp(self):
        self.wakes = 0
        self.now = 1000.0
        self.service = Remote(":memory:", self.wake, lambda: self.now)
        self.addCleanup(self.service.db.close)

    def wake(self):
        self.wakes += 1

    def pair(self):
        enrollment = self.service.pair()
        self.assertTrue(self.service.authorized(enrollment, enrollment=True))
        token = self.service.enroll()
        self.assertTrue(self.service.authorized(token))
        self.assertFalse(self.service.authorized(enrollment, enrollment=True))
        self.service.poll(True, list(ACTIONS))
        return token

    def test_wake_before_pairing_or_when_ready_is_rejected(self):
        with self.assertRaises(ValueError):
            self.service.mark_wake()
        self.pair()
        with self.assertRaises(ValueError):
            self.service.mark_wake()
        self.now += 16
        self.service.mark_wake()
        self.assertEqual(self.wakes, 1)
        self.assertEqual(self.service.status(), "Waiting for PC check-in")
        with self.assertRaises(ValueError):
            self.service.mark_wake()

    def test_one_claim_and_duplicate_button(self):
        self.pair()
        self.service.queue("open-steam", "a" * 32)
        self.service.queue("open-steam", "a" * 32)
        self.assertEqual(self.service.poll(True, list(ACTIONS))["action"], "open-steam")
        self.assertIsNone(self.service.poll(True, list(ACTIONS)))
        self.service.result("a" * 32, "launch_requested")
        self.service.queue("open-steam", "a" * 32)
        self.assertIsNone(self.service.poll(True, list(ACTIONS)))

    def test_no_command_offline_unknown_or_expired(self):
        token = self.pair()
        with self.assertRaises(ValueError):
            self.service.queue("open-notepad", "a" * 32)
        self.service.queue("detect-pc", "a" * 32)
        self.now += 13
        self.assertIsNone(self.service.poll(True, list(ACTIONS)))
        self.now += 16
        with self.assertRaises(ValueError):
            self.service.queue("detect-pc", "b" * 32)
        self.service.revoke()
        self.assertFalse(self.service.authorized(token))
        self.assertEqual(self.service.status(), "Not paired")

    def test_replacement_pairing_revokes_pending_and_unclaimed_pairing_expires(self):
        before = self.pair()
        self.service.queue("open-cafe", "a" * 32)
        after = self.service.pair()
        self.assertNotEqual(before, after)
        self.assertFalse(self.service.authorized(before))
        self.assertIsNone(self.service.poll(True, list(ACTIONS)))
        unused = self.service.pair()
        self.now += 601
        self.assertFalse(self.service.authorized(unused))

    def test_restart_does_not_replay_preexisting_work(self):
        with tempfile.TemporaryDirectory() as root:
            db = Path(root) / "home.sqlite"
            a = Remote(db, self.wake, lambda: self.now)
            a.pair()
            token = a.enroll()
            a.poll(True, list(ACTIONS))
            a.queue("open-cafe", "a" * 32)
            a.db.close()
            b = Remote(db, self.wake, lambda: self.now)
            try:
                self.assertTrue(b.authorized(token))
                self.assertIsNone(b.poll(True, list(ACTIONS)))
                self.assertEqual(b.db.execute("SELECT state FROM job").fetchone()[0], "interrupted")
            finally:
                b.db.close()

    def test_wol_uses_ethernet_magic_packet_and_fixed_port(self):
        mac = bytes.fromhex("001122334455")
        with patch("dashboard.socket.socket") as factory:
            send_wake(mac, "192.168.1.255")
            factory.return_value.__enter__.return_value.sendto.assert_called_once_with(
                bytes([255]) * 6 + mac * 16, ("192.168.1.255", 9))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        ready = threading.Event()
        def start():
            with HTTPServer(("127.0.0.1", 0), Handler) as server:
                self.server = server
                self.server.origin = "https://home.test.ts.net"
                self.server.owner = "owner@example.test"
                server.remote = Remote(":memory:", lambda: None)
                try:
                    ready.set()
                    server.serve_forever()
                finally:
                    server.remote.db.close()
        worker = threading.Thread(target=start)
        worker.start()
        self.assertTrue(ready.wait(3))
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)

    def http(self, method, route, body=None, headers=None):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            con.request(method, route, body, headers or {})
            res = con.getresponse()
            return res.status, res.read().decode()
        finally:
            con.close()

    def form(self, route, action="", id="a" * 32, valid_origin=True):
        return self.http("POST", route, urlencode({"action": action, "id": id}), {
            "Tailscale-User-Login": self.server.owner,
            "Origin": self.server.origin if valid_origin else "https://outside.test",
            "Content-Type": "application/x-www-form-urlencoded",
        })

    def device(self, route, body, token):
        return self.http("POST", route, json.dumps(body), {
            "Authorization": "Bearer " + token, "Content-Type": "application/json",
        })

    def test_owner_browser_to_agent_and_revocation(self):
        self.assertEqual(self.http("GET", "/")[0], 403)
        self.assertEqual(self.form("/pair", valid_origin=False)[0], 403)
        code, page = self.form("/pair")
        self.assertEqual(code, 200)
        token = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        self.assertEqual(self.form("/pair")[0], 400)
        self.assertEqual(self.form("/action", "detect-pc")[0], 400)
        self.assertEqual(self.device("/device/poll", {"ready": True}, "bad")[0], 401)
        self.assertEqual(self.device("/device/poll", {"ready": True}, token)[0], 401)
        code, body = self.device("/device/enroll", {}, token)
        self.assertEqual(code, 200)
        self.assertEqual(self.device("/device/enroll", {}, token)[0], 401)
        token = json.loads(body)["token"]
        self.assertEqual(self.device("/device/poll", {"ready": True, "allowed": ["detect-pc"]}, token)[0], 200)
        self.assertEqual(self.form("/action", "open-cafe", id="c" * 32)[0], 400)
        self.assertEqual(self.form("/action", "detect-pc")[0], 303)
        _, pending_page = self.http("GET", "/", headers={"Tailscale-User-Login": self.server.owner})
        self.assertIn('http-equiv="refresh" content="1;url=/"', pending_page)
        code, body = self.device("/device/poll", {"ready": True, "allowed": ["detect-pc"]}, token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["job"]["action"], "detect-pc")
        self.assertEqual(self.device("/device/result", {"id": "a" * 32, "result": "detected_steam"}, token)[0], 200)
        self.assertEqual(self.form("/revoke", id="b" * 32)[0], 303)
        self.assertEqual(self.device("/device/poll", {"ready": True}, token)[0], 401)

    def test_cs2_block_is_a_completed_result_with_explanation(self):
        _, page = self.form("/pair")
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        status, body = self.device("/device/enroll", {}, secret)
        self.assertEqual(status, 200)
        token = json.loads(body)["token"]
        device_state = {"ready": True, "allowed": ["open-steam", "detect-pc"]}
        self.assertEqual(self.device("/device/poll", device_state, token)[0], 200)
        self.assertEqual(self.form("/action", "open-steam")[0], 303)
        status, body = self.device("/device/poll", device_state, token)
        self.assertEqual(status, 200)
        job = json.loads(body)["job"]
        self.assertEqual(self.device("/device/result", {
            "id": job["id"], "result": "blocked_cs2",
        }, token)[0], 200)
        _, page = self.http("GET", "/", headers={"Tailscale-User-Login": self.server.owner})
        self.assertIn("Open Steam: blocked while CS2 is running", page)
        _, body = self.device("/device/poll", device_state, token)
        self.assertIsNone(json.loads(body)["job"])
        self.assertEqual(self.form("/action", "detect-pc", id="b" * 32)[0], 303)


    def test_browser_form_referrer_policy_and_origin_gate(self):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            con.request("GET", "/", headers={"Tailscale-User-Login": self.server.owner})
            res = con.getresponse()
            self.assertEqual(res.status, 200)
            self.assertEqual(res.getheader("Referrer-Policy"), "same-origin")
            page = res.read()
            self.assertIn(b'<form method="post" action="/pair">', page)
            self.assertIn(b"Sign in to Windows to use the desktop controls.", page)
        finally:
            con.close()

        body = urlencode({"action": "", "id": "a" * 32})
        headers = {"Tailscale-User-Login": self.server.owner,
                   "Content-Type": "application/x-www-form-urlencoded"}
        for origin in (None, "null", "https://outside.test"):
            with self.subTest(origin=origin):
                candidate = {**headers, "Origin": origin} if origin is not None else headers
                self.assertEqual(self.http("POST", "/pair", body, candidate)[0], 403)
        self.assertEqual(self.http("POST", "/pair", body, {
            "Origin": self.server.origin, "Content-Type": headers["Content-Type"],
        })[0], 403)
        self.assertEqual(self.form("/pair")[0], 200)

    def test_health_requires_owner(self):
        self.assertEqual(self.http("GET", "/healthz")[0], 403)
        code, body = self.http("GET", "/healthz", headers={"Tailscale-User-Login": self.server.owner})
        self.assertEqual((code, json.loads(body)), (200, {"status": "ok"}))

    def test_agent_credential_does_not_grant_browser_power_or_pairing(self):
        _, page = self.form("/pair")
        token = re.search(r"<code>([^<]+)</code>", page)[1]
        self.assertEqual(self.http("POST", "/wake", "action=&id=x", {
            "Authorization": "Bearer " + token, "Origin": self.server.origin,
            "Content-Type": "application/x-www-form-urlencoded",
        })[0], 403)


if __name__ == "__main__":
    unittest.main()
