"""Disposable, end-to-end Home job → outbox acceptance (no outbound traffic)."""
from base64 import urlsafe_b64encode
import http.client
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import time
from urllib.parse import urlencode
import unittest

from dashboard import Handler, Remote, HomeHTTPServer
from backend_health_alerts import HealthMonitor, VERSION
from notification_delivery import NotificationStore
import test_dashboard

# Public standard P-256 generator point, never used for live encryption/delivery.
P256 = bytes.fromhex(
    "04"
    "6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296"
    "4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5")
def enc(value):
    return urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class CrossComponentAcceptance(unittest.TestCase):
    # Reuse actual repository HTTP envelope builders without inheriting its suite.
    http = test_dashboard.HTTPTests.http
    form = test_dashboard.HTTPTests.form
    device = test_dashboard.HTTPTests.device
    paired_token = test_dashboard.HTTPTests.paired_token

    def setUp(self):
        self.now = 1000.0
        self.drop_result_ack = False
        self.wakes = 0
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.db_path = Path(work.name) / "notifications.sqlite"
        self.home_path = Path(work.name) / "home.sqlite"
        self.store = NotificationStore(self.db_path, clock=lambda: self.now)
        self.subscription = self.store.subscribe(
            "https://fcm.googleapis.com/fcm/send/fixture-token", enc(P256),
            enc(bytes(range(16))), mode="all", health=True)
        ready = threading.Event()
        errors = []
        fixture = self

        class LostAckHandler(Handler):
            def send(self, status, *args, **kwargs):
                if self.path == "/device/result" and status == 200 and fixture.drop_result_ack:
                    fixture.drop_result_ack = False
                    self.close_connection = True
                    return
                return super().send(status, *args, **kwargs)

        def serve():
            try:
                with HomeHTTPServer(("127.0.0.1", 0), LostAckHandler) as server:
                    self.server = server
                    server.origin = "https://home.test.ts.net"
                    server.owner = "owner@example.test"
                    server.notification_public_key = enc(P256)
                    server.notification_topology = True
                    server.verify_starter_serve = lambda *args: True
                    store = NotificationStore(self.db_path, clock=lambda: self.now, timeout=0.1)
                    server.remote = Remote(self.home_path, lambda: None, lambda: self.now,
                                           notification_store=store)
                    ready.set()
                    try:
                        server.serve_forever(poll_interval=0.05)
                    finally:
                        server.remote.db.close()
            except Exception as exc:
                errors.append(exc)
                ready.set()
        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        self.assertTrue(ready.wait(3), "fixture failed to start")
        if errors:
            raise errors[0]
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)
        self.owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net"}
        self.token = self.paired_token()
        self.allowed = {"ready": True, "allowed": ["detect-pc"]}
        self.assertEqual(self.device("/device/poll", self.allowed, self.token)[0], 200)
        self.sent = []

    def capture(self, subscription, payload):
        self.sent.append(json.loads(payload))
        return 201

    def claim(self):
        job = secrets.token_hex(16)
        self.assertEqual(self.form("/action", "detect-pc", id=job)[0], 303)
        status, text = self.device("/device/poll", self.allowed, self.token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(text)["job"]["id"], job)
        return job

    def activity(self):
        status, page = self.http("GET", "/?view=activity", headers=self.owner)
        self.assertEqual(status, 200)
        return page

    def finish(self, job):
        return self.device("/device/result", {"id":job,"result":"detected_steam"}, self.token)

    def pump(self, sender=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            count = self.store.run_once(sender or self.capture)
            if count:
                return count
            time.sleep(0.02)
        return 0

    def test_locked_outbox_cannot_change_job_database_or_ack(self):
        job = self.claim()
        with sqlite3.connect(self.db_path) as locked:
            locked.execute("BEGIN IMMEDIATE")
            self.assertEqual(self.finish(job), (200, '{"ok": true}'))
            self.assertIn("Steam found", self.activity())
            # At least one real service_actions tick while the outbox is locked.
            time.sleep(2.2)
            self.assertEqual(self.finish(job), (200, '{"ok": true}'))
            with sqlite3.connect(self.home_path) as home:
                self.assertEqual(home.execute("SELECT state FROM job WHERE id=?", (job,)).fetchone()[0],
                                 "detected_steam")
                self.assertFalse(home.execute(
                    "SELECT name FROM sqlite_master WHERE lower(name) LIKE '%notification%'").fetchall())
            self.assertEqual(locked.execute("SELECT COUNT(*) FROM events").fetchone()[0], 0)
        self.assertEqual(self.pump(), 1)
        self.assertEqual(self.store.run_once(self.capture), 0)

    def test_actual_failure_only_subscribe_filters_success(self):
        headers = {**self.owner, "Origin": self.server.origin,
                   "Sec-Fetch-Site": "same-origin", "X-Cafe-Notification-Intent": "1",
                   "Content-Type": "application/x-www-form-urlencoded"}
        data={"id":secrets.token_hex(16),
              "endpoint":"https://fcm.googleapis.com/fcm/send/failure-only",
              "p256dh":enc(P256),"auth":enc(bytes(range(16))),
              "mode":"action-failures","health":"0"}
        code,body = self.http("POST","/notifications/subscribe",urlencode(data),headers)
        self.assertEqual(code,200)
        second=json.loads(body)["subscription_id"]
        self.assertEqual(self.store.get_subscription(second)["mode"],"action-failures")
        self.assertEqual(self.finish(self.claim())[0],200)
        self.assertEqual(self.pump(),1)  # all-results device only
        self.assertEqual(self.store.run_once(self.capture),0)
        self.assertEqual(self.device("/device/result", {"id":self.claim(),"result":"not_found"}, self.token)[0],200)
        self.assertEqual(self.pump(),2) # both devices receive failure
        self.assertEqual(self.store.run_once(self.capture),0)

    def test_owner_origin_gate_and_unsubscribe(self):
        headers = {**self.owner, "Origin": self.server.origin,
                   "Sec-Fetch-Site": "same-origin", "X-Cafe-Notification-Intent": "1",
                   "Content-Type": "application/x-www-form-urlencoded"}
        for bad in ({"Origin":"https://outside.test"},
                    {"Host":"outside.test"}, {"Tailscale-User-Login":"bad@example.test"},
                    {"Sec-Fetch-Site":"cross-site"}, {"X-Cafe-Notification-Intent":"0"}):
            body = urlencode({"id":secrets.token_hex(16),"device":self.subscription})
            self.assertEqual(self.http("POST","/notifications/unsubscribe",body,{**headers,**bad})[0],403)
            self.assertIsNotNone(self.store.get_subscription(self.subscription))
        self.server.verify_starter_serve = lambda *args: False
        body = urlencode({"id":secrets.token_hex(16),"device":self.subscription})
        self.assertEqual(self.http("POST","/notifications/unsubscribe",body,headers)[0],404)
        self.assertIsNotNone(self.store.get_subscription(self.subscription))
        self.server.verify_starter_serve = lambda *args: True
        self.assertEqual(self.http("POST","/notifications/unsubscribe",body,headers)[0],200)
        self.assertIsNone(self.store.get_subscription(self.subscription))
        job = self.claim()
        self.assertEqual(self.finish(job)[0],200)
        self.activity()
        # Prove observer actually attempted to enqueue the new result; otherwise
        # a zero-send assertion could pass before its throttle tick.
        deadline=time.monotonic()+5
        with sqlite3.connect(self.db_path) as conn:
            while conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
                self.assertLess(time.monotonic(),deadline,"observer never saw terminal result")
                time.sleep(.02)
        self.assertEqual(self.store.run_once(self.capture),0)

    def test_legacy_result_lost_ack_one_delivery_and_no_redispatch(self):
        job = self.claim()
        self.drop_result_ack = True
        with self.assertRaises(http.client.RemoteDisconnected):
            self.finish(job)
        self.assertIn("Steam found", self.activity())
        self.assertEqual(self.finish(job), (200, '{"ok": true}'))
        self.assertIsNone(json.loads(self.device("/device/poll", self.allowed, self.token)[1])["job"])
        self.assertEqual(self.device("/device/result", {"id":job,"result":"not_found"}, self.token)[0], 400)
        self.assertEqual(self.pump(), 1)
        self.assertEqual(self.store.run_once(self.capture), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn(self.token, json.dumps(self.sent))

    def test_claim_expiry_not_success_or_replay(self):
        job = self.claim()
        self.now += 120
        self.assertIn("Outcome unknown", self.activity())
        self.assertEqual(self.finish(job)[0], 400)
        self.assertEqual(self.pump(), 1)
        rendered = json.dumps(self.sent[0]).lower()
        self.assertIn("unknown", rendered)
        self.assertNotIn("success", rendered)
        self.activity()
        self.assertEqual(self.store.run_once(self.capture), 0)

    def test_unavailable_sender_cannot_block_admission(self):
        job = self.claim()
        self.assertEqual(self.finish(job)[0], 200)
        self.activity()
        def unavailable(_subscription, _payload):
            raise TimeoutError("synthetic transport outage")
        self.assertEqual(self.pump(unavailable), 1)
        self.assertIn("Steam found", self.activity())
        next_job = self.claim()
        self.assertNotEqual(job, next_job)
        self.assertEqual(self.finish(next_job)[0], 200)

class NotificationBaselineAcceptance(unittest.TestCase):
    def test_no_historical_backfill_after_pair_change_and_restart(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            store = NotificationStore(root/"notifications.sqlite", clock=lambda:1000)
            store.subscribe("https://fcm.googleapis.com/fcm/send/baseline", enc(P256), enc(bytes(range(16))))
            home = root/"home.sqlite"
            remote = Remote(home, lambda:None, lambda:1000, notification_store=store)
            try:
                remote.pair()
                remote.enroll()
                remote.poll(True, ["detect-pc"])
                old = "a"*32
                remote.queue("detect-pc",old)
                self.assertEqual(remote.poll(True, ["detect-pc"])["id"],old)
                remote.result(old,"detected_steam")
                # New pair before asynchronous observer saw result.
                remote.pair()
                remote.enroll()
                remote.drain_notifications()
                self.assertEqual(store.run_once(lambda *_:201),0)
                remote.poll(True,["detect-pc"])
                unseen = "b"*32
                remote.queue("detect-pc",unseen)
                self.assertEqual(remote.poll(True,["detect-pc"])["id"],unseen)
                remote.result(unseen,"detected_steam")
            finally:
                remote.db.close()
            remote=Remote(home,lambda:None,lambda:1000,notification_store=store)
            try:
                remote.drain_notifications()
                self.assertEqual(store.run_once(lambda *_:201),0)
                self.assertEqual(remote.db.execute("SELECT state FROM job WHERE id=?",(unseen,)).fetchone()[0],
                                 "detected_steam")
                remote.poll(True,["detect-pc"])
                fresh="c"*32
                remote.queue("detect-pc",fresh)
                self.assertEqual(remote.poll(True,["detect-pc"])["id"],fresh)
                remote.result(fresh,"detected_steam")
                remote.drain_notifications()
                self.assertEqual(store.run_once(lambda *_:201),1)
                self.assertEqual(store.run_once(lambda *_:201),0)
            finally:
                remote.db.close()


class HealthDeliveryAcceptance(unittest.TestCase):
    def test_persistent_incidents_share_outbox_and_recover_only_from_good(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            now = 1000
            store = NotificationStore(root / "notifications.sqlite", clock=lambda: now)
            store.subscribe("https://fcm.googleapis.com/fcm/send/health-enabled",
                            enc(P256), enc(bytes(range(16))), health=True)
            store.subscribe("https://fcm.googleapis.com/fcm/send/health-disabled",
                            enc(P256), enc(bytes(range(16))), health=False)
            monitor = HealthMonitor(root / "health.sqlite", lag_seconds=2)
            sent = []
            def sender(subscription, payload):
                sent.append((subscription["endpoint"], json.loads(payload)["title"]))
                return 201
            def observe(mirror, backup):
                return monitor.observe({"version": VERSION, "observed_at": now,
                                        "mirror": mirror, "backup": backup}, now, store.enqueue)
            self.assertEqual(observe("lag", "failed"), 1)
            now += 3
            self.assertEqual(observe("lag", "failed"), 1)
            monitor = HealthMonitor(root / "health.sqlite", lag_seconds=2)
            self.assertEqual(observe("lag", "failed"), 0)
            now += 1
            self.assertEqual(observe("unknown", "unknown"), 0)
            self.assertEqual(store.run_once(sender), 2)
            now += 1
            self.assertEqual(observe("current", "verified"), 2)
            self.assertEqual(store.run_once(sender), 2)
            self.assertEqual(store.run_once(sender), 0)
            self.assertEqual({title for _,title in sent}, {
                "GitHub fallback behind", "GitHub fallback caught up",
                "Backup verification failed", "Backup verification recovered"})
            self.assertEqual(len(sent), 4)
            self.assertTrue(all(endpoint.endswith("/health-enabled") for endpoint,_ in sent))


if __name__ == "__main__":
    unittest.main()
