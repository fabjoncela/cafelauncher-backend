"""Deployment tests use isolated files and never restart a real service."""
from http.server import HTTPServer
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest import mock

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
        self.backup = self.root / ".dashboard-recovery"
        self.live.write_bytes(b"# previous\n")
        self.candidate = b"# candidate\n"
        self.db = base / "state.sqlite3"
        remote = Remote(self.db, lambda: None)
        remote.db.close()
        self.revision = "c" * 40

    def update(self):
        deploy.update(self.root, self.state, 8765, "owner@example.test", self.db)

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
        runner.assert_called_once()
        restart.assert_not_called()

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
                self.assertTrue(deploy.health(server.server_port, server.owner))
                self.assertFalse(deploy.health(server.server_port, "other@example.test"))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
