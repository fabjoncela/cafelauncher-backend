"""Deployment tests use isolated files and never restart a real service."""
from contextlib import contextmanager
import fcntl
import http.client
from http.server import HTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from dashboard import Handler, Remote
import deploy_dashboard as deploy


class DeployTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root, self.state = base / "live", base / "state"
        self.root.mkdir()
        self.state.mkdir()
        self.live = self.root / "dashboard.py"
        self.backup = self.root / ".dashboard-gated-recovery"
        self.live.write_bytes(b"# previous\n")
        self.candidate = b"# candidate\n"
        self.db = base / "state.sqlite3"
        remote = Remote(self.db, lambda: None)
        remote.db.close()
        self.revision = "c" * 40

    def update(self, port=8765):
        deploy.update(self.root, self.state, port, "owner@example.test", self.db)

    def test_atomic_update_checks_installed_bytes(self):
        check = mock.Mock(side_effect=lambda: self.assertEqual(self.live.read_bytes(), self.candidate))
        deploy.replace(self.live, self.backup, self.candidate, check)
        check.assert_called_once()
        self.assertFalse(self.backup.exists())

    def test_rolls_back_when_new_service_fails(self):
        observed = []

        def check():
            observed.append(self.live.read_bytes())
            if observed[-1] == self.candidate:
                raise deploy.DeployError("test failure")

        with self.assertRaisesRegex(deploy.DeployError, "restored and verified"):
            deploy.replace(self.live, self.backup, self.candidate, check)
        self.assertEqual(observed, [self.candidate, b"# previous\n"])
        self.assertEqual(self.live.read_bytes(), b"# previous\n")
        self.assertFalse(self.backup.exists())

    def test_retains_backup_when_rollback_check_also_fails(self):
        check = mock.Mock(side_effect=deploy.DeployError("test failure"))
        with self.assertRaisesRegex(deploy.DeployError, "backup retained"):
            deploy.replace(self.live, self.backup, self.candidate, check)
        self.assertEqual(self.backup.read_bytes(), b"# previous\n")
        self.assertEqual(self.live.read_bytes(), b"# previous\n")

    def test_recovers_interrupted_install_and_leaves_service_healthy(self):
        self.live.write_bytes(self.candidate)
        self.backup.write_bytes(b"# previous\n")
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=b"# previous\n"),
              mock.patch.object(deploy, "restart_and_check") as restart):
            self.update()
        self.assertEqual(self.live.read_bytes(), b"# previous\n")
        self.assertFalse(self.backup.exists())
        restart.assert_called_once_with(8765, "owner@example.test")

    def test_ignores_unchanged_dashboard(self):
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=b"# previous\n"),
              mock.patch.object(deploy, "health") as health,
              mock.patch.object(deploy, "restart_and_check") as restart):
            self.update()
        health.assert_not_called()
        restart.assert_not_called()

    def test_defers_while_a_job_is_active(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO job VALUES(?, ?, ?, ?, ?)",
                         ("inflight", "detect-pc", time.time(), "queued", time.time() + 10))
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=self.candidate),
              mock.patch.object(deploy, "run") as runner,
              mock.patch.object(deploy, "health", return_value=True),
              mock.patch.object(deploy, "restart_and_check") as restart):
            self.update()
        self.assertEqual(self.live.read_bytes(), b"# previous\n")
        self.assertEqual(runner.call_count, 2)
        restart.assert_not_called()

    def test_defers_during_an_unfinished_admission_or_wake_check(self):
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=self.candidate),
              mock.patch.object(deploy, "run"),
              mock.patch.object(deploy, "health", return_value=True),
              mock.patch.object(deploy, "restart_and_check") as restart):
            # A dashboard handler has already entered admission, but has not
            # inserted its work yet. A deploy must not observe a false idle.
            with self.db.with_name(self.db.name + ".deploy-gate").open("ab") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                self.update()
            with sqlite3.connect(self.db) as conn:
                conn.execute("INSERT INTO wake_check VALUES(1, ?, 'checking')", (time.time(),))
            self.update()
        restart.assert_not_called()
        self.assertEqual(self.live.read_bytes(), b"# previous\n")

    @contextmanager
    def fixture_dashboard(self):
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.owner = "owner@example.test"
            server.origin = "https://home.test.ts.net"
            ready = threading.Event()
            wake = mock.Mock()

            def serve():
                server.remote = Remote(self.db, wake)
                server.remote.pair()
                server.token = server.remote.enroll()
                server.remote.poll(True, ["detect-pc", "rdyrepeek"], v2=True)
                try:
                    ready.set()
                    server.serve_forever()
                finally:
                    server.remote.db.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(3))
            try:
                yield server, wake
            finally:
                server.shutdown()
                thread.join(3)

    def post(self, server, path, data, *, as_device=False):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        if as_device:
            headers = {"Authorization": "Bearer " + server.token, "Content-Type": "application/json"}
            body = json.dumps(data)
        else:
            headers = {"Tailscale-User-Login": server.owner, "Origin": server.origin,
                       "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
            body = urlencode(data)
        try:
            connection.request("POST", path, body, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_new_requests_during_swap_and_rollback_and_resumption(self):
        seen = []
        with self.fixture_dashboard() as (server, wake):
            def restart(*_):
                # Updater has already observed no active job and replaced the
                # script. Hit the actual handler as a second client would.
                seen.append(self.live.read_bytes())
                for path, action, key in (("/action", "detect-pc", "a" * 32),
                                          ("/play-action", "rdyrepeek", "b" * 32),
                                          ("/wake", "", "c" * 32),
                                          ("/session-action", "close-cs2", "d" * 43)):
                    code, reply = self.post(server, path, {"action": action, "id": key})
                    self.assertEqual(code, 503)
                    self.assertIn("Dashboard update in progress", reply["error"])
                # Agent polling and private health never require the admission lock.
                self.assertEqual(self.post(server, "/device/v2/poll",
                    {"ready": True, "allowed": ["detect-pc", "rdyrepeek"]}, as_device=True),
                    (200, {"job": None, "session_controls_v1": True, "shutdown_v1": True}))
                self.assertTrue(deploy.health(server.server_port, server.owner, require_gate=True))
                if seen[-1] == self.candidate:
                    raise deploy.DeployError("test restart failure")

            with (mock.patch.object(deploy, "fetch", return_value=self.revision),
                  mock.patch.object(deploy, "git", return_value=self.candidate),
                  mock.patch.object(deploy, "run"),
                  mock.patch.object(deploy, "restart_and_check", side_effect=restart)):
                with self.assertRaisesRegex(deploy.DeployError, "restored and verified"):
                    self.update(server.server_port)
            self.assertEqual(seen, [self.candidate, b"# previous\n"])
            wake.assert_not_called()
            self.assertEqual(self.post(server, "/action", {"action": "detect-pc", "id": "a" * 32}),
                             (200, {"ok": True}))
            with sqlite3.connect(self.db) as conn:
                self.assertEqual(conn.execute("SELECT id FROM job").fetchall(), [("a" * 32,)])

    def test_gate_does_not_block_existing_claim_or_result(self):
        with self.fixture_dashboard() as (server, _):
            self.assertEqual(self.post(server, "/action", {"action": "detect-pc", "id": "d" * 32})[0], 200)
            with deploy.admission_closed(self.db) as closed:
                self.assertTrue(closed)
                self.assertTrue(deploy.jobs_active(self.db))
                status, poll = self.post(server, "/device/v2/poll",
                    {"ready": True, "allowed": ["detect-pc"]}, as_device=True)
                self.assertEqual(status, 200)
                self.assertEqual(poll["job"]["id"], "d" * 32)
                self.assertEqual(self.post(server, "/device/v2/result",
                    {"id": "d" * 32, "result": "detected"}, as_device=True), (200, {"ok": True}))
                self.assertFalse(deploy.jobs_active(self.db))

    def test_killing_lock_holder_reopens_gate_even_if_lock_file_remains(self):
        lock = self.db.with_name(self.db.name + ".deploy-gate")
        code = ("import fcntl, sys, time; fd = open(sys.argv[1], 'ab'); "
                "fcntl.flock(fd, fcntl.LOCK_EX); print('locked', flush=True); time.sleep(10)")
        with subprocess.Popen([sys.executable, "-c", code, str(lock)], stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline(), b"locked\n")
                with deploy.admission_closed(self.db) as closed:
                    self.assertFalse(closed)
            finally:
                child.kill()
                child.wait(3)
        self.assertTrue(lock.exists())
        with deploy.admission_closed(self.db) as closed:
            self.assertTrue(closed)

    def test_unsupported_live_dashboard_is_not_replaced(self):
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=self.candidate),
              mock.patch.object(deploy, "run"),
              mock.patch.object(deploy, "health", return_value=False) as health,
              mock.patch.object(deploy, "restart_and_check") as restart):
            with self.assertRaisesRegex(deploy.DeployError, "support the deploy gate"):
                self.update()
        health.assert_called_once_with(8765, "owner@example.test", require_gate=True)
        restart.assert_not_called()
        self.assertEqual(self.live.read_bytes(), b"# previous\n")
        self.assertFalse(self.backup.exists())

    def test_invalid_source_is_never_installed_or_retried(self):
        with (mock.patch.object(deploy, "fetch", return_value=self.revision),
              mock.patch.object(deploy, "git", return_value=b"invalid ! syntax"),
              mock.patch.object(deploy, "health") as health,
              mock.patch.object(deploy, "restart_and_check") as restart):
            with self.assertRaisesRegex(deploy.DeployError, "preflight failed"):
                self.update()
            self.update()
        self.assertEqual((self.state / "failed-revision").read_text().strip(), self.revision)
        self.assertEqual(self.live.read_bytes(), b"# previous\n")
        health.assert_not_called()
        restart.assert_not_called()

    def test_health_requires_owner_and_rejects_unauthenticated_request(self):
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.owner = "owner@example.test"
            ready = threading.Event()

            def serve():
                server.remote = Remote(":memory:", lambda: None)
                try:
                    ready.set()
                    server.serve_forever()
                finally:
                    server.remote.db.close()

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(3))
            try:
                self.assertTrue(deploy.health(server.server_port, server.owner, require_gate=True))
                self.assertFalse(deploy.health(server.server_port, "other@example.test"))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
