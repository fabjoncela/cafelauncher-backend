import http.client
import json
import re
import hashlib
import os
from tempfile import TemporaryDirectory
import secrets
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from dashboard import (ACTIONS, Handler, Remote, WAKE_CHECKING, WAKE_REACHABLE, center_report_rejection,
                       WAKE_UNCONFIRMED, WakeConfirmation, parse_probe_peer,
                       ping_tailscale, preview_snapshot, published_profile_revision, send_wake)

FIXTURE_PEER = "100.64.0.11"


def wait_for_confirmation(confirmation, expected):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        if confirmation.state == expected:
            return True
        time.sleep(0.005)
    return False

class StarterServePolicyTests(unittest.TestCase):
    def test_exact_background_https_loopback_and_no_funnel(self):
        from dashboard import matching_private_starter_serve

        origin = "https://game.test.ts.net:9443"
        endpoint = "game.test.ts.net:9443"
        exact = {
            "TCP": {"9443": {"HTTPS": True}},
            "Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8660"}}}},
            "AllowFunnel": {"game.test.ts.net:443": True},
        }
        self.assertTrue(matching_private_starter_serve(exact, origin, 8660))
        self.assertFalse(matching_private_starter_serve(exact, "https://other.test.ts.net:9443", 8660))
        self.assertFalse(matching_private_starter_serve(exact, "https://game.test.ts.net:9443/remap", 8660))
        self.assertFalse(matching_private_starter_serve(exact, origin, 8661))
        for change in (
            {"AllowFunnel": {endpoint: True}},
            {"AllowFunnel": {"another.test.ts.net:9443": True}},
            {"AllowFunnel": {endpoint: "false"}},
            {"Foreground": {"session": {"TCP": {"9443": {"HTTPS": True}}}}},
            {"Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://169.254.169.254:8660"}}}}},
            {"TCP": {"9443": {"TCPForward": "127.0.0.1:8660"}}},
        ):
            with self.subTest(change=change):
                self.assertFalse(matching_private_starter_serve({**exact, **change}, origin, 8660))

    def test_closed_topology_reasons_preserve_existing_admission(self):
        from dashboard import classify_private_starter_serve, inspect_private_starter_serve
        origin, endpoint, port = "https://fixture.test.ts.net:9443", "fixture.test.ts.net:9443", 8660
        exact = {"TCP": {"9443": {"HTTPS": True}}, "Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8660"}}}}}
        cases = [
            (exact, "verified"),
            ({"untrusted": "FIXTURE SECRET"}, "invalid_configuration"),
            ({**exact, "AllowFunnel": {"other.test.ts.net:9443": True}}, "same_port_funnel"),
            ({**exact, "Foreground": {"fixture": {"TCP": {"9443": {"HTTPS": True}}}}}, "same_port_foreground"),
            ({**exact, "TCP": {"9443": {"HTTPS": False}}}, "https_listener_mismatch"),
            ({**exact, "Web": {}}, "web_route_mismatch"),
            ({**exact, "Web": {endpoint: {"Handlers": {"/": {"Proxy": "http://secret.invalid:1234"}}}}}, "proxy_mismatch"),
        ]
        for config, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(classify_private_starter_serve(config, origin, port), reason)
                self.assertEqual(reason == "verified", __import__("dashboard").matching_private_starter_serve(config, origin, port))
        def response(config):
            return subprocess.CompletedProcess([], 0, json.dumps(config).encode())
        with patch("dashboard.subprocess.run", side_effect=[response(exact), response(cases[-1][0])]) as run:
            self.assertEqual(inspect_private_starter_serve(origin, port), {"serve":"verified","funnel":"proxy_mismatch","verified":False})
            self.assertEqual(run.call_count, 2)
        with patch("dashboard.subprocess.run", return_value=response(cases[2][0])) as run:
            self.assertEqual(inspect_private_starter_serve(origin, port), {"serve":"same_port_funnel","funnel":"not_checked","verified":False})
            self.assertEqual(run.call_count, 1)
        for raw,reason in ((b"{" ,"invalid_response"),(b"x"*131073,"response_too_large")):
            with patch("dashboard.subprocess.run", return_value=subprocess.CompletedProcess([],0,raw)):
                self.assertEqual(inspect_private_starter_serve(origin,port)["serve"],reason)
        with patch("dashboard.subprocess.run", side_effect=subprocess.TimeoutExpired([],0.8)):
            self.assertEqual(inspect_private_starter_serve(origin,port)["serve"],"inspection_unavailable")

    def test_fixed_local_inspection_fail_closed_when_expired_or_unavailable(self):
        from dashboard import verify_private_starter_serve

        endpoint = "game.test.ts.net:9443"
        valid = {"TCP": {"9443": {"HTTPS": True}}, "Web": {
            endpoint: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8660"}}}
        }}
        completed = subprocess.CompletedProcess([], 0, json.dumps(valid).encode())
        with patch("dashboard.subprocess.run", return_value=completed) as run:
            self.assertTrue(verify_private_starter_serve(f"https://{endpoint}", 8660))
            self.assertEqual([row.args[0] for row in run.call_args_list], [
                ["/usr/bin/tailscale", "serve", "status", "--json"],
                ["/usr/bin/tailscale", "funnel", "status", "--json"],
            ])
            self.assertTrue(all("shell" not in row.kwargs and row.kwargs["timeout"] < 1 for row in run.call_args_list))
        with patch("dashboard.subprocess.run", side_effect=subprocess.TimeoutExpired([], 0.8)):
            self.assertFalse(verify_private_starter_serve(f"https://{endpoint}", 8660))
        with patch("dashboard.subprocess.run", return_value=completed):
            with patch("dashboard.time.monotonic", side_effect=(1.0, 3.0)):
                self.assertFalse(verify_private_starter_serve(f"https://{endpoint}", 8660))

class OutcomeRenderingTests(unittest.TestCase):
    def test_confirmed_steps_survive_skipped_and_blocked_results(self):
        from dashboard import describe_job

        for state in ("skipped", "blocked_cs2"):
            with self.subTest(state=state):
                summary, _ = describe_job("do-all", state, 3, None, None, None, "1")
                self.assertIn("Profile applied.", summary)
                self.assertNotIn("Game graphics applied.", summary)
        summary, _ = describe_job("do-all", "failed", 3, "faceit_ac_not_connected", None, None, "1")
        self.assertIn("Profile applied.", summary)
        self.assertNotIn("Profile and graphics were not changed", summary)


class DeploymentInfoTests(unittest.TestCase):
    def test_shows_only_health_marker_matching_running_source(self):
        from dashboard import DeploymentInfo

        with TemporaryDirectory() as folder:
            state = Path(folder)
            content = b"print('fixture')\n"
            source = state / "dashboard.py"
            source.write_bytes(content)
            deployment = DeploymentInfo(source, state)
            marker = state / "verified-revision"
            self.assertIsNone(deployment.read())
            marker.write_bytes(b"a" * 40 + b"\n")
            os.utime(marker, (1000, 1000))
            expected = hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()
            with patch("dashboard.subprocess.run") as git:
                git.return_value.stdout = expected.encode("ascii") + b"\n"
                self.assertEqual(deployment.read(), {"revision": "a" * 12, "at": 1000})
                os.utime(source, (1200, 1200))
                self.assertEqual(deployment.read(), {"revision": "a" * 12, "at": 1000})
                git.assert_called_once()
                self.assertEqual(git.call_args.args[0][-1], "a" * 40 + ":home-remote/dashboard.py")
                marker.write_bytes(b"b" * 40 + b"\n")
                git.return_value.stdout = b"c" * 40
                self.assertIsNone(deployment.read())
                marker.write_bytes(b"/tmp/not-a-revision")
                self.assertIsNone(deployment.read())
                self.assertEqual(git.call_count, 2)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.wakes = 0
        self.now = 1000.0
        self.service = Remote(":memory:", self.wake, lambda: self.now)
        self.addCleanup(self.service.db.close)

    def wake(self):
        self.wakes += 1

    def test_native_starter_observation_reads_one_current_pair_snapshot_only(self):
        repo = self.service
        agent = self.pair()

        def assert_observation(token, expected):
            before = tuple(repo.db.iterdump())
            changes = repo.db.total_changes
            statements = []
            repo.db.set_trace_callback(statements.append)
            try:
                self.assertEqual(repo.observe_starter_registration(token), expected)
            finally:
                repo.db.set_trace_callback(None)
            self.assertEqual(repo.db.total_changes, changes)
            self.assertEqual(tuple(repo.db.iterdump()), before)
            self.assertEqual(len(statements), 1)
            self.assertTrue(statements[0].startswith("SELECT CASE"))

        assert_observation(agent, ("Absent", int(self.now)))
        assert_observation("B" * 43, None)
        legacy = repo.enroll_starter()
        assert_observation(agent, ("Legacy", int(self.now)))
        assert_observation(legacy, None)
        repo.revoke_starter()
        scoped = repo.enroll_starter(managed=True)
        assert_observation(agent, ("Managed", int(self.now)))
        assert_observation(scoped, None)
        with repo.db:
            repo.db.execute("UPDATE device_starter_managed SET pairing=? WHERE id=1", ("e" * 64,))
        assert_observation(agent, ("Unknown", int(self.now)))
        with repo.db:
            repo.db.execute("DELETE FROM device_starter")
        assert_observation(agent, ("Unknown", int(self.now)))
        # Rotated, expired and malformed current device rows never say Absent.
        new_agent = self.pair()
        assert_observation(agent, None)
        assert_observation(new_agent, ("Absent", int(self.now)))
        with repo.db:
            repo.db.execute("UPDATE device SET deadline=? WHERE id=1", (self.now,))
        assert_observation(new_agent, None)
        with repo.db:
            repo.db.execute("UPDATE device SET deadline=?,enrolled=2 WHERE id=1", (self.now+1,))
        assert_observation(new_agent, None)

    def test_managed_starter_create_only_preserves_existing_registration_and_read_only_classification(self):
        repo = self.service
        self.assertEqual(repo.starter_registration(), "Unknown")
        self.pair()
        self.assertEqual(repo.starter_registration(), "Absent")
        device = repo.db.execute("SELECT digest,deadline FROM device WHERE id=1").fetchone()
        for bad_deadline in ("not-a-time", b"deadline", float("inf")):
            with self.subTest(bad_deadline=bad_deadline), repo.db:
                repo.db.execute("UPDATE device SET deadline=? WHERE id=1", (bad_deadline,))
                self.assertEqual(repo.starter_registration(), "Unknown")
        with repo.db:
            repo.db.execute("UPDATE device SET deadline=?,digest=? WHERE id=1", (device[1], device[0].encode()))
            self.assertEqual(repo.starter_registration(), "Unknown")
            repo.db.execute("UPDATE device SET digest=? WHERE id=1", (device[0],))
        self.assertEqual(repo.starter_registration(), "Absent")
        legacy = repo.enroll_starter()
        self.assertEqual(repo.starter_registration(), "Legacy")
        legacy_digest = repo.db.execute("SELECT digest FROM device_starter WHERE id=1").fetchone()[0]
        with repo.db:
            repo.db.execute("UPDATE device_starter SET digest=? WHERE id=1", (legacy_digest.encode(),))
            self.assertEqual(repo.starter_registration(), "Unknown")
            repo.db.execute("UPDATE device_starter SET digest=? WHERE id=1", (legacy_digest,))
        with repo.db:
            repo.db.execute("UPDATE device_starter SET heartbeat=?,ready=1,request_id=?,requested=?,state='claimed' WHERE id=1",
                            (self.now, "F" * 43, self.now))
        def rows():
            return (repo.db.execute("SELECT * FROM device_starter").fetchall(),
                    repo.db.execute("SELECT * FROM device_starter_managed").fetchall())
        old = rows()
        changes = repo.db.total_changes
        self.assertIsNone(repo.enroll_starter(managed=True))
        self.assertEqual(repo.starter_registration(), "Legacy")
        self.assertEqual(rows(), old)
        self.assertEqual(repo.db.total_changes, changes)
        self.assertTrue(repo.starter_authorized(legacy))

        # Explicit fixture-only retirement; ordinary legacy enrollment retains
        # its original behavior, but managed enrollment never replaces a row.
        repo.revoke_starter()
        managed = repo.enroll_starter(managed=True)
        self.assertIsNotNone(managed)
        repo.starter_poll(False)
        self.assertEqual(repo.starter_registration(), "Managed")
        metadata = repo.db.execute("SELECT pairing,digest FROM device_starter_managed WHERE id=1").fetchone()
        with repo.db:
            for index in (0, 1):
                bad = list(metadata)
                bad[index] = bad[index].encode()
                repo.db.execute("UPDATE device_starter_managed SET pairing=?,digest=? WHERE id=1", bad)
                self.assertEqual(repo.starter_registration(), "Unknown")
            repo.db.execute("UPDATE device_starter_managed SET pairing=?,digest=? WHERE id=1", metadata)
        old = rows()
        changes = repo.db.total_changes
        self.assertIsNone(repo.enroll_starter(managed=True))
        self.assertIsNone(repo.enroll_starter())
        self.assertEqual(repo.starter_registration(), "Managed")
        self.assertEqual(rows(), old)
        self.assertEqual(repo.db.total_changes, changes)
        self.assertTrue(repo.starter_authorized(managed))

        # Orphaned/malformed/inconsistent records are never treated as absent
        # and cannot authorize replacement by managed enrollment.
        with repo.db:
            repo.db.execute("UPDATE device_starter_managed SET digest=? WHERE id=1", ("e" * 64,))
        old = rows()
        self.assertEqual(repo.starter_registration(), "Unknown")
        self.assertIsNone(repo.enroll_starter(managed=True))
        self.assertEqual(rows(), old)
        with repo.db:
            repo.db.execute("DELETE FROM device_starter")
        old = rows()
        self.assertEqual(repo.starter_registration(), "Unknown")
        self.assertIsNone(repo.enroll_starter(managed=True))
        self.assertEqual(rows(), old)
        self.now += 91 * 86400
        self.assertEqual(repo.starter_registration(), "Unknown")

    def test_owner_legacy_retirement_atomic_scope_preserves_pair_jobs_preferences(self):
        repo = self.service
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        agent = self.pair()
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        old = repo.enroll_starter()
        repo.save_preferences("FabMode", ["open-cafe", "detect-pc"])
        with repo.db:
            repo.db.execute("INSERT INTO job(id,action,made,state,expires) VALUES(?,?,?,?,?)",
                            ("J" * 43, "open-steam", self.now, "claimed", self.now + 60))
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        with repo.db:
            repo.db.execute("UPDATE job SET expires=? WHERE id=?", (self.now - 1, "J" * 43))
        # Fresh but not-ready receiver is still activity. No removal form.
        repo.starter_poll(False)
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        self.now += 11
        form_id, scope = repo.legacy_starter_retirement_confirmation()
        # The exact row changes even when a later heartbeat is stale again.
        repo.starter_poll(False)
        self.now += 11
        with self.assertRaises(ValueError):
            repo.retire_legacy_starter(form_id, scope)
        self.assertTrue(repo.starter_authorized(old))
        form_id, scope = repo.legacy_starter_retirement_confirmation()
        self.now += 121
        with self.assertRaises(ValueError):
            repo.retire_legacy_starter(form_id, scope)
        self.assertTrue(repo.starter_authorized(old))

        form_id, scope = repo.legacy_starter_retirement_confirmation()
        new = repo.enroll_starter()  # changed legacy registration
        with self.assertRaises(ValueError):
            repo.retire_legacy_starter(form_id, scope)
        self.assertTrue(repo.starter_authorized(new))
        form_id, scope = repo.legacy_starter_retirement_confirmation()
        with repo.db:
            repo.db.execute("UPDATE device_starter SET request_id=?,requested=?,state='claimed' WHERE id=1",
                            ("Q" * 43, self.now))
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        with self.assertRaises(ValueError):
            repo.retire_legacy_starter(form_id, scope)
        self.now += 31
        form_id, scope = repo.legacy_starter_retirement_confirmation()
        self.assertRaises(ValueError, repo.retire_legacy_starter, "K" * 32, scope)
        self.assertRaises(ValueError, repo.retire_legacy_starter, form_id, "a" * 64)
        protected = {table: repo.db.execute("SELECT * FROM " + table).fetchall()
                     for table in ("device", "job", "owner_preferences", "device_center",
                                   "device_starter_managed", "device_starter_retirement")}
        repo.retire_legacy_starter(form_id, scope)
        self.assertEqual(repo.starter_registration(), "Absent")
        self.assertTrue(repo.authorized(agent))
        self.assertFalse(repo.starter_authorized(new))
        for table, rows in protected.items():
            self.assertEqual(repo.db.execute("SELECT * FROM " + table).fetchall(), rows)
        self.assertRaises(ValueError, repo.retire_legacy_starter, form_id, scope)
        self.assertEqual(repo.db.execute("SELECT id FROM used_form WHERE id=?", (form_id,)).fetchone(), (form_id,))
        managed = repo.enroll_starter(managed=True)
        self.assertIsNotNone(managed)
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())
        self.assertRaises(ValueError, repo.retire_legacy_starter, form_id, scope)
        self.assertTrue(repo.starter_authorized(managed))
        with repo.db:
            repo.db.execute("UPDATE device_starter_managed SET digest=? WHERE id=1", ("b" * 64,))
        self.assertEqual(repo.starter_registration(), "Unknown")
        self.assertIsNone(repo.legacy_starter_retirement_confirmation())

    def test_legacy_power_pin_disappears_without_resetting_preferences(self):
        self.assertEqual(self.service.preferences(), (None, ("open-steam", "do-all")))
        old_pins = json.dumps(["wake", "open-cafe", "detect-pc"])
        with self.service.db:
            self.service.db.execute("INSERT INTO owner_preferences VALUES(1,?,?)", ("FabMode", old_pins))
        self.assertEqual(self.service.preferences(), ("FabMode", ("open-cafe", "detect-pc")))
        self.assertEqual(self.service.db.execute("SELECT pinned FROM owner_preferences").fetchone()[0], old_pins)
        self.service.save_preferences("FabMode", ["open-cafe", "detect-pc", "do-all"])
        self.assertEqual(self.service.preferences(), ("FabMode", ("open-cafe", "detect-pc", "do-all")))

    def pair(self):
        enrollment = self.service.pair()
        self.assertTrue(self.service.authorized(enrollment, enrollment=True))
        token = self.service.enroll()
        self.assertTrue(self.service.authorized(token))
        self.assertFalse(self.service.authorized(enrollment, enrollment=True))
        self.service.poll(True, list(ACTIONS))
        return token

    def test_preview_uses_read_only_state_and_projects_expiry(self):
        repo = self.service
        self.assertEqual(preview_snapshot(repo)["agent"], "Not paired")
        repo.pair()
        self.assertEqual(preview_snapshot(repo)["agent"], "Waiting for first check-in")
        repo.enroll()
        repo.poll(True, list(ACTIONS))
        self.assertEqual(preview_snapshot(repo)["agent"], "Ready")
        self.assertIsNone(preview_snapshot(repo)["wake"])
        repo.queue("detect-pc", "b" * 32)
        repo.poll(True, list(ACTIONS))
        self.now += 61
        before = repo.db.total_changes
        snap = preview_snapshot(repo)
        self.assertEqual(snap["agent"], "No recent check-in")
        self.assertEqual(snap["jobs"][0][2], "Outcome unknown")
        self.assertEqual(repo.db.total_changes, before)
        self.assertEqual(repo.db.execute("SELECT state FROM job").fetchone()[0], "claimed")
        repo.mark_wake()
        before = repo.db.total_changes
        self.assertEqual(preview_snapshot(repo)["wake"]["status"], "not_configured")
        self.assertEqual(repo.db.total_changes, before)
        self.assertEqual(self.wakes, 1)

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
        self.assertEqual(self.service.last_wake(), {"at": int(self.now), "status": "not_configured"})
        with self.assertRaises(ValueError):
            self.service.mark_wake()

    def test_wake_confirmation_blocks_repeat_and_requires_agent_for_actions(self):
        sent = threading.Event()
        reply = threading.Event()

        def delayed_pong(peer):
            self.assertEqual(peer, FIXTURE_PEER)
            sent.set()
            return reply.wait(2)

        confirmation = WakeConfirmation(FIXTURE_PEER, delayed_pong)
        self.service.confirmation = confirmation
        self.addCleanup(confirmation.cancel)
        self.addCleanup(reply.set)
        self.pair()
        self.now += 16
        self.service.mark_wake()
        self.assertTrue(sent.wait(1))
        self.assertEqual(self.service.status(), WAKE_CHECKING)
        self.now += 21
        with self.assertRaisesRegex(ValueError, "already requested"):
            self.service.mark_wake()
        self.assertEqual(self.wakes, 1)
        reply.set()
        self.assertTrue(wait_for_confirmation(confirmation, "reachable"))
        self.assertEqual(self.service.status(), WAKE_REACHABLE)
        with self.assertRaisesRegex(ValueError, "not ready"):
            self.service.queue("detect-pc", "x" * 32)
        self.now += 1
        self.assertIsNone(self.service.poll(True, list(ACTIONS)))
        self.assertEqual(self.service.status(), "Cafe ready")
        self.assertEqual(confirmation.state, "idle")
        self.now += 16
        self.assertEqual(self.service.status(), "Offline or signed out")

    def test_wake_confirmation_no_reply_is_uncertain_and_bounded(self):
        with patch("dashboard.ping_tailscale", return_value=False) as ping:
            confirmation = WakeConfirmation(FIXTURE_PEER, ping, window=0.03, interval=0.01)
            self.service.confirmation = confirmation
            self.addCleanup(confirmation.cancel)
            self.pair()
            self.now += 16
            self.service.mark_wake()
            self.assertTrue(wait_for_confirmation(confirmation, "unconfirmed"))
            self.assertEqual(self.service.status(), WAKE_UNCONFIRMED)
            self.assertEqual(self.service.last_wake(), {"at": int(self.now), "status": "unconfirmed"})
            self.assertGreaterEqual(ping.call_count, 1)
            self.assertLessEqual(ping.call_count, 4)
            with self.assertRaisesRegex(ValueError, "already requested"):
                self.service.mark_wake()
            self.now += 120
            self.assertEqual(self.service.status(), "Offline or signed out")

    def test_failed_wol_never_starts_confirmation(self):
        self.pair()
        confirmation = WakeConfirmation(FIXTURE_PEER, lambda _: True)
        self.service.confirmation = confirmation
        self.now += 16
        with patch.object(self.service, "wake", side_effect=OSError):
            with self.assertRaises(OSError):
                self.service.mark_wake()
        self.assertEqual(confirmation.state, "idle")
        self.assertEqual(self.service.status(), "Offline or signed out")

    def test_authenticated_heartbeat_discards_a_late_probe_reply(self):
        entered = threading.Event()
        release = threading.Event()

        def delayed_pong(_peer):
            entered.set()
            return release.wait(2)

        confirmation = WakeConfirmation(FIXTURE_PEER, delayed_pong)
        self.service.confirmation = confirmation
        self.addCleanup(confirmation.cancel)
        self.addCleanup(release.set)
        self.pair()
        self.now += 16
        self.service.mark_wake()
        self.assertTrue(entered.wait(1))
        self.now += 1
        self.service.poll(False, list(ACTIONS))
        with patch.object(confirmation, "_finish", wraps=confirmation._finish) as finish:
            release.set()
            deadline = time.monotonic() + 1
            while not finish.called and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertTrue(finish.called)
        self.assertEqual(confirmation.state, "idle")
        self.assertEqual(self.service.status(), "Agent not ready")

    def test_first_heartbeat_saves_confirmed_summary_before_cancel_without_a_page_view(self):
        confirmation = WakeConfirmation(FIXTURE_PEER, lambda _: True)
        self.service.confirmation = confirmation
        self.addCleanup(confirmation.cancel)
        self.pair()
        self.now += 16
        self.service.mark_wake()
        requested = int(self.now)
        self.assertTrue(wait_for_confirmation(confirmation, "reachable"))
        # No new GET / or other view observed the result yet.
        self.assertEqual(self.service.last_wake(), {"at": requested, "status": "checking"})
        self.now += 1
        self.service.poll(False, list(ACTIONS))
        self.assertEqual(confirmation.state, "idle")
        self.assertEqual(self.service.last_wake(), {"at": requested, "status": "reachable"})
        self.service.poll(True, list(ACTIONS))
        self.assertEqual(self.service.last_wake(), {"at": requested, "status": "reachable"})
        self.service.revoke()
        self.assertIsNone(self.service.last_wake())
        self.assertIsNone(self.service.db.execute("SELECT 1 FROM wake_check").fetchone())

    def test_summary_is_bound_to_the_latest_wake_even_across_old_deployments(self):
        self.pair()
        self.now += 16
        self.service.mark_wake()
        self.assertIsNotNone(self.service.last_wake())
        # An older release only updated the existing wake event, not the summary.
        with self.service.db:
            self.service.db.execute("UPDATE event SET value=? WHERE key='wake'", (self.now + 20,))
        self.assertIsNone(self.service.last_wake())

    def test_ping_accepts_only_the_one_configured_peer_pong(self):
        self.assertIsNone(parse_probe_peer(None))
        self.assertIsNone(parse_probe_peer(""))
        self.assertEqual(parse_probe_peer(FIXTURE_PEER), FIXTURE_PEER)
        for invalid in ("pc.local", "192.0.2.1", "100.128.0.2", "::1", "--help"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_probe_peer(invalid)
        with patch("dashboard.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(
                [], 0, stdout=f"pong from test-pc ({FIXTURE_PEER}) via TSMP in 1ms\n"
            )
            self.assertTrue(ping_tailscale(FIXTURE_PEER))
            run.assert_called_once_with(
                ["/usr/bin/tailscale", "ping", "--tsmp", "--c", "1", "--timeout", "2s",
                 "--until-direct=false", FIXTURE_PEER],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                encoding="utf-8", errors="replace", timeout=3, check=False,
            )
            run.return_value = subprocess.CompletedProcess([], 0, stdout="local Tailscale address\n")
            self.assertFalse(ping_tailscale(FIXTURE_PEER))
            run.return_value = subprocess.CompletedProcess([], 0, stdout="pong from other (100.64.0.12) via TSMP in 1ms\n")
            self.assertFalse(ping_tailscale(FIXTURE_PEER))
            run.side_effect = subprocess.TimeoutExpired("tailscale", 3)
            self.assertFalse(ping_tailscale(FIXTURE_PEER))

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

    def test_shutdown_claim_and_cooldown_survive_dashboard_restart(self):
        with tempfile.TemporaryDirectory() as root:
            db = Path(root) / "home.sqlite"
            a = Remote(db, self.wake, lambda: self.now)
            a.pair()
            token = a.enroll()
            a.poll(True, ["shutdown-pc"], v2=True)
            job_id = "S" * 43
            confirmation = a.shutdown_confirmation()
            a.queue_session("shutdown-pc", job_id, confirmation=confirmation)
            self.assertEqual(a.poll(True, ["shutdown-pc"], v2=True)["id"], job_id)
            a.db.close()
            b = Remote(db, self.wake, lambda: self.now)
            try:
                self.assertTrue(b.authorized(token))
                self.assertIsNone(b.poll(True, ["shutdown-pc"], v2=True))
                self.assertEqual(b.db.execute("SELECT state FROM job").fetchone()[0], "interrupted")
                b.queue_session("shutdown-pc", job_id, confirmation=confirmation)
                self.assertIsNone(b.poll(True, ["shutdown-pc"], v2=True))
                with self.assertRaisesRegex(ValueError, "recently requested"):
                    b.queue_session("shutdown-pc", "Z" * 43, confirmation=confirmation)
                with self.assertRaises(ValueError):
                    b.result(job_id, "shutdown_requested", v2=True)
                self.assertTrue(b.valid_shutdown_confirmation(confirmation))
                b.pair()
                b.enroll()
                self.assertFalse(b.valid_shutdown_confirmation(confirmation))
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
        self.now = 1000.0
        self.wakes = 0
        self.play_lookups = []
        self.play_revision = 17
        self.result_fault = None
        self.center_poll_fault = False
        fixture = self

        class FaultHandler(Handler):
            def device_request(self):
                if self.path.endswith("/result") and fixture.result_fault == "before-save":
                    fixture.result_fault = None
                    return self.send(503, "Fixture unavailable.")
                return super().device_request()

            def send(self, status, *args, **kwargs):
                if self.path.endswith("/result") and status == 200 and fixture.result_fault == "after-save":
                    fixture.result_fault = None
                    self.close_connection = True  # committed, but the HTTP reply was lost
                    return
                if self.path == "/device/v2/poll" and status == 200 and fixture.center_poll_fault:
                    fixture.center_poll_fault = False
                    self.close_connection = True  # committed Center claim/receipt; lose only its reply
                    return
                return super().send(status, *args, **kwargs)

        ready = threading.Event()
        def start():
            with HTTPServer(("127.0.0.1", 0), FaultHandler) as server:
                self.server = server
                self.server.origin = "https://home.test.ts.net"
                self.server.owner = "owner@example.test"
                def fixture_revision(profile):
                    self.play_lookups.append(profile)
                    return self.play_revision

                server.remote = Remote(":memory:", self.count_wake, lambda: self.now,
                                       revision_source=fixture_revision)
                try:
                    ready.set()
                    # Shorten only idle fixture shutdown polling; HTTP handling is unchanged.
                    server.serve_forever(poll_interval=0.05)
                finally:
                    server.remote.db.close()
        worker = threading.Thread(target=start)
        worker.start()
        self.assertTrue(ready.wait(3))
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)

    def test_dedicated_profile_admin_link_only_in_owner_settings(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        path = "/?view=settings"
        self.assertNotIn("Open Profile Admin", self.http("GET", path, headers=owner)[1])
        self.server.profile_admin_link = "https://home.test.ts.net:9444"
        status, page = self.http("GET", path, headers=owner)
        self.assertEqual(status, 200)
        self.assertIn('href="https://home.test.ts.net:9444/admin/profiles" referrerpolicy="origin"', page)
        self.assertNotIn("Open Profile Admin", self.http("GET", "/", headers=owner)[1])
        self.assertNotIn("Open Profile Admin", self.http("GET", path+"&confirm=pair", headers=owner)[1])
        self.assertEqual(self.http("GET", path)[0], 403)
        # The Settings link does not activate the legacy same-service admin route.
        self.assertEqual(self.http("GET", "/admin/profiles", headers=owner)[0], 404)

    def test_native_starter_registration_evidence_exact_private_read_only(self):
        agent = self.paired_token()
        route = "/device/starter/registration-evidence"
        headers = {"Tailscale-User-Login": self.server.owner,
                   "Host": "home.test.ts.net",
                   "Authorization": "Bearer " + agent,
                   "X-Cafe-Starter-Observation-Nonce": "a" * 64,
                   "X-Cafe-Starter-Transition-Sha256": "b" * 64}
        topology = []
        self.server.verify_starter_serve = lambda *args: topology.append(args) is None
        # Run this wrapper on the real fixture's server thread, not a second
        # SQLite connection. A request cannot change any database or challenge.
        remote = self.server.remote
        actual = remote.observe_starter_registration
        observations = []
        def observed(token):
            before = tuple(remote.db.iterdump())
            changes = remote.db.total_changes
            value = actual(token)
            observations.append((before == tuple(remote.db.iterdump()), changes == remote.db.total_changes))
            return value
        remote.observe_starter_registration = observed

        def request(h=None, path=route, method="GET", body=None):
            return self.http(method, path, body, headers if h is None else h, include_headers="Cache-Control")

        status, body, cache = request()
        self.assertEqual((status, cache), (200, "no-store"))
        self.assertEqual(json.loads(body), {"schema": 1, "kind": "starter-registration-observation",
                                          "registration": "Absent", "nonce": "a" * 64,
                                          "transitionSha256": "b" * 64,
                                          "observedAt": int(self.now), "ttlSeconds": 15})
        self.assertNotIn(agent, body)
        self.assertEqual(topology, [(self.server.origin, self.server.server_port)])
        self.assertEqual(observations, [(True, True), (True, True)])
        for key, value, expected in (
                ("Tailscale-User-Login", "wrong@example.test", 403),
                ("Host", "other.test.ts.net", 403),
                ("Authorization", "Bearer " + "B" * 43, 401),
                ("X-Cafe-Starter-Observation-Nonce", "A" * 64, 400),
                ("X-Cafe-Starter-Transition-Sha256", "b" * 63, 400),
                ("Origin", self.server.origin, 400),
                ("Sec-Fetch-Mode", "cors", 400),
                ("Content-Length", "1", 400),
                ("Transfer-Encoding", "chunked", 400)):
            with self.subTest(key=key):
                self.assertEqual(request({**headers, key: value})[0], expected)
        for key, expected in (("Authorization", 401), ("X-Cafe-Starter-Observation-Nonce", 400),
                              ("X-Cafe-Starter-Transition-Sha256", 400)):
            with self.subTest(missing=key):
                self.assertEqual(request({k:v for k,v in headers.items() if k != key})[0], expected)
        self.assertEqual(request(path=route+"?device=2")[0], 404)
        self.assertEqual(request(method="POST", body="{}")[0], 405)
        # Raw HTTP headers are deliberately duplicated, not flattened by a
        # dict. Each duplicate must refuse before topology or response.
        for key, expected in (("Authorization",401), ("Host",403), ("Tailscale-User-Login",403),
                              ("X-Cafe-Starter-Observation-Nonce",400), ("X-Cafe-Starter-Transition-Sha256",400),
                              ("Content-Length",400)):
            with self.subTest(duplicate=key):
                h = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
                try:
                    h.putrequest("GET", route, skip_host=True)
                    for name, value in headers.items():
                        h.putheader(name,value)
                    value = headers.get(key, "0")
                    if key == "Content-Length":
                        h.putheader(key, value)
                    h.putheader(key, value)
                    h.endheaders()
                    response = h.getresponse()
                    self.assertEqual(response.status, expected)
                    response.read()
                finally:
                    h.close()
        self.assertEqual(len(topology), 1)
        self.assertTrue(all(a and b for a,b in observations))
        self.assertFalse(hasattr(self.server, "managed_starter_serve_challenge"))
        self.assertFalse(hasattr(self.server, "active_starter_retirement_challenge"))
        self.server.verify_starter_serve = lambda *_: False
        self.assertEqual(request()[0], 409)

    def test_native_starter_observation_refuses_pair_change_and_reports_torn_state_unknown(self):
        agent = self.paired_token()
        route = "/device/starter/registration-evidence"
        headers = {"Tailscale-User-Login": self.server.owner,
                   "Host": "home.test.ts.net", "Authorization": "Bearer " + agent,
                   "X-Cafe-Starter-Observation-Nonce": "a" * 64,
                   "X-Cafe-Starter-Transition-Sha256": "b" * 64}

        def create_torn_state(*_):
            # Only fixture state, mutated in server thread between the two
            # authenticated observations. The final joined SELECT must say
            # Unknown, never reuse the earlier Absent classification.
            remote = self.server.remote
            with remote.db:
                remote.db.execute("INSERT INTO device_starter_managed VALUES(1,?,?)", ("a"*64, "b"*64))
            return True

        self.server.verify_starter_serve = create_torn_state
        status, body = self.http("GET", route, headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["registration"], "Unknown")

        rotated = []
        def rotate(*_):
            self.server.remote.pair()
            rotated.append(self.server.remote.enroll())
            return True
        self.server.verify_starter_serve = rotate
        status, body = self.http("GET", route, headers=headers)
        self.assertEqual(status, 401)
        self.assertNotIn("Absent", body)
        self.server.verify_starter_serve = lambda *_: True
        headers["Authorization"] = "Bearer " + rotated[0]
        self.now += 2
        status, body = self.http("GET", route, headers=headers)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["registration"], "Absent")
        self.assertEqual(json.loads(body)["observedAt"], int(self.now))

    def test_managed_starter_serve_proof_is_private_exact_fresh_and_one_use(self):
        token = self.paired_token()
        check = "/device/starter/serve-check"
        enroll = "/device/starter/enroll"
        legacy_status, legacy_body = self.device(enroll, {"opt_in": True}, token)
        self.assertEqual(legacy_status, 200)
        legacy = json.loads(legacy_body)["token"]
        self.assertIn('Starter registration: <strong>Legacy</strong>', self.center_page())
        self.assertNotIn(legacy, self.center_page())
        self.assertIsNone(getattr(self.server, "managed_starter_serve_challenge", None))
        inspect_calls = []
        result = {"private": True}

        def inspect(origin, port):
            inspect_calls.append((origin, port))
            return result["private"]

        self.server.verify_starter_serve = inspect
        owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net",
                 "Content-Type": "application/json", "Authorization": "Bearer " + token}
        nonce = "a" * 64

        def request(path, body, headers=None):
            return self.http("POST", path, json.dumps(body), headers if headers is not None else owner)

        self.assertEqual(request(check, {"nonce": nonce}, {**owner, "Host": "other.test.ts.net"})[0], 403)
        self.assertEqual(request(check, {"nonce": nonce}, {**owner, "Tailscale-User-Login": "someone@example.test"})[0], 403)
        self.assertEqual(request(check, {"nonce": nonce}, {**owner, "Authorization": "Bearer " + "B" * 43})[0], 401)
        self.assertEqual(request(check, {"nonce": nonce, "command": "status"})[0], 400)
        self.assertEqual(inspect_calls, [])
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)

        status, body = request(check, {"nonce": nonce})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {
            "nonce": nonce, "origin": self.server.origin, "private_serve": True
        })
        self.assertNotIn(token, body)
        self.assertEqual(inspect_calls, [(self.server.origin, self.server.server_port)])
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": "b" * 64})[0], 409)
        saved = self.server.managed_starter_serve_challenge
        self.server.managed_starter_serve_challenge = (*saved[:2], time.monotonic() - 1, saved[3])
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)

        self.assertEqual(request(check, {"nonce": nonce})[0], 200)
        result["private"] = False
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)
        self.assertEqual(request(check, {"nonce": nonce})[0], 409)
        result["private"] = True
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)
        self.assertEqual(request(check, {"nonce": nonce})[0], 200)
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, legacy)[0], 200)
        self.assertIn('Starter registration: <strong>Legacy</strong>', self.center_page())
        self.assertEqual(self.device("/device/starter/revoke", {}, legacy)[0], 200)
        self.assertIn('Starter registration: <strong>Absent</strong>', self.center_page())
        self.assertEqual(request(check, {"nonce": nonce})[0], 200)
        status, enrolled = request(enroll, {"opt_in": True, "private_nonce": nonce})
        self.assertEqual(status, 200)
        managed = json.loads(enrolled)["token"]
        self.assertIn('Starter registration: <strong>Managed</strong>', self.center_page())
        self.assertNotIn(managed, self.center_page())
        self.assertNotIn(token, self.center_page())
        self.assertEqual(self.http("GET", "/?view=center")[0], 403)
        self.assertEqual(self.device(enroll, {"opt_in": True}, token)[0], 409)
        self.assertEqual(self.device("/device/starter/revoke", {}, token)[0], 401)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, managed)[0], 200)
        self.assertEqual(request(check, {"nonce": nonce})[0], 200)
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, managed)[0], 200)
        self.assertEqual(self.device("/device/starter/revoke", {}, managed)[0], 200)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, managed)[0], 401)
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce})[0], 409)
        self.assertEqual(request(check, {"nonce": nonce})[0], 200)
        self.assertEqual(self.device("/device/revoke", {}, token)[0], 200)
        new = self.paired_token(form_id="b" * 32)
        self.assertEqual(request(enroll, {"opt_in": True, "private_nonce": nonce},
                                 {**owner, "Authorization": "Bearer " + new})[0], 409)

    def test_managed_starter_enrollment_rejection_is_closed_paired_and_non_oracular(self):
        token = self.paired_token()
        check, enroll = "/device/starter/serve-check", "/device/starter/enroll"
        owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net",
                 "Content-Type": "application/json", "Authorization": "Bearer " + token}
        nonce = "a" * 64
        ready = {"value": True}
        self.server.verify_starter_serve = lambda *_: ready["value"]
        secret = "FIXTURE SECRET OMIT"
        generic = "Invalid or expired device request."
        owner_error = "Owner-only private route verification is unavailable."
        topology_error = "Private Serve verification is unavailable."
        approval_error = "Starter private route approval is invalid or expired."

        def request(path, data, headers=owner):
            return self.http("POST", path, json.dumps(data), headers, include_headers="X-Cafe-Starter-Rejection")

        with patch("dashboard.logging.warning") as warning:
            self.assertEqual(request(check, {"nonce": nonce}, {**owner, "Authorization":"Bearer "+"z"*43})[0:3:2], (401,None))
            warning.assert_not_called()
            self.assertEqual(request(check, {"nonce": secret}), (400,generic,"challenge_shape"))
            self.assertEqual(request(check, {"nonce":nonce,"intent":secret}), (400,generic,None))
            self.assertEqual(request(check, {"nonce":nonce}, {**owner,"Host":"outside.test"}), (403,owner_error,"challenge_owner_route"))
            ready["value"] = False
            self.assertEqual(request(check, {"nonce":nonce}), (409,topology_error,"challenge_topology"))
            ready["value"] = True
            self.assertEqual(request(enroll, {"opt_in":False,"private_nonce":nonce}), (400,generic,"commit_shape"))
            self.assertEqual(request(enroll, {"opt_in":True,"private_nonce":nonce}, {**owner,"Host":"outside.test"}), (403,owner_error,"commit_owner_route"))
            # Missing, wrong, expired and single-use-consumed challenges all
            # return the identical existing body/status and identical code.
            expected = (409,approval_error,"commit_approval")
            data = {"opt_in":True,"private_nonce":nonce}
            self.assertEqual(request(enroll,data),expected)
            self.assertEqual(request(check,{"nonce":nonce})[0:3:2],(200,None))
            self.assertEqual(request(enroll,{**data,"private_nonce":"b"*64}),expected)
            saved = self.server.managed_starter_serve_challenge
            self.server.managed_starter_serve_challenge = (*saved[:2], time.monotonic()-1, saved[3])
            self.assertEqual(request(enroll,data),expected)
            self.assertEqual(request(check,{"nonce":nonce})[0:3:2],(200,None))
            ready["value"] = False
            self.assertEqual(request(enroll,data),(409,topology_error,"commit_topology"))
            ready["value"] = True
            self.assertEqual(request(enroll,data),expected)
            self.assertIn('Starter registration: <strong>Absent</strong>',self.center_page())
            self.assertEqual(request(enroll,{"opt_in":True})[0:3:2],(200,None))
            self.assertEqual(request(check,{"nonce":nonce})[0:3:2],(200,None))
            self.assertEqual(request(enroll,data),(409,"An existing Starter registration must be retired before managed enrollment.","commit_registration"))
            self.assertIn('Starter registration: <strong>Legacy</strong>',self.center_page())
            # Retirement is intentionally not instrumented by this enrollment route.
            ready["value"] = False
            self.assertEqual(request(check,{"nonce":nonce,"intent":"retire-unclaimed"}),(409,topology_error,None))
            ready["value"] = True
            calls = warning.call_args_list
            codes = [c.args[1] for c in calls]
            self.assertEqual(set(codes), {"challenge_shape","challenge_owner_route","challenge_topology","commit_shape",
                                         "commit_owner_route","commit_approval","commit_topology","commit_registration"})
            self.assertEqual(len(codes),8)
            for private in (secret,nonce,token,self.server.origin):
                self.assertNotIn(private,str(calls))
            self.server.starter_enrollment_rejection_log["commit_approval"] -= 61
            self.assertEqual(request(enroll,data),expected)
            self.assertEqual(warning.call_count,9)

    def test_retire_only_lost_managed_enrollment_after_fresh_private_owner_confirmation(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net",
                 "Content-Type": "application/json", "Authorization": "Bearer " + token}
        state = {"private": True}
        self.server.verify_starter_serve = lambda origin, port: state["private"]

        def post(path, data, headers=None):
            return self.http("POST", "/device/starter/" + path, json.dumps(data), headers or owner)

        enroll = {"opt_in": True, "private_nonce": "a" * 64}
        retire = {"confirm_retire_unclaimed": True, "private_nonce": "b" * 64}
        check = {"nonce": "b" * 64, "intent": "retire-unclaimed"}
        self.assertEqual(post("serve-check", {"nonce": "a" * 64})[0], 200)
        self.assertEqual(post("retire-unclaimed", {**retire, "private_nonce": "a" * 64})[0], 409)
        status, _lost_response = post("enroll", enroll)
        self.assertEqual(status, 200)
        self.assertEqual(post("serve-check", {"nonce": "a" * 64})[0], 200)
        self.assertEqual(post("enroll", enroll)[0], 409)
        self.assertEqual(post("retire-unclaimed", retire)[0], 409)
        self.assertEqual(post("serve-check", check, {**owner, "Host": "other.test.ts.net"})[0], 403)
        self.assertEqual(post("serve-check", check, {**owner, "Tailscale-User-Login": "other@example.test"})[0], 403)
        status, proof = post("serve-check", check)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(proof)["intent"], "retire-unclaimed")
        self.assertEqual(post("enroll", {**enroll, "private_nonce": check["nonce"]})[0], 409)
        self.assertEqual(post("retire-unclaimed", {**retire, "confirm_retire_unclaimed": False})[0], 400)
        state["private"] = False
        self.assertEqual(post("retire-unclaimed", retire)[0], 409)
        state["private"] = True
        self.assertEqual(post("retire-unclaimed", retire)[0], 409)
        self.assertEqual(post("serve-check", check)[0], 200)
        status, response = post("retire-unclaimed", retire)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(response), {"retired": True})
        self.assertEqual(post("retire-unclaimed", retire)[0], 409)
        self.assertEqual(self.device("/device/v2/poll", {"ready": False, "allowed": []}, token)[0], 200)
        self.assertEqual(post("serve-check", {"nonce": "a" * 64})[0], 200)
        status, new_reply = post("enroll", enroll)
        self.assertEqual(status, 200)
        old_scoped = json.loads(_lost_response)["token"]
        scoped = json.loads(new_reply)["token"]
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, old_scoped)[0], 401)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, scoped)[0], 200)
        self.assertEqual(post("serve-check", check)[0], 200)
        self.assertEqual(post("retire-unclaimed", retire)[0], 409)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, scoped)[0], 200)

    def test_retire_active_starter_requires_both_scopes_and_exact_private_receipt(self):
        agent = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net",
                 "Content-Type": "application/json", "Authorization": "Bearer " + agent}
        route = {"private": True}
        self.server.verify_starter_serve = lambda origin, port: route["private"]
        def post(path, data, headers=None):
            return self.http("POST", "/device/starter/" + path, json.dumps(data), headers or owner)
        self.assertEqual(post("serve-check", {"nonce": "a" * 64})[0], 200)
        status, response = post("enroll", {"opt_in": True, "private_nonce": "a" * 64})
        self.assertEqual(status, 200)
        scoped = json.loads(response)["token"]
        self.assertEqual(self.device("/device/starter/poll", {"ready": True}, scoped)[0], 200)
        proof = "e" * 64
        check = {"nonce": "b" * 64, "intent": "retire-active", "retirement_digest": proof, "starter_token": scoped}
        retire = {"confirm_retire_active": True, "private_nonce": "b" * 64, "retirement_digest": proof, "starter_token": scoped}
        self.assertEqual(post("serve-check", {**check, "starter_token": agent})[0], 409)
        self.assertEqual(post("serve-check", check, {**owner, "Authorization": "Bearer " + scoped})[0], 401)
        self.assertEqual(post("serve-check", check, {**owner, "Host": "other.ts.net"})[0], 403)
        self.assertEqual(post("serve-check", check, {**owner, "Tailscale-User-Login": "wrong@example.org"})[0], 403)
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(post("serve-check", {"nonce": check["nonce"], "intent": "retire-unclaimed"})[0], 200)
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(post("serve-check", check)[0], 200)
        self.assertEqual(post("retire-active", {**retire, "confirm_retire_active": False})[0], 400)
        self.assertEqual(post("retire-active", {**retire, "retirement_digest": "f" * 64})[0], 409)
        self.assertEqual(post("retire-active", retire)[0], 409)  # still-ready receiver
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, scoped)[0], 200)
        self.assertEqual(post("serve-check", check)[0], 200)
        expired = self.server.active_starter_retirement_challenge
        self.server.active_starter_retirement_challenge = (*expired[:2], time.monotonic() - 1, expired[3])
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(post("serve-check", check)[0], 200)
        route["private"] = False
        self.assertEqual(post("retire-active", retire)[0], 409)
        route["private"] = True
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(post("serve-check", check)[0], 200)
        status, reply = post("retire-active", retire)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply), {"retired": True, "already_retired": False})
        self.assertNotIn(scoped, reply)
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, scoped)[0], 401)
        # Response loss can be recovered by explicit fresh, matching challenge only.
        self.assertEqual(post("serve-check", {**check, "retirement_digest": "f" * 64})[0], 409)
        check["nonce"] = retire["private_nonce"] = "c" * 64
        self.assertEqual(post("serve-check", check)[0], 200)
        status, reply = post("retire-active", retire)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(reply), {"retired": True, "already_retired": True})
        # New explicit enrollment must never be affected by the old receipt.
        self.assertEqual(post("serve-check", check)[0], 200)
        self.assertEqual(post("serve-check", {"nonce": "d" * 64})[0], 200)
        status, response = post("enroll", {"opt_in": True, "private_nonce": "d" * 64})
        self.assertEqual(status, 200)
        new_scope = json.loads(response)["token"]
        self.assertEqual(post("retire-active", retire)[0], 409)
        self.assertEqual(post("serve-check", check)[0], 409)
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, new_scope)[0], 200)
        self.assertEqual(self.device("/device/v2/poll", {"ready": False, "allowed": []}, agent)[0], 200)
        self.assertEqual(self.device("/device/revoke", {}, agent)[0], 200)
        new_agent = self.paired_token(form_id="b" * 32)
        self.assertEqual(post("serve-check", check, {**owner, "Authorization": "Bearer " + new_agent})[0], 409)

    def test_active_starter_retirement_preserves_normal_jobs_and_refuses_pending_start(self):
        remote = Remote(":memory:", lambda: None, lambda: self.now)
        self.addCleanup(remote.db.close)
        remote.pair()
        full = remote.enroll()
        scoped = remote.enroll_starter(managed=True)
        proof = "a" * 64
        with remote.db:
            remote.db.execute("INSERT INTO job(id,action,made,state,expires) VALUES(?,?,?,?,?)",
                              ("B" * 43, "open-steam", self.now, "claimed", self.now + 60))
            remote.db.execute("UPDATE device_starter SET requested=?,state='claimed',ready=0", (self.now,))
        scope = remote.active_starter_retirement_scope(scoped, proof)
        self.assertEqual(remote.retire_active_managed_starter(scoped, proof, scope), "busy")
        self.now += 31
        self.assertEqual(remote.retire_active_managed_starter(scoped, proof, scope), "retired")
        self.assertEqual(remote.db.execute("SELECT action,state FROM job WHERE id=?", ("B" * 43,)).fetchone(), ("open-steam", "claimed"))
        self.assertTrue(remote.authorized(full))
        self.assertFalse(remote.starter_authorized(scoped))

    def test_combined_fields_are_exact_and_saved_only_once(self):
        token = self.paired_token()
        v2 = "/device/v2/poll"
        result_path = "/device/v2/result"
        job_id = "Y" * 43
        owner = {"Tailscale-User-Login": self.server.owner}
        allow = {"ready": True, "allowed": ["do-all", "logfc", "apply-profile", "apply-graphics", "play-exec"]}
        self.assertEqual(self.device(v2, allow, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
        received = json.loads(self.device(v2, allow, token)[1])
        self.assertEqual(received["job"]["id"], job_id)
        self.assertIs(received["timing_v1"], True)
        result = {
            "id": job_id, "result": "partial", "reason": "faceit_ac_not_connected",
            "steps": "3", "timing": {"preflight_ms": 111, "worker_ms": 222},
        }
        self.assertEqual(self.device(result_path, result, token)[0], 200)
        activity_before = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("222 ms", activity_before)
        result["timing"] = {"worker_ms": 222, "preflight_ms": 111}
        self.now += 3
        self.assertEqual(self.device(result_path, result, token)[0], 200)
        for altered in [
            {"steps": "1"}, {"reason": "faceit_manual_timeout"},
            {"timing": {"preflight_ms": 111, "worker_ms": 223}},
        ]:
            self.assertEqual(self.device(result_path, {**result, **altered}, token)[0], 400)
        activity_after = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("222 ms", activity_after)
        self.assertNotIn("223 ms", activity_after)
        self.assertIsNone(json.loads(self.device(v2, allow, token)[1])["job"])


    def count_wake(self):
        self.wakes += 1

    def http(self, method, route, body=None, headers=None, include_headers=False):
        con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            con.request(method, route, body, headers or {})
            res = con.getresponse()
            body = res.read().decode()
            if include_headers:
                header = include_headers if isinstance(include_headers, str) else "X-Cafe-Poll-Rejection"
                return res.status, body, res.getheader(header)
            return res.status, body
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

    def test_explicit_private_topology_get_has_only_closed_owner_evidence(self):
        from urllib.parse import urlsplit
        self.paired_token()
        host = urlsplit(self.server.origin).netloc
        owner = {"Tailscale-User-Login": self.server.owner, "Host": host}
        exact = {"serve":"verified","funnel":"same_port_funnel","verified":False}
        with patch("dashboard.inspect_private_starter_serve", return_value=exact) as inspect:
            self.assertEqual(self.http("GET", "/starter-topology", headers={"Host":host})[0],403)
            self.assertEqual(self.http("GET", "/starter-topology", headers={**owner,"Host":"outside.test"})[0],403)
            self.assertEqual(self.http("GET", "/starter-topology?ignored=1", headers=owner)[0],404)
            self.assertEqual(self.http("POST", "/starter-topology", headers=owner)[0],403)
            inspect.assert_not_called()
            code, raw = self.http("GET", "/starter-topology", headers=owner)
            self.assertEqual(code,200)
            self.assertEqual(json.loads(raw),exact)
            inspect.assert_called_once_with(self.server.origin,self.server.server_port)
            self.assertIn("Starter registration: <strong>Absent</strong>", self.center_page())

    def test_root_is_canonical_and_temporary_routes_are_removed(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        self.assertEqual(self.http("GET", "/")[0], 403)
        self.assertEqual(self.http("GET", "/controls")[0], 403)
        for old in ("/controls", "/controls?view=activity", "/controls?view=play", "/preview", "/preview?view=activity"):
            self.assertEqual(self.http("GET", old, headers=owner)[0], 404)
        for old in ("/controls/action", "/controls/wake", "/preview"):
            self.assertEqual(self.form(old)[0], 404)
        for view in ("home", "play", "activity", "settings"):
            code, page = self.http("GET", "/?view=" + view, headers=owner)
            self.assertEqual(code, 200)
            self.assertIn("Private · Home Remote controls", page)
            self.assertIn('<h2 class="agent-title" id="agent-title">Cafe Home Agent</h2>', page)
            self.assertIn("<dt>Last check-in</dt>", page)
            self.assertNotIn("CafeLauncherWebRunner.exe", page)
            self.assertNotIn("Runner status", page)
            self.assertNotIn("Web app reference snapshot", page)
            self.assertNotIn('href="/preview', page)
            self.assertNotIn('href="/controls', page)
            self.assertIn('<script src="/home-remote.js" defer></script>', page)
            self.assertNotIn("<script>", page)
        self.assertEqual(self.wakes, 0)

    def test_existing_pairing_controls_live_in_settings(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        _, page = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Pair a PC", page)
        self.assertNotIn('action="/pair"', page)
        self.assertNotIn('action="/revoke"', page)
        _, page = self.http("GET", "/?view=settings&confirm=pair", headers=owner)
        self.assertIn('action="/pair"', page)
        self.assertIn("Generate pairing secret", page)
        _, page = self.form("/pair")
        self.assertIn("Copy this one-time pairing secret", page)
        self.assertNotIn('http-equiv="refresh"', page)
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        token = json.loads(self.device("/device/enroll", {}, secret)[1])["token"]
        state = {"ready": True, "allowed": ["detect-pc"]}
        self.assertEqual(self.device("/device/poll", state, token)[0], 200)
        _, page = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Replace pairing", page)
        self.assertIn("Unpair PC", page)
        self.assertNotIn('action="/pair"', page)
        self.assertNotIn('action="/revoke"', page)
        _, page = self.http("GET", "/?view=settings&confirm=pair", headers=owner)
        self.assertIn("Confirm replacement", page)
        _, page = self.http("GET", "/?view=settings&confirm=revoke", headers=owner)
        self.assertIn("Confirm unpair", page)
        self.assertIn('action="/revoke"', page)
        self.assertEqual(self.device("/device/poll", state, token)[0], 200)
        self.assertEqual(self.form("/revoke", id="e" * 32)[0], 303)
        self.assertEqual(self.device("/device/poll", state, token)[0], 401)

    def test_controls_owner_only_and_no_new_action_types(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        self.assertEqual(self.http("GET", "/controls")[0], 403)
        self.assertEqual(self.form("/wake", valid_origin=False)[0], 403)
        self.assertEqual(self.form("/action", "detect-pc", valid_origin=False)[0], 403)
        self.assertEqual(self.form("/wake")[0], 400)
        self.assertEqual(self.form("/action", "do-all")[0], 400)
        self.assertEqual(self.form("/action", "detect-pc")[0], 400)
        self.assertEqual(self.form("/controls/pair")[0], 404)
        code, page = self.http("GET", "/", headers=owner)
        self.assertEqual(code, 200)
        self.assertTrue(all("disabled" in button for button in re.findall(r"<button[^>]*>", page)))
        body = self.http("GET", "/?view=settings", headers=owner)[1]
        self.assertNotIn('action="/pair"', body)
        self.assertNotIn('action="/revoke"', body)
        play = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn('id="play-profile-name" required disabled', play)
        self.assertTrue(all("disabled" in button for button in re.findall(r"<button[^>]*>", play)))
        self.assertEqual(self.wakes, 0)

    def play_form(self, action, profile=None, job_id="z" * 43, extras=None, valid_origin=True):
        fields = {"id": job_id, "action": action}
        if profile is not None:
            fields["profile"] = profile
        fields.update(extras or {})
        return self.http("POST", "/play-action", urlencode(fields), {
            "Tailscale-User-Login": self.server.owner,
            "Origin": self.server.origin if valid_origin else "https://outside.test",
            "Content-Type": "application/x-www-form-urlencoded",
        })

    def paired_token(self, form_id="a" * 32):
        _, page = self.form("/pair", id=form_id)
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        return json.loads(self.device("/device/enroll", {}, secret)[1])["token"]

    def starter_token(self, agent):
        status, body = self.device("/device/starter/enroll", {"opt_in": True}, agent)
        self.assertEqual(status, 200)
        return json.loads(body)["token"]

    def center_page(self):
        return self.http("GET", "/?view=center", headers={"Tailscale-User-Login": self.server.owner})[1]

    def center_action(self, action, request_id, scope, *, origin=None):
        return self.http("POST", "/center-action", urlencode({"action": action, "id": request_id, "scope": scope}), {
            "Tailscale-User-Login": self.server.owner, "Origin": origin or self.server.origin,
            "Content-Type": "application/x-www-form-urlencoded",
        })[0]

    def test_owner_legacy_retirement_requires_exact_private_confirmation_not_unpair(self):
        token = self.paired_token()
        legacy = self.starter_token(token)
        owner = {"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net"}
        view = "/?view=center&confirm=legacy-starter"
        route = "/retire-legacy-starter"
        normal_page = self.center_page()
        self.assertIn("Remove legacy Starter registration", normal_page)
        self.assertIn('id="control-center" data-live', normal_page)
        self.assertIn('<script src="/home-remote.js" defer></script>', normal_page)
        self.assertEqual(self.http("GET", view)[0], 403)
        self.assertEqual(self.http("GET", view, headers={**owner, "Host": "other.test.ts.net"})[0], 403)
        code, page = self.http("GET", view, headers=owner)
        self.assertEqual(code, 200)
        self.assertIn("Confirm removal of old Starter registration", page)
        self.assertIn('id="control-center"><dl', page)
        self.assertNotIn('id="control-center" data-live', page)
        self.assertNotIn('<script src="/home-remote.js"', page)
        self.assertNotIn(legacy, page)
        self.assertNotIn(token, page)
        form = re.search(r'<form method="post" action="/retire-legacy-starter">(.*?)</form>', page)[1]
        request_id = re.search(r'name="id" value="([A-Za-z0-9_-]{24,64})"', form)[1]
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', form)[1]
        data = {"id": request_id, "scope": scope, "confirm": "remove-legacy-starter"}
        headers = {**owner, "Origin": self.server.origin, "Content-Type": "application/x-www-form-urlencoded"}
        self.assertEqual(self.http("POST", route, urlencode(data), {**headers, "Origin": "https://outside.test"})[0], 403)
        self.assertEqual(self.http("POST", route, urlencode(data), {**headers, "Host": "other.test.ts.net"})[0], 403)
        self.assertEqual(self.http("POST", route, urlencode({**data, "confirm": "no"}), headers)[0], 400)
        self.assertEqual(self.http("POST", route, urlencode({**data, "scope": "a" * 64}), headers)[0], 400)
        self.assertIn("Starter registration: <strong>Legacy</strong>", self.center_page())
        self.assertEqual(self.http("POST", route, urlencode(data), headers)[0], 303)
        self.assertIn("Starter registration: <strong>Absent</strong>", self.center_page())
        self.assertEqual(self.device("/device/starter/poll", {"ready": False}, legacy)[0], 401)
        self.assertEqual(self.device("/device/v2/poll", {"ready": True, "allowed": ["detect-pc"]}, token)[0], 200)
        self.assertEqual(self.http("POST", route, urlencode(data), headers)[0], 400)
        self.assertNotIn('action="/retire-legacy-starter"', self.http("GET", view, headers=owner)[1])

    def test_center_receipts_require_fresh_state_and_jobs_are_never_redelivered(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {"cafe": "2026.12.24.17", "agent": "2026.12.24.17", "controller": "2026.12.24.18"},
                  "updates": {}, "starter_version": None, "allowed": ["pause-agent", "restart-agent"], "receipt": None}
        body = {"ready": True, "allowed": ["detect-pc"], "center": center}
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
        v2 = json.loads(self.http("POST", route, '{"ready":true,"allowed":[]}', {
            "Authorization": "Bearer " + token, "Content-Type": "application/json", "X-Cafe-Control-Center": "1",
        })[1])
        self.assertTrue(v2["control_center_v1"])
        self.assertNotIn("2026.12.24.17", self.center_page())
        self.assertEqual(self.center_action("pause-agent", "p" * 32, scope), 400)
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertIn("2026.12.24.18", self.center_page())
        self.assertEqual(self.http("GET", "/?view=center")[0], 403)
        self.assertEqual(self.center_action("pause-agent", "p" * 32, scope, origin="https://outside.test"), 403)
        for local in ("unpair", "disable-startup", "uninstall", "repair"):
            self.assertEqual(self.center_action(local, "p" * 32, scope), 400)

        self.assertEqual(self.center_action("pause-agent", "p" * 32, scope), 303)
        self.assertEqual(self.center_action("restart-agent", "r" * 32, scope), 400)
        self.assertEqual(self.form("/action", "detect-pc", "d" * 32)[0], 400)
        self.assertEqual(json.loads(self.device(route, body, token)[1])["job"],
                         {"id": "p" * 32, "action": "pause-agent"})
        self.assertIsNone(json.loads(self.device(route, body, token)[1])["job"])
        center["receipt"] = {"id": "p" * 32, "result": "center_confirmed"}
        self.device(route, body, token)
        self.assertIn("Pause Home Agent", self.center_page())
        self.assertEqual(self.center_action("restart-agent", "r" * 32, scope), 400)
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                   "X-Cafe-Agent-Readiness": "paused"}
        body.update(ready=False, allowed=[])
        center["allowed"] = ["resume-agent"]
        self.assertEqual(self.http("POST", route, json.dumps(body), headers)[0], 200)
        self.assertEqual(self.center_action("resume-agent", "s" * 32, scope), 303)
        center["receipt"] = None
        claim = self.http("POST", route, json.dumps(body), headers)
        self.assertEqual(json.loads(claim[1])["job"], {"id": "s" * 32, "action": "resume-agent"})
        self.now += 46
        self.assertNotIn("2026.12.24.17", self.center_page())
        self.assertIsNone(json.loads(self.device(route, body, token)[1])["job"])
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("could not confirm the outcome", activity)
        self.assertEqual(self.center_action("resume-agent", "s" * 32, scope), 400)

    def test_center_restart_and_discovery_receipts_with_actual_lost_poll_replies(self):
        # Disposable loopback HTTP + SQLite only. The version coordinates
        # mirror the known paired compatibility case, not actual PC evidence.
        token = self.paired_token()
        route = "/device/v2/poll"
        owner = {"Tailscale-User-Login": self.server.owner}
        versions = {"cafe": "2026.12.27.1", "agent": "2026.12.27.1",
                    "controller": "2026.12.26.6"}
        center = {"versions": dict(versions), "updates": {}, "starter_version": None,
                  "allowed": ["restart-agent", "check-updates"], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}

        def poll():
            code, raw = self.device(route, body, token)
            self.assertEqual(code, 200)
            return json.loads(raw)["job"]

        def activity():
            return self.http("GET", "/?view=activity", headers=owner)[1]

        def scope():
            return re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]

        self.assertIsNone(poll())
        page = self.center_page()
        self.assertIn("2026.12.27.1", page)
        self.assertIn("2026.12.26.6", page)
        self.assertIn("Starter registration: <strong>Absent</strong>", page)
        restart = "r" * 32
        self.assertEqual(self.center_action("restart-agent", restart, scope(), origin="https://outside.test"), 403)
        self.assertEqual(self.center_action("restart-agent", restart, scope()), 303)
        self.assertEqual(poll(), {"id": restart, "action": "restart-agent"})
        self.assertIsNone(poll())

        # A confirmed result is not yet acceptable from a not-ready check-in.
        body["ready"] = False
        center["allowed"] = []
        center["receipt"] = {"id": restart, "result": "center_confirmed"}
        self.assertIsNone(poll())
        confirmed = "A fresh Windows check-in confirmed the requested Agent state."
        self.assertNotIn(confirmed, activity())
        self.assertEqual(self.center_action("check-updates", "c" * 32, scope()), 400)

        # Fresh ready receipt commits; lose its actual HTTP response, then
        # resend only the receipt. The original command never returns again.
        body["ready"] = True
        center["allowed"] = ["restart-agent", "check-updates"]
        self.center_poll_fault = True
        with self.assertRaises(http.client.RemoteDisconnected):
            poll()
        self.assertIn(confirmed, activity())
        self.assertIsNone(poll())
        self.assertEqual(activity().count(confirmed), 1)
        self.assertEqual(self.center_action("restart-agent", restart, scope()), 400)

        # Update discovery cannot masquerade as a state-confirming restart
        # or as an applied update. Only its fixed discovery result is valid.
        check = "u" * 32
        center["receipt"] = None
        self.assertEqual(self.center_action("check-updates", check, scope()), 303)
        self.assertEqual(poll(), {"id": check, "action": "check-updates"})
        center["receipt"] = {"id": check, "result": "center_confirmed"}
        self.assertIsNone(poll())
        checked = "Windows completed verified release discovery."
        self.assertNotIn(checked, activity())
        self.assertEqual(activity().count(confirmed), 1)
        center["updates"] = {"cafe": "available", "agent": "no_candidate"}
        center["receipt"]["result"] = "center_checked"
        self.center_poll_fault = True
        with self.assertRaises(http.client.RemoteDisconnected):
            poll()
        self.assertIsNone(poll())
        self.assertEqual(activity().count(checked), 1)
        self.assertEqual(self.center_action("check-updates", check, scope()), 400)
        page = self.center_page()
        self.assertIn("2026.12.27.1", page)
        self.assertIn("2026.12.26.6", page)
        self.assertIn("Verified update available", page)
        self.assertIn("No newer verified release found", page)

        # A withheld heartbeat makes displayed evidence Unknown and controls
        # ineligible. A later genuine claim whose reply is lost must expire
        # without replay, rather than retry a possibly executed restart.
        self.now += 16
        page = self.center_page()
        self.assertNotIn("2026.12.27.1", page)
        self.assertNotIn("2026.12.26.6", page)
        self.assertNotIn("Verified update available", page)
        self.assertIn("Installed version <strong>Unknown</strong>", page)
        lost = "l" * 32
        self.assertEqual(self.center_action("restart-agent", lost, scope()), 400)
        center["receipt"] = None
        self.assertIsNone(poll())
        self.assertEqual(self.center_action("restart-agent", lost, scope()), 303)
        self.center_poll_fault = True
        with self.assertRaises(http.client.RemoteDisconnected):
            poll()
        self.assertIsNone(poll())
        self.now += 46
        self.assertIn("could not confirm the outcome", activity())
        self.assertIsNone(poll())
        self.assertEqual(self.center_action("restart-agent", lost, scope()), 400)
        self.assertEqual(self.wakes, 0)
        self.assertEqual(self.play_lookups, [])

    def test_center_lists_exact_local_opt_in_steps_without_granting_permissions(self):
        token = self.paired_token()
        center = {"versions": {"controller": "2026.12.26.2"}, "updates": {},
                  "starter_version": None, "allowed": [], "receipt": None}
        self.assertEqual(self.device("/device/v2/poll", {"ready": True, "allowed": [], "center": center}, token)[0], 200)
        page = self.center_page()
        guide = re.search(r'<section class="card" aria-label="One-time Windows setup"[^>]*>.*?</section>',
                          page, re.DOTALL)[0]
        for checkbox in ("Pause Home Agent from Control Center", "Resume Home Agent from Control Center",
                         "Restart Home Agent from Control Center", "Check for updates from Control Center"):
            self.assertIn(checkbox, guide)
        self.assertIn("right-click Cafe Home Agent in the tray, choose Settings", guide)
        self.assertIn("Save allowed actions", guide)
        self.assertIn("separately needs an enabled, connected Managed Starter", guide)
        self.assertIn("cannot grant Windows permissions", guide)
        self.assertNotIn("<form", guide)
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', page)[1]
        self.assertEqual(self.center_action("restart-agent", "z" * 32, scope), 400)
        self.assertIsNone(json.loads(self.device("/device/v2/poll", {"ready": True, "allowed": [], "center": center}, token)[1])["job"])
        confirm = self.http("GET", "/?view=center&confirm=legacy-starter",
                            headers={"Tailscale-User-Login": self.server.owner, "Host": "home.test.ts.net"})[1]
        self.assertNotIn('id="center-windows-guide"', confirm)

    def test_center_disabled_controls_explain_actual_gate_without_claiming_permission(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {"controller": "2026.12.26.2"}, "updates": {},
                  "starter_version": None, "allowed": [], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}

        def form(action):
            return next(
                value for value in re.findall(r'<form method="post" action="/center-action">.*?</form>',
                                              self.center_page(), re.DOTALL)
                if f'name="action" value="{action}"' in value)

        self.assertEqual(self.device(route, {"ready": True, "allowed": []}, token)[0], 200)
        self.assertIn("has not reported compatible Control Center information", form("restart-agent"))
        self.assertEqual(self.device(route, body, token)[0], 200)
        disabled = form("restart-agent")
        self.assertIn(" disabled", disabled)
        self.assertIn('aria-describedby="center-action-restart-agent-why"', disabled)
        self.assertIn("Not currently allowed by Windows", disabled)
        self.assertIn("The Home Agent is not paused", form("resume-agent"))
        self.assertNotIn("permission denied", disabled.lower())
        center["allowed"] = ["restart-agent"]
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertNotIn(" disabled", form("restart-agent"))
        self.assertNotIn("Not currently allowed", form("restart-agent"))
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
        self.assertEqual(self.center_action("restart-agent", "z" * 32, scope), 303)
        self.assertIn("Another job is active", form("restart-agent"))
        self.now += 16
        self.assertIn("Wait for a recent Home Agent check-in", form("restart-agent"))

    def test_center_controller_health_requires_controller_version_evidence(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {"cafe": "2026.12.26.2", "agent": "2026.12.26.2"},
                  "updates": {}, "starter_version": None, "allowed": [], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}

        def controller_card():
            return re.search(r'<div class="card" data-component="controller"[^>]*>.*?</div>',
                             self.center_page(), re.DOTALL)[0]

        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertIn("Installed version <strong>Unknown</strong>", controller_card())
        self.assertIn("Health <strong>Unknown</strong>", controller_card())
        self.assertNotIn("Verified in use", controller_card())
        center["versions"]["controller"] = "2026.12.26.2"
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertIn("Installed version <strong>2026.12.26.2</strong>", controller_card())
        self.assertIn("Health <strong>Verified in use</strong>", controller_card())
        del center["versions"]["controller"]
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertIn("Health <strong>Unknown</strong>", controller_card())
        self.assertNotIn("Verified in use", controller_card())

    def test_center_rejection_diagnostics_are_closed_authenticated_and_rate_limited(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {"cafe": "2026.12.26.2", "controller": "2026.12.26.5"},
                  "updates": {}, "starter_version": None, "allowed": ["check-updates"], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}
        secret = "FIXTURE SECRET NOT LOGGED"
        self.assertIsNone(center_report_rejection(center))
        cases = [
            ({"extra": secret}, "center_shape"),
            ({"versions": {secret: "2026.12.26.2"}}, "versions_shape"),
            ({"versions": {"cafe": secret}}, "versions_value"),
            ({"updates": {secret: "checking"}}, "updates_shape"),
            ({"updates": {"cafe": secret}}, "updates_value"),
            ({"updates": {"starter": "checking"}}, "starter_version_required"),
            ({"starter_version": secret}, "starter_version_unexpected"),
            ({"allowed": secret}, "allowed_shape"),
            ({"allowed": [secret]}, "allowed_value"),
            ({"allowed": ["check-updates", "check-updates"]}, "allowed_duplicate"),
            ({"receipt": {"extra": secret}}, "receipt_shape"),
            ({"receipt": {"id": secret, "result": "center_checked"}}, "receipt_id"),
            ({"receipt": {"id": "r" * 32, "result": secret}}, "receipt_result"),
        ]
        for change, expected in cases:
            self.assertEqual(center_report_rejection({**center, **change}), expected)
        with patch("dashboard.logging.warning") as warning:
            self.assertEqual(self.device(route, body, token)[0], 200)
            scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
            job = "q" * 32
            self.assertEqual(self.center_action("check-updates", job, scope), 303)
            self.assertEqual(json.loads(self.device(route, body, token)[1])["job"],
                             {"id": job, "action": "check-updates"})
            bad = dict(body, center={**center, "updates": {"cafe": secret}})
            self.assertEqual(self.device(route, bad, "z" * 43)[0], 401)
            warning.assert_not_called()
            code, response = self.device(route, bad, token)
            self.assertEqual(code, 400)
            self.assertNotIn(secret, response)
            self.assertNotIn("updates_value", response)
            warning.assert_called_once_with("Cafe Center report rejected: %s", "updates_value")
            self.assertEqual(self.device(route, bad, token)[0], 400)
            self.assertEqual(warning.call_count, 1)
            self.server.center_rejection_log["updates_value"] -= 61
            self.assertEqual(self.device(route, bad, token)[0], 400)
            self.assertEqual(warning.call_count, 2)
            self.assertEqual(self.device(route, dict(body, center={**center, "starter_version": secret}), token)[0], 400)
            warning.assert_called_with("Cafe Center report rejected: %s", "starter_version_unexpected")
            self.assertNotIn(secret, str(warning.call_args_list))
            # Diagnostics reject but never consume or redeliver the claimed job.
            center["allowed"] = []
            center["updates"] = {"cafe": "no_candidate", "agent": "no_candidate"}
            center["receipt"] = {"id": job, "result": "center_checked"}
            code, reply = self.device(route, body, token)
            self.assertEqual(code, 200)
            self.assertIsNone(json.loads(reply)["job"])
            activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
            self.assertIn("Checked", activity)

    def test_authenticated_v2_poll_rejection_header_preserves_generic_body_and_claim(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {"cafe": "2026.12.26.6", "agent": "2026.12.26.6",
                               "controller": "2026.12.26.6"},
                  "updates": {}, "starter_version": None, "allowed": ["check-updates"], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}
        secret = "FIXTURE SECRET NOT LOGGED"
        generic = "Invalid or expired device request."

        def post(value, auth=token, content_type="application/json", raw=False, path=route):
            return self.http("POST", path, value if raw else json.dumps(value),
                             {"Authorization": "Bearer " + auth, "Content-Type": content_type},
                             include_headers=True)

        self.assertEqual(post(body)[0:3:2], (200, None))
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
        job = "q" * 32
        self.assertEqual(self.center_action("check-updates", job, scope), 303)
        self.assertEqual(json.loads(post(body)[1])["job"], {"id": job, "action": "check-updates"})
        cases = [
            (body, "text/plain", False, "poll_content_type"),
            ("{", "application/json", True, "poll_body"),
            ([], "application/json", False, "poll_body"),
            ({**body, "extra": secret}, "application/json", False, "poll_shape"),
            ({**body, "ready": 1}, "application/json", False, "poll_ready"),
            ({**body, "allowed": secret}, "application/json", False, "poll_allowed_shape"),
            ({**body, "allowed": [secret]}, "application/json", False, "poll_allowed_value"),
            ({**body, "allowed": ["open-steam", "open-steam"]}, "application/json", False, "poll_allowed_duplicate"),
            ({**body, "center": {**center, "updates": {"cafe": secret}}}, "application/json", False, "updates_value"),
            # Actual native cross-runspace absence regression serialized the
            # optional Starter version as {} instead of JSON null.
            ({**body, "center": {**center, "updates": {"cafe": "no_candidate", "agent": "no_candidate"},
                                 "starter_version": {}, "receipt": {"id": job, "result": "center_checked"}}},
             "application/json", False, "starter_version_unexpected"),
            ({**body, "center": {**center, "receipt": {"id": job, "result": secret}}}, "application/json", False, "receipt_result"),
        ]
        with patch("dashboard.logging.warning") as warning:
            for value, content_type, raw, reason in cases:
                with self.subTest(reason=reason):
                    self.assertEqual(post(value, "z" * 43, content_type, raw)[0:3:2], (401, None))
                    self.assertEqual(post(value, token, content_type, raw), (400, generic, reason))
                    warning.assert_called_with("Cafe Center report rejected: %s", reason)
            self.assertNotIn(secret, str(warning.call_args_list))
            before = warning.call_count
            self.assertEqual(post(cases[-1][0]), (400, generic, "receipt_result"))
            self.assertEqual(warning.call_count, before)
            with patch.object(self.server.remote, "poll", side_effect=ValueError(secret)):
                self.assertEqual(post(body), (400, generic, "poll_processing"))
            warning.assert_called_with("Cafe Center report rejected: %s", "poll_processing")
            self.assertEqual(post({"ready": 1, "allowed": []}, path="/device/poll"), (400, generic, None))

        # Rejected telemetry never supplies a successful receipt or redelivers the job.
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("Claimed", activity)
        self.assertNotIn(">Checked<", activity)
        # The subsequent valid receipt may advertise current nonempty capabilities.
        self.assertEqual(center["allowed"], ["check-updates"])
        center["updates"] = {"cafe": "no_candidate", "agent": "no_candidate"}
        center["receipt"] = {"id": job, "result": "center_checked"}
        code, reply, header = post(body)
        self.assertEqual((code, header), (200, None))
        self.assertIsNone(json.loads(reply)["job"])
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn(">Checked<", activity)

    def test_center_defers_changed_capability_and_rejects_old_pairing_and_untyped_reports(self):
        token = self.paired_token()
        route = "/device/v2/poll"
        center = {"versions": {}, "updates": {}, "starter_version": None,
                  "allowed": ["check-updates"], "receipt": None}
        body = {"ready": True, "allowed": [], "center": center}
        self.assertEqual(self.device(route, body, token)[0], 200)
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
        self.assertEqual(self.center_action("check-updates", "c" * 32, scope), 303)
        center["allowed"] = []
        self.assertIsNone(json.loads(self.device(route, body, token)[1])["job"])
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("Deferred", activity)
        for bad in ({"versions": {"cafe": "<script>"}}, {"receipt": {"id": "e" * 32, "result": "arbitrary"}},
                    {"allowed": ["restart-agent", "restart-agent"]}, {"extra": "command"}):
            self.assertEqual(self.device(route, dict(body, center={**center, **bad}), token)[0], 400)
        center["allowed"] = ["check-updates"]
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertEqual(self.center_action("check-updates", "u" * 32, scope), 303)
        self.assertEqual(json.loads(self.device(route, body, token)[1])["job"]["action"], "check-updates")
        center["receipt"] = {"id": "u" * 32, "result": "center_checked"}
        center["updates"] = {"cafe": "available", "agent": "available"}
        self.assertEqual(self.device(route, body, token)[0], 200)
        self.assertIn("Verified update available", self.center_page())
        token2 = self.paired_token("b" * 32)
        self.assertEqual(self.device(route, body, token)[0], 401)
        center["receipt"] = None
        self.assertEqual(self.device(route, body, token2)[0], 200)
        self.assertEqual(self.center_action("check-updates", "d" * 32, scope), 400)

    def test_center_start_uses_only_the_managed_scoped_receiver(self):
        token = self.paired_token()
        poll = "/device/starter/poll"
        old = self.starter_token(token)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 200)
        scope = re.search(r'name="scope" value="([a-f0-9]{64})"', self.center_page())[1]
        self.assertEqual(self.center_action("start-agent", "s" * 32, scope), 400)
        self.server.verify_starter_serve = lambda *_: True
        nonce = "b" * 64
        owner = {"Authorization": "Bearer " + token, "Tailscale-User-Login": self.server.owner,
                 "Host": "home.test.ts.net", "Content-Type": "application/json"}
        self.assertEqual(self.http("POST", "/device/starter/serve-check", json.dumps({"nonce": nonce}), owner)[0], 200)
        code, body = self.http("POST", "/device/starter/enroll",
                               json.dumps({"opt_in": True, "private_nonce": nonce}), owner)
        self.assertEqual(code, 409)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 200)
        self.assertEqual(self.device("/device/starter/revoke", {}, old)[0], 200)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 401)
        self.assertEqual(self.http("POST", "/device/starter/serve-check", json.dumps({"nonce": nonce}), owner)[0], 200)
        code, body = self.http("POST", "/device/starter/enroll",
                               json.dumps({"opt_in": True, "private_nonce": nonce}), owner)
        self.assertEqual(code, 200)
        starter = json.loads(body)["token"]
        headers = {"Authorization": "Bearer " + starter, "Content-Type": "application/json",
                   "X-Cafe-Starter-Version": "2026.12.24.5"}
        self.assertEqual(self.http("POST", poll, '{"ready":true}', headers)[0], 200)
        self.assertIn("2026.12.24.5", self.center_page())
        self.assertEqual(self.center_action("start-agent", "s" * 32, scope), 303)
        self.assertIn("Start requested", self.center_page())
        first = self.http("POST", poll, '{"ready":true}', headers)
        self.assertRegex(json.loads(first[1])["start"], r"^[A-Za-z0-9_-]{43}$")
        self.assertIsNone(json.loads(self.http("POST", poll, '{"ready":true}', headers)[1])["start"])
        self.device("/device/v2/poll", {"ready": False, "allowed": []}, token)
        self.assertIn("Waiting for a ready Home Agent", self.center_page())
        self.device("/device/v2/poll", {"ready": True, "allowed": []}, token)
        self.assertIn("Home Agent checked in ready", self.center_page())
        self.now += 16
        self.assertNotIn("2026.12.24.5", self.center_page())
        self.assertEqual(self.center_action("start-agent", "s" * 32, scope), 400)

    def test_start_agent_is_dormant_authenticated_and_claimed_only_once(self):
        agent = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        start = "/start-agent"
        poll = "/device/starter/poll"
        enroll = "/device/starter/enroll"
        self.assertIn('class="start-agent-button" disabled', self.http("GET", "/", headers=owner)[1])
        self.assertEqual(self.form(start, id="z" * 32)[0], 400)
        self.assertEqual(self.device(enroll, {}, agent)[0], 400)
        self.assertEqual(self.device(enroll, {"opt_in": 1}, agent)[0], 400)
        self.assertEqual(self.device(enroll, {"opt_in": True}, "x" * 43)[0], 401)
        starter = self.starter_token(agent)
        self.assertNotEqual(starter, agent)
        self.assertEqual(self.device(poll, {"ready": True}, agent)[0], 401)
        self.assertEqual(self.device("/device/v2/poll", {"ready": True, "allowed": []}, starter)[0], 401)
        self.assertEqual(self.device("/device/revoke", {}, starter)[0], 401)
        self.assertEqual(self.device(poll, {"ready": True, "command": "anything"}, starter)[0], 400)
        self.assertEqual(json.loads(self.device(poll, {"ready": True}, starter)[1]), {"start": None})
        page = self.http("GET", "/", headers=owner)[1]
        self.assertRegex(page, r'class="start-agent-button" aria-describedby="start-agent-main-why">Start Home Agent')
        self.assertNotIn(starter, page)
        self.assertEqual(self.form(start, id="b" * 32, valid_origin=False)[0], 403)
        self.assertEqual(self.http("POST", start, urlencode({"id": "b" * 32, "action": ""}), {
            "Origin": self.server.origin, "Content-Type": "application/x-www-form-urlencoded",
        })[0], 403)
        self.assertEqual(self.form(start, id="b" * 32)[0], 303)
        self.assertEqual(self.form(start, id="b" * 32)[0], 400)
        self.assertEqual(self.form(start, id="c" * 32)[0], 400)
        page = self.http("GET", "/", headers=owner)[1]
        self.assertIn("Request sent.", page)
        self.assertNotIn("Agent is online.", page)
        claim = json.loads(self.device(poll, {"ready": True}, starter)[1])
        self.assertEqual(set(claim), {"start"})
        self.assertRegex(claim["start"], r"^[A-Za-z0-9_-]{43}$")
        self.assertNotIn(claim["start"], page)
        self.assertEqual(json.loads(self.device(poll, {"ready": True}, starter)[1]), {"start": None})
        code, body = self.device("/device/v2/poll", {"ready": False, "allowed": []}, agent)
        self.assertEqual(code, 200)
        self.assertIsNone(json.loads(body)["job"])  # no ordinary desktop job
        self.assertIn("Agent is online.", self.http("GET", "/", headers=owner)[1])
        self.assertEqual(self.form(start, id="d" * 32)[0], 400)

    def test_start_agent_expiry_staleness_and_blocker_each_discard_pending_requests(self):
        agent = self.paired_token()
        starter = self.starter_token(agent)
        poll = "/device/starter/poll"

        def beat(ready=True):
            code, b = self.device(poll, {"ready": ready}, starter)
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(b), {"start": None})

        beat()
        self.assertEqual(self.form("/start-agent", id="b" * 32)[0], 303)
        beat(False)
        beat()
        self.assertEqual(self.form("/start-agent", id="c" * 32)[0], 303)
        self.now += 9  # past request expiry, but the previous heartbeat is still fresh
        beat()
        self.now += 6
        self.assertEqual(self.form("/start-agent", id="d" * 32)[0], 303)
        self.now += 5  # request is fresh, but the previous starter heartbeat went stale
        beat()
        self.now += 11
        self.assertEqual(self.form("/start-agent", id="e" * 32)[0], 400)
        beat()  # staleness must not replay the request

    def test_unexpired_ordinary_leases_block_owner_start_and_cancel_unclaimed_delivery(self):
        now = 2000.0
        for job_state in ("queued", "claimed"):
            for phase in ("owner submission", "starter delivery"):
                with self.subTest(job_state=job_state, phase=phase):
                    remote = Remote(":memory:", lambda: None, lambda: now)
                    try:
                        remote.pair()
                        remote.enroll()
                        remote.enroll_starter()
                        self.assertIsNone(remote.starter_poll(True))
                        self.assertFalse(remote.full_agent_online())
                        self.assertTrue(remote.starter_status()[0])
                        if phase == "starter delivery":
                            remote.request_starter()
                            self.assertIn("Request sent.", remote.starter_status()[1])

                        # Isolate the ordinary lease check from the full-agent heartbeat:
                        # seed exactly the normal job schema/lease that may outlive one.
                        with remote.db:
                            remote.db.execute("INSERT INTO job VALUES(?,?,?,?,?)",
                                              ("d" * 32, "detect-pc", now - 2, job_state, now + 1))
                        self.assertTrue(remote.busy())
                        if phase == "owner submission":
                            self.assertFalse(remote.starter_status()[0])
                            with self.assertRaises(ValueError):
                                remote.request_starter()
                        else:
                            self.assertIsNone(remote.starter_poll(True))
                            self.assertNotIn("Request sent.", remote.starter_status()[1])

                        # The exact lease boundary is no longer busy. Delivery stays
                        # canceled even after a new ready heartbeat restores eligibility.
                        with remote.db:
                            remote.db.execute("UPDATE job SET expires=?", (now,))
                        self.assertFalse(remote.busy())
                        self.assertIsNone(remote.starter_poll(True))
                        self.assertTrue(remote.starter_status()[0])
                        remote.request_starter()
                        self.assertRegex(remote.starter_poll(True), r"^[A-Za-z0-9_-]{43}$")
                    finally:
                        remote.db.close()

    def test_starter_credential_does_not_survive_a_legacy_pairing_replacement(self):
        remote = Remote(":memory:", lambda: None)
        self.addCleanup(remote.db.close)
        remote.pair()
        remote.enroll()
        starter = remote.enroll_starter()
        self.assertTrue(remote.starter_authorized(starter))
        # Older backends could update the device pairing without clearing the starter table.
        with remote.db:
            remote.db.execute("UPDATE device SET digest=? WHERE id=1", ("b" * 64,))
        self.assertIsNotNone(remote.db.execute("SELECT 1 FROM device_starter").fetchone())
        self.assertFalse(remote.starter_authorized(starter))

    def test_dashboard_restart_preserves_only_pristine_managed_enrollment_recovery(self):
        now = 2000
        for used in (False, True):
            with self.subTest(used=used), TemporaryDirectory() as temp:
                db = Path(temp) / "fixture.sqlite"
                before = Remote(db, lambda: None, lambda: now)
                try:
                    before.pair()
                    agent = before.enroll()
                    starter = before.enroll_starter(managed=True)
                    if used:
                        self.assertIsNone(before.starter_poll(False))
                finally:
                    before.db.close()
                after = Remote(db, lambda: None, lambda: now)
                try:
                    self.assertTrue(after.authorized(agent))
                    self.assertTrue(after.starter_authorized(starter))
                    self.assertEqual(after.retire_unclaimed_managed_starter(), not used)
                    self.assertEqual(after.starter_authorized(starter), used)
                    self.assertTrue(after.authorized(agent))
                finally:
                    after.db.close()

    def test_dashboard_restart_does_not_replay_a_pending_start(self):
        now = 2000
        with TemporaryDirectory() as temp:
            db = Path(temp) / "fixture.sqlite"
            before = Remote(db, lambda: None, lambda: now)
            try:
                before.pair()
                before.enroll()
                starter = before.enroll_starter()
                self.assertIsNone(before.starter_poll(True))
                before.request_starter()
                self.assertIn("Request sent.", before.starter_status()[1])
            finally:
                before.db.close()
            after = Remote(db, lambda: None, lambda: now)
            try:
                self.assertTrue(after.starter_authorized(starter))
                self.assertFalse(after.starter_status()[0])
                self.assertIsNone(after.starter_poll(True))
                self.assertTrue(after.starter_status()[0])
            finally:
                after.db.close()

    def test_start_agent_revoke_and_repair_discard_old_credential_and_request(self):
        agent = self.paired_token()
        old = self.starter_token(agent)
        poll = "/device/starter/poll"
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 200)
        self.assertEqual(self.form("/start-agent", id="b" * 32)[0], 303)
        self.assertEqual(self.device("/device/starter/revoke", {}, old)[0], 200)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 401)
        old = self.starter_token(agent)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 200)
        self.assertEqual(self.form("/start-agent", id="c" * 32)[0], 303)
        replaced = self.paired_token(form_id="d" * 32)
        self.assertEqual(self.device(poll, {"ready": True}, old)[0], 401)
        self.assertEqual(self.device("/device/starter/enroll", {"opt_in": True}, agent)[0], 401)
        new = self.starter_token(replaced)
        self.assertEqual(json.loads(self.device(poll, {"ready": True}, new)[1]), {"start": None})

    def test_play_requires_owner_local_option_and_v2_heartbeat(self):
        token = self.paired_token()
        allowed = {"ready": True, "allowed": ["open-steam", "apply-profile", "do-all"]}
        self.assertEqual(self.device("/device/poll", allowed, token)[0], 400)
        self.assertEqual(self.device("/device/v2/poll", allowed, "x" * 43)[0], 401)
        invalid = {"ready": True, "allowed": ["apply-profile", "apply-profile"]}
        self.assertEqual(self.device("/device/v2/poll", invalid, token)[0], 400)
        self.assertEqual(self.play_form("apply-profile", "FabMode")[0], 400)
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        preview = self.http("GET", "/?view=play", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn('id="play-profile-name" required>', preview)
        self.assertIn('value="apply-profile">Apply profile', preview)
        self.assertIn('value="do-all" disabled>Do All', preview)
        self.assertIn('value="logfc" disabled>logFc', preview)
        self.assertEqual(self.play_form("apply-profile", "FabMode", valid_origin=False)[0], 403)
        self.assertEqual(self.play_form("apply-profile", "UnknownMode")[0], 400)
        self.assertEqual(self.play_form("apply-profile", "https://invalid.test/something")[0], 400)
        self.assertEqual(self.play_form("apply-profile", "FabMode", extras={"revision": "999"})[0], 400)
        self.assertEqual(self.play_form("apply-profile", "FabMode", job_id="z" * 32)[0], 400)
        self.assertEqual(self.play_form("do-all", "FabMode")[0], 400)
        self.assertEqual(self.play_form("apply-graphics", "FabMode")[0], 400)
        self.assertEqual(self.play_lookups, [])
        self.assertEqual(self.device("/device/poll", {"ready": True, "allowed": ["open-steam"]}, token)[0], 200)
        self.assertEqual(self.play_form("apply-profile", "FabMode")[0], 400)
        self.assertEqual(self.play_lookups, [])

    def session_form(self, action, job_id, close_id=None, *, owner=True, same_origin=True, extra=None):
        fields = {"id": job_id, "action": action}
        if close_id is not None:
            fields["close_id"] = close_id
        fields.update(extra or {})
        return self.http("POST", "/session-action", urlencode(fields), {
            "Tailscale-User-Login": self.server.owner if owner else "other@example.test",
            "Origin": self.server.origin if same_origin else "https://outside.test",
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        })

    def test_session_controls_stay_opt_in_and_separate_from_launchers(self):
        token = self.paired_token()
        v2 = "/device/v2/poll"
        owner = {"Tailscale-User-Login": self.server.owner}
        allowed = {"ready": True, "allowed": ["close-cs2", "end-cs2"]}
        self.assertEqual(self.device("/device/poll", allowed, token)[0], 400)
        legacy = json.loads(self.device(v2, {"ready": True, "allowed": ["open-steam"]}, token)[1])
        self.assertIs(legacy["session_controls_v1"], True)
        self.assertEqual(self.session_form("close-cs2", "a" * 43)[0], 400)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertRegex(page, r'value="close-cs2"[^>]+disabled')
        self.assertIn('disabled>Sign out of FACEIT Anti-Cheat', page)
        self.assertNotIn('value="end-cs2"', page)
        self.assertNotIn('value="close-cs2"', self.http("GET", "/", headers=owner)[1])
        self.assertNotIn('value="close-cs2"', self.http("GET", "/?view=settings", headers=owner)[1])
        self.assertEqual(self.device(v2, allowed, token)[0], 200)
        self.assertEqual(self.session_form("close-cs2", "a" * 43, owner=False)[0], 403)
        self.assertEqual(self.session_form("close-cs2", "a" * 43, same_origin=False)[0], 403)
        self.assertEqual(self.form("/action", "close-cs2")[0], 400)
        self.assertEqual(self.play_form("close-cs2", "FabMode")[0], 400)
        self.assertEqual(self.session_form("close-cs2", "a" * 43, extra={"pid": "123"})[0], 400)
        self.assertEqual(self.session_form("faceit-ac-sign-out", "a" * 43)[0], 400)
        self.assertEqual(self.session_form("close-cs2", "a" * 43)[0], 200)
        self.assertEqual(self.session_form("close-cs2", "a" * 43)[0], 200)
        self.assertEqual(self.session_form("close-cs2", "b" * 43)[0], 400)
        self.assertEqual(json.loads(self.device(v2, allowed, token)[1])["job"],
                         {"id": "a" * 43, "action": "close-cs2", "profile": None, "revision": None})
        self.assertEqual(self.device("/device/result", {"id": "a" * 43, "result": "cs2_closed"}, token)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": "a" * 43, "result": "cs2_ended"}, token)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": "a" * 43, "result": "cs2_closed"}, token)[0], 200)
        page = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("CS2 closed", page)
        self.assertIn("Cafe did not act on Steam or FACEIT", page)
        self.assertEqual(self.session_form("close-cs2", "b" * 43)[0], 400)
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])

    def test_shutdown_requires_confirmation_fresh_opt_in_and_idle(self):
        token = self.paired_token()
        v2 = "/device/v2/poll"
        owner = {"Tailscale-User-Login": self.server.owner}
        allowed = {"ready": True, "allowed": ["shutdown-pc", "close-cs2"]}
        job_id = "S" * 43
        confirm = {"confirm": "shutdown"}
        self.assertEqual(self.device("/device/poll", allowed, token)[0], 400)
        self.assertTrue(json.loads(self.device(v2, {"ready": True, "allowed": []}, token)[1])["shutdown_v1"])
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 400)
        self.device(v2, allowed, token)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn("Shut down gaming PC", page)
        match = re.search(r'name="confirm" value="([0-9]+\.[0-9a-f]{64})" required', page)
        self.assertIsNotNone(match)
        confirm = {"confirm": match[1]}
        self.assertIn("Confirm shutdown", page)
        self.assertIn('<button type="reset">Cancel</button>', page)
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])  # Opening/canceling queues nothing.
        for view in ("home", "settings"):
            self.assertNotIn('value="shutdown-pc"', self.http("GET", "/?view=" + view, headers=owner)[1])
        self.assertEqual(self.form("/action", "shutdown-pc")[0], 400)
        self.assertEqual(self.play_form("shutdown-pc", "FabMode")[0], 400)
        self.assertEqual(self.session_form("shutdown-pc", job_id)[0], 400)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra={"confirm": "no"})[0], 400)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra={"confirm": "shutdown", "args": "/f"})[0], 400)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm, owner=False)[0], 403)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm, same_origin=False)[0], 403)
        self.now += 16
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 400)
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("close-cs2", "C" * 43)[0], 200)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 400)
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 400)
        self.device("/device/v2/result", {"id": "C" * 43, "result": "cs2_closed"}, token)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 200)
        self.assertEqual(self.session_form("shutdown-pc", job_id, extra=confirm)[0], 200)
        self.assertEqual(self.session_form("shutdown-pc", "D" * 43, extra=confirm)[0], 400)
        self.assertEqual(json.loads(self.device(v2, allowed, token)[1])["job"],
                         {"id": job_id, "action": "shutdown-pc", "profile": None, "revision": None})
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])
        self.assertEqual(self.device("/device/result", {"id": job_id, "result": "shutdown_requested"}, token)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": job_id, "result": "completed"}, token)[0], 400)
        receipt = {"id": job_id, "result": "shutdown_requested"}
        self.assertEqual(self.device("/device/v2/result", receipt, token)[0], 200)
        self.assertEqual(self.device("/device/v2/result", receipt, token)[0], 200)
        self.assertEqual(self.session_form("shutdown-pc", "D" * 43, extra=confirm)[0], 400)
        self.now += 20
        activity = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("Shutdown requested", activity)
        self.assertIn("PC being off is not confirmed", activity)
        self.assertIn('data-last-status="Shutdown requested"', self.http("GET", "/?view=play", headers=owner)[1])

    def test_shutdown_revocation_and_lost_claim_never_replay(self):
        token = self.paired_token()
        v2 = "/device/v2/poll"
        owner = {"Tailscale-User-Login": self.server.owner}
        allowed = {"ready": True, "allowed": ["shutdown-pc"]}
        confirm = {"confirm": "shutdown"}
        first, second = "A" * 43, "B" * 43
        self.device(v2, allowed, token)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        confirm = {"confirm": re.search(r'name="confirm" value="([^"]+)" required', page)[1]}
        self.assertEqual(self.session_form("shutdown-pc", first, extra=confirm)[0], 200)
        # Revoked local opt-in or newly running CS2 removes the advertised capability.
        self.assertIsNone(json.loads(self.device(v2, {"ready": True, "allowed": []}, token)[1])["job"])
        self.now += 121
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("shutdown-pc", second, extra=confirm)[0], 400)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        confirm = {"confirm": re.search(r'name="confirm" value="([^"]+)" required', page)[1]}
        self.assertEqual(self.session_form("shutdown-pc", second, extra=confirm)[0], 200)
        self.assertEqual(json.loads(self.device(v2, allowed, token)[1])["job"]["id"], second)
        self.now += 61  # No result arrives: agent disconnected after pickup.
        self.assertIn("Loss of contact does not prove the PC is off",
                      self.http("GET", "/?view=activity", headers=owner)[1])
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])
        self.assertEqual(self.session_form("shutdown-pc", second, extra=confirm)[0], 200)
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])
        self.assertEqual(self.session_form("shutdown-pc", "D" * 43, extra=confirm)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": second, "result": "shutdown_requested"}, token)[0], 400)
        # An older controller's confirmation cannot act on a newly paired PC.
        token = self.paired_token("b" * 32)
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("shutdown-pc", "R" * 43, extra=confirm)[0], 400)

    def test_confirmed_force_is_bound_to_one_recent_close(self):
        token = self.paired_token()
        v2, receipt = "/device/v2/poll", "/device/v2/result"
        allowed = {"ready": True, "allowed": ["close-cs2", "end-cs2"]}
        no_force = {"ready": True, "allowed": ["close-cs2"]}
        close, force = "a" * 43, "f" * 43
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("end-cs2", force)[0], 400)
        self.assertEqual(self.session_form("end-cs2", force, close)[0], 400)
        self.assertEqual(self.session_form("close-cs2", close)[0], 200)
        self.device(v2, allowed, token)
        self.assertEqual(self.device(receipt, {"id": close, "result": "cs2_close_unconfirmed"}, token)[0], 200)
        self.device(v2, no_force, token)
        self.assertEqual(self.session_form("end-cs2", force, close)[0], 400)
        self.device(v2, allowed, token)
        owner = {"Tailscale-User-Login": self.server.owner}
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn("can disconnect you from a match", page)
        self.assertIn('name="close_id" value="' + close + '"', page)
        self.assertEqual(self.session_form("end-cs2", force, "x" * 43)[0], 400)
        self.assertEqual(self.session_form("end-cs2", force, close)[0], 200)
        self.assertEqual(self.session_form("end-cs2", "b" * 43, close)[0], 400)
        self.assertEqual(json.loads(self.device(v2, allowed, token)[1])["job"],
                         {"id": force, "action": "end-cs2", "profile": None, "revision": None, "close_id": close})
        result = {"id": force, "result": "cs2_target_changed"}
        self.assertEqual(self.device(receipt, result, token)[0], 200)
        self.assertEqual(self.device(receipt, result, token)[0], 200)
        self.assertEqual(self.session_form("end-cs2", "b" * 43, close)[0], 400)
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])
        self.assertNotIn('value="end-cs2"', self.http("GET", "/?view=play", headers=owner)[1])

    def test_force_expires_even_while_queued_and_never_carries_to_new_pairing(self):
        token = self.paired_token()
        v2, receipt = "/device/v2/poll", "/device/v2/result"
        allowed = {"ready": True, "allowed": ["close-cs2", "end-cs2"]}
        close, force = "a" * 43, "f" * 43
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("close-cs2", close)[0], 200)
        self.device(v2, allowed, token)
        self.assertEqual(self.device(receipt, {"id": close, "result": "cs2_close_unconfirmed"}, token)[0], 200)
        self.now += 59
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("end-cs2", force, close)[0], 200)
        self.now += 1
        self.assertIsNone(json.loads(self.device(v2, allowed, token)[1])["job"])
        self.assertEqual(self.session_form("end-cs2", "d" * 43, close)[0], 400)
        token = self.paired_token("b" * 32)
        self.device(v2, allowed, token)
        self.assertEqual(self.session_form("end-cs2", "c" * 43, close)[0], 400)

    def test_do_all_keeps_one_claim_and_uses_authenticated_progress_and_stop(self):
        token = self.paired_token()
        allowed = {"ready": True, "allowed": ["do-all", "logfc", "apply-profile", "apply-graphics", "play-exec"]}
        job_id = "W" * 43
        path = "/device/v2/do-all-progress"
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
        self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "R" * 43)[0], 400)
        claim = json.loads(self.device("/device/v2/poll", allowed, token)[1])["job"]
        self.assertEqual((claim["id"], claim["action"], claim["profile"]), (job_id, "do-all", "FabMode"))
        self.assertIsNone(json.loads(self.device("/device/v2/poll", allowed, token)[1])["job"])
        self.assertEqual(self.device(path, {"id": job_id, "stage": 1}, "x" * 43)[0], 401)
        self.assertEqual(self.device(path, {"id": job_id, "stage": 5}, token)[0], 400)
        self.assertEqual(json.loads(self.device(path, {"id": job_id, "stage": 1}, token)[1]), {"stop": False, "do_all_reason_v1": True, "do_all_detail_v1": True, "do_all_outcomes_v1": True})
        owner = {"Tailscale-User-Login": self.server.owner, "Origin": self.server.origin,
                 "Content-Type": "application/x-www-form-urlencoded"}
        activity = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("Verifying FACEIT session", activity)
        self.assertIn("Stop Do All", activity)
        form = urlencode({"action": "", "id": job_id})
        self.assertEqual(self.http("POST", "/do-all-stop", form, {**owner, "Origin": "https://outside.test"})[0], 403)
        self.assertEqual(self.http("POST", "/do-all-stop", form, owner)[0], 303)
        self.assertEqual(json.loads(self.device(path, {"id": job_id, "stage": 0}, token)[1]), {"stop": True, "do_all_reason_v1": True, "do_all_detail_v1": True, "do_all_outcomes_v1": True})
        self.assertEqual(self.play_form("apply-profile", "FabMode", "R" * 43)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": job_id, "result": "interrupted"}, token)[0], 200)
        activity = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("Last step: Verifying FACEIT session", activity)
        self.assertNotIn("Stop Do All", activity)
        self.assertEqual(self.device(path, {"id": job_id, "stage": 2}, token)[0], 400)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "R" * 43)[0], 303)

    def test_long_do_all_progress_is_not_an_idle_readiness_heartbeat(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        allowed = {"ready": True, "allowed": ["do-all", "logfc", "apply-profile",
                                              "apply-graphics", "play-exec"]}
        job_id = "S" * 43
        progress = "/device/v2/do-all-progress"
        detail = {"id": job_id, "stage": 1, "detail": "waiting_faceit_ac"}
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        self.now += 16
        self.assertEqual(self.device(progress, detail, "x" * 43)[0], 401)
        _, page = self.http("GET", "/", headers=owner)
        self.assertNotIn("<h2 data-home-headline>Cafe working</h2>", page)
        self.assertIn("The Home Agent has not checked in recently.", page)
        self.assertEqual(self.device(progress, detail, token)[0], 200)
        self.now += 7
        _, page = self.http("GET", "/", headers=owner)
        self.assertIn("<h2 data-home-headline>Cafe working</h2>", page)
        self.assertIn("Last progress 7 sec ago.", page)
        self.assertIn("Last seen 23 sec ago", page)
        self.assertNotIn("The Home Agent has not checked in recently.", page)
        self.assertNotIn(">PC ready</p>", page)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "T" * 43)[0], 400)
        self.assertEqual(self.form("/wake", id="N" * 32)[0], 400)
        self.assertEqual(self.wakes, 0)

        self.now += 9
        _, page = self.http("GET", "/", headers=owner)
        self.assertNotIn("<h2 data-home-headline>Cafe working</h2>", page)
        self.assertIn("No recent job progress. Windows may still be working.", page)
        # A stage-only legacy tick still shows that Windows is in contact.
        self.assertEqual(self.device(progress, {"id": job_id, "stage": 1}, token)[0], 200)
        _, page = self.http("GET", "/", headers=owner)
        self.assertIn("<h2 data-home-headline>Cafe working</h2>", page)
        self.assertIn("Waiting for FACEIT Anti-Cheat", page)
        self.now = 1390
        self.assertEqual(self.device(progress, detail, token)[0], 400)
        _, page = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("Outcome unknown", page)
        self.assertNotIn("Last progress", page)

    def test_play_hints_are_fixed_authenticated_display_only_and_cleared(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        path = "/device/v2/poll"

        def poll(reason, *, ready=True, auth=token, route=path, allowed=()):
            return self.http("POST", route, json.dumps({"ready": ready, "allowed": list(allowed)}),
                             {"Content-Type": "application/json", "Authorization": "Bearer " + auth,
                              "X-Cafe-Play-Blocker": reason})[0]

        self.assertEqual(poll("desktop_locked", auth="x" * 43), 401)
        self.assertEqual(poll("desktop_locked"), 200)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn("Unlock the Windows desktop", page)
        self.assertIn('aria-describedby="play-apply-profile-why"', page)
        self.assertNotIn("Enable this action", page)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "x" * 43)[0], 400)
        self.assertEqual(poll("Config: C:/Private"), 200)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn("Play availability was not reported", page)
        self.assertNotIn("C:/Private", page)
        self.assertEqual(poll("launcher_missing", ready=False), 200)
        self.assertIn("cannot find the paired launcher", self.http("GET", "/?view=play", headers=owner)[1])
        self.assertEqual(poll("do_all_incompatible", allowed=("apply-profile",)), 200)
        page = self.http("GET", "/?view=play", headers=owner)[1]
        self.assertIn("Update the paired Cafe launcher on Windows to use Do All.", page)
        self.assertIn("Enable this action in Home PC Remote Control on Windows.", page)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "y" * 43)[0], 303)
        self.assertEqual(poll("desktop_locked", route="/device/poll"), 200)
        self.assertNotIn("Unlock the Windows desktop", self.http("GET", "/?view=play", headers=owner)[1])

    def test_do_all_confirmed_step_evidence_and_steam_blockers(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        available = {"ready": True, "allowed": ["do-all", "logfc", "apply-profile", "apply-graphics", "play-exec"]}
        poll, result = "/device/v2/poll", "/device/v2/result"
        ids = ["f" * 43, "g" * 43, "h" * 43, "i" * 43]
        self.assertEqual(self.device(poll, available, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "FabMode", ids[0])[0], 303)
        self.assertEqual(self.device(poll, available, token)[0], 200)
        for bad in ("X", "8", "01", 1, None, "raw path"):
            self.assertEqual(self.device(result, {"id": ids[0], "result": "partial", "steps": bad}, token)[0], 400)
        self.assertEqual(self.device(result, {"id": ids[0], "result": "partial", "steps": "1"}, token)[0], 200)
        activity = "/?view=activity"
        page = self.http("GET", activity, headers=owner)[1]
        self.assertIn("Profile applied. Do All only partially completed.", page)
        self.assertNotIn("Game graphics applied.", page)
        self.assertNotIn(ids[0], page)

        for job_id, reason, state in ((ids[1], "steam_sign_in", "skipped"),
                                      (ids[2], "steam_launch_unconfirmed", "interrupted")):
            self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
            self.assertEqual(self.device(poll, available, token)[0], 200)
            self.assertEqual(self.device(result, {"id": job_id, "result": state, "reason": reason, "steps": "1"}, token)[0], 400)
            self.assertEqual(self.device(result, {"id": job_id, "result": state, "reason": reason, "steps": "0"}, token)[0], 200)
        page = self.http("GET", activity, headers=owner)[1]
        self.assertIn("Steam is open but no signed-in session was found.", page)
        self.assertIn("Cafe could not confirm that Steam opened.", page)
        self.assertIn("No FACEIT, profile, graphics, or CS2 launch steps ran.", page)
        self.assertNotIn("steam_launch_unconfirmed", page)

        self.assertEqual(self.play_form("apply-profile", "FabMode", ids[3])[0], 303)
        self.assertEqual(self.device(poll, available, token)[0], 200)
        self.assertEqual(self.device(result, {"id": ids[3], "result": "completed", "steps": "1"}, token)[0], 400)
        self.assertEqual(self.device(result, {"id": ids[3], "result": "completed"}, token)[0], 200)

    def test_do_all_terminal_reason_is_fixed_private_and_requires_a_v2_claim(self):
        token = self.paired_token()
        allowed = {"ready": True, "allowed": ["do-all", "logfc", "apply-profile", "apply-graphics", "play-exec"]}
        job_id = "J" * 43
        path = "/device/v2/result"
        valid = {"id": job_id, "result": "skipped", "reason": "faceit_manual_timeout"}
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "FabMode", job_id)[0], 303)
        self.assertEqual(self.device(path, valid, token)[0], 400)  # queued, not claimed
        self.assertEqual(json.loads(self.device("/device/v2/poll", allowed, token)[1])["job"]["id"], job_id)
        for unauth in ("", "x" * 43):
            self.assertEqual(self.device(path, valid, unauth)[0], 401)
        self.assertEqual(self.http("POST", path, json.dumps(valid), {"Content-Type": "application/json"})[0], 401)
        for invalid in ("FACEIT_MANUAL_TIMEOUT", "arbitrary user content", None, 1):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.device(path, {**valid, "reason": invalid}, token)[0], 400)
        self.assertEqual(self.device("/device/result", valid, token)[0], 400)
        self.assertEqual(self.device(path, valid, token)[0], 200)
        self.assertEqual(self.device(path, valid, token)[0], 200)
        self.assertEqual(self.device(path, {**valid, "reason": "faceit_wrong_account"}, token)[0], 400)
        self.assertEqual(self.device(path, {"id": job_id, "result": "skipped"}, token)[0], 400)
        activity_path = "/?view=activity"
        self.assertEqual(self.http("GET", activity_path)[0], 403)
        private = self.http("GET", activity_path, headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("Cafe stopped waiting for manual FACEIT sign-in", private)
        self.assertNotIn("arbitrary user content", private)
        self.assertNotIn("faceit_manual_timeout", private)
        next_id = "K" * 43
        self.assertEqual(self.play_form("apply-profile", "FabMode", next_id)[0], 303)
        self.assertEqual(json.loads(self.device("/device/v2/poll", allowed, token)[1])["job"]["id"], next_id)
        self.assertEqual(self.device(path, {**valid, "id": next_id}, token)[0], 400)
        self.assertEqual(self.device(path, {"id": next_id, "result": "completed"}, token)[0], 200)

    def test_detail_tracks_current_job_across_views_and_summarizes_without_guessing(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        allowed = {"ready": True, "allowed": ["open-steam", "do-all", "logfc",
                                              "apply-profile", "apply-graphics", "play-exec"]}
        claim_path = "/device/v2/poll"
        progress = "/device/v2/do-all-progress"
        result = "/device/v2/result"
        job_id = "v" * 43
        self.assertEqual(self.device(claim_path, allowed, token)[0], 200)
        self.assertEqual(self.play_form("do-all", "ArliMode", job_id)[0], 303)
        _, queued = self.http("GET", "/", headers=owner)
        self.assertIn("Waiting for the Home Agent", queued)
        self.assertNotIn("Steam opened and sign-in was confirmed.", queued)
        self.assertEqual(self.device(progress, {"id": job_id, "stage": 0, "detail": "opening_steam"}, token)[0], 400)
        self.assertEqual(json.loads(self.device(claim_path, allowed, token)[1])["job"]["id"], job_id)
        for detail in (None, [], "raw C:/private", "waiting_faceit_ac"):
            self.assertEqual(self.device(progress, {"id": job_id, "stage": 0, "detail": detail}, token)[0], 400)
        self.assertEqual(self.device(progress, {"id": job_id, "stage": 0, "detail": "steam_ready_after_launch"}, token)[0], 200)
        self.assertEqual(self.device(progress, {"id": job_id, "stage": 1, "detail": "waiting_faceit_ac"}, token)[0], 200)
        # Old plain ticks (including lower stages) do not remove the latest useful report.
        for stage in (0, 1):
            self.assertEqual(self.device(progress, {"id": job_id, "stage": stage}, token)[0], 200)
        for view in ("home", "play", "activity", "settings"):
            code, page = self.http("GET", "/?view=" + view, headers=owner)
            self.assertEqual(code, 200)
            self.assertIn("Waiting for FACEIT Anti-Cheat", page)
            self.assertIn("Do All · ArliMode", page)
            self.assertIn("Stop Do All", page)
            self.assertIn('data-refresh="2"', page)
        self.assertEqual(self.device(result, {"id": job_id, "result": "failed",
                                             "reason": "faceit_ac_not_connected"}, token)[0], 200)
        _, page = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("Steam opened and sign-in was confirmed.", page)
        self.assertIn("FACEIT Anti-Cheat was not connected.", page)
        self.assertIn("Profile and graphics were not changed", page)
        self.assertIn("<summary>Show diagnostics</summary>", page)
        self.assertNotIn(job_id, page)
        self.assertNotIn("Stop Do All", page)
        # An older client can report a late partial AC check without claiming nothing changed.
        other = "u" * 43
        self.assertEqual(self.play_form("do-all", "FabMode", other)[0], 303)
        self.assertEqual(self.device(claim_path, allowed, token)[0], 200)
        self.assertEqual(self.device(progress, {"id": other, "stage": 3}, token)[0], 200)
        self.assertEqual(self.device(result, {"id": other, "result": "partial",
                                             "reason": "faceit_ac_not_connected"}, token)[0], 200)
        _, page = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("Earlier steps may have changed settings.", page)
        self.assertEqual(page.count("Steam opened and sign-in was confirmed."), 1)
        self.assertEqual(page.count("Profile and graphics were not changed"), 1)

    def test_inline_jobs_stay_on_page_and_use_activity_result_for_exact_id(self):
        token = self.paired_token()
        caps = ["detect-pc", "apply-profile"]
        self.assertEqual(self.device("/device/v2/poll", {"ready": True, "allowed": caps}, token)[0], 200)
        owner = {"Tailscale-User-Login": self.server.owner, "Origin": self.server.origin,
                 "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        job_id = secrets.token_urlsafe(32)
        data = urlencode({"action": "detect-pc", "id": job_id})
        self.assertEqual(self.http("POST", "/action", data, {**owner, "Origin": "https://outside.test"})[0], 403)
        code, body = self.http("POST", "/action", data, owner)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
        self.assertEqual(self.http("POST", "/action", data, owner)[0], 200)
        for route in ("/", "/?view=play", "/?view=activity"):
            code, page = self.http("GET", route, headers={**owner, "X-Cafe-Receipts": job_id})
            self.assertEqual(code, 200)
            self.assertIn(f'data-receipt="{job_id}" data-done="false">Queued</span>', page)
        code, claim = self.device("/device/v2/poll", {"ready": True, "allowed": caps}, token)
        self.assertEqual((code, json.loads(claim)["job"]["id"]), (200, job_id))
        code, rejected = self.http("POST", "/play-action", urlencode(
            {"action": "apply-profile", "id": secrets.token_urlsafe(32), "profile": "FabMode"}), owner)
        self.assertEqual(code, 400)
        self.assertIn("pending action", json.loads(rejected)["error"])
        self.assertEqual(self.device("/device/v2/result", {"id": job_id, "result": "detected_steam"}, token)[0], 200)
        _, home = self.http("GET", "/", headers={**owner, "X-Cafe-Receipts": job_id})
        self.assertIn(f'data-receipt="{job_id}" data-done="true">Steam found</span>', home)
        self.assertIn('data-control-status="detect-pc"', home)
        _, ordinary = self.http("GET", "/", headers=owner)
        self.assertNotIn(job_id, ordinary)
        self.assertEqual(self.http("GET", "/", headers={"X-Cafe-Receipts": job_id})[0], 403)
        code, idle = self.device("/device/v2/poll", {"ready": True, "allowed": caps}, token)
        self.assertIsNone(json.loads(idle)["job"])

    def test_job_timings_are_private_separate_and_negotiated(self):
        token = self.paired_token()
        ready = {"ready": True, "allowed": ["detect-pc"]}
        self.assertEqual(json.loads(self.device("/device/v2/poll", ready, token)[1]), {"job": None, "session_controls_v1": True, "shutdown_v1": True})
        self.assertEqual(self.form("/action", "detect-pc")[0], 303)
        self.now += 1.25
        _, picked = self.device("/device/v2/poll", ready, token)
        job_id = json.loads(picked)["job"]["id"]
        self.assertIs(json.loads(picked)["timing_v1"], True)
        owner = {"Tailscale-User-Login": self.server.owner}
        _, live = self.http("GET", "/?view=activity", headers={**owner, "X-Cafe-Receipts": job_id})
        self.assertIn("ProDesk queue to pickup: 1250 ms", live)
        self.assertNotIn("result recorded", live)
        self.assertIn('data-done="false" data-claimed=true', live)
        payload = {"id": job_id, "result": "detected_steam"}
        timing = {"preflight_ms": 7, "worker_ms": 125}
        for bad in (None, {"worker_ms": True, "preflight_ms": 7}, {"worker_ms": 600001, "preflight_ms": 7},
                    {"worker_ms": -1, "preflight_ms": 7}, {"worker_ms": 125, "preflight_ms": "7"},
                    {**timing, "windows_clock": 912345678}):
            self.assertEqual(self.device("/device/v2/result", {**payload, "timing": bad}, token)[0], 400)
        self.assertEqual(self.device("/device/result", {**payload, "timing": timing}, token)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {**payload, "timing": timing}, "x"*43)[0], 401)
        self.now += 0.5
        self.assertEqual(self.device("/device/v2/result", {**payload, "timing": timing}, token)[0], 200)
        _, done = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("ProDesk pickup to result recorded: 500 ms", done)
        self.assertIn("Windows preflight before action worker: 7 ms", done)
        self.assertIn("Windows action worker (not app ready): 125 ms", done)
        self.assertNotIn(job_id, done)
        self.assertEqual(self.http("GET", "/?view=activity")[0], 403)

    def test_job_timing_does_not_infer_action_start_or_result(self):
        token = self.paired_token()
        ready = {"ready": True, "allowed": ["detect-pc"]}
        self.device("/device/poll", ready, token)
        self.assertEqual(self.form("/action", "detect-pc")[0], 303)
        self.now += 1
        _, picked = self.device("/device/poll", ready, token)
        self.assertNotIn("timing_v1", json.loads(picked))
        job_id = json.loads(picked)["job"]["id"]
        self.now -= 2  # ProDesk clock moved backward.
        code, _ = self.device("/device/result", {"id": job_id, "result": "detected_steam"}, token)
        self.assertEqual(code, 200)
        owner = {"Tailscale-User-Login": self.server.owner}
        _, done = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("ProDesk queue to pickup: 1000 ms", done)
        self.assertNotIn("result recorded", done)
        self.assertIn("Windows action timing not reported.", done)
        self.assertNotIn("Windows action worker", done)
        self.assertEqual(self.form("/action", "detect-pc", id="e"*32)[0], 303)
        self.now += 13
        _, expired = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("Expired before start", expired)
        self.assertEqual(expired.count("ProDesk queue to pickup:"), 1)

    def test_inline_power_receipt_matches_the_latest_wake_without_hiding_controls(self):
        token = self.paired_token()
        self.device("/device/poll", {"ready": False, "allowed": []}, token)
        owner = {"Tailscale-User-Login": self.server.owner, "Origin": self.server.origin,
                 "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}
        code, body = self.http("POST", "/wake", urlencode({"action": "", "id": secrets.token_urlsafe(24)}), owner)
        self.assertEqual(code, 200)
        receipt = json.loads(body)["receipt"]
        _, page = self.http("GET", "/", headers={**owner, "X-Cafe-Receipts": receipt})
        self.assertIn(f'data-receipt="{receipt}"', page)
        self.assertIn('data-control-status="wake"', page)
        self.assertEqual(self.wakes, 1)

    def test_fixed_power_slot_tracks_agent_readiness_without_moving_into_shortcuts(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        token = self.paired_token()
        self.assertEqual(self.device("/device/poll", {"ready": True, "allowed": []}, token)[0], 200)
        _, page = self.http("GET", "/", headers=owner)
        self.assertIn('<p class="pc-ready">PC ready</p>', page)
        self.assertNotIn('action="/wake"', page)
        self.now += 16
        _, page = self.http("GET", "/", headers=owner)
        before_pins = page.split("<h2>Pinned controls</h2>", 1)[0]
        power = before_pins.split('id="home-power"', 1)[1]
        self.assertIn('action="/wake"', power)
        self.assertIn('<button class="wake-button" data-inline-action="wake">Power on</button>', power)
        self.assertEqual(page.count('action="/wake"'), 1)
        self.assertNotIn("PC ready</p>", page)
        self.assertEqual(self.wakes, 0)

    def test_preferences_are_shared_explicit_and_do_not_queue_actions(self):
        owner = {"Tailscale-User-Login": self.server.owner, "Origin": self.server.origin,
                 "Content-Type": "application/x-www-form-urlencoded"}
        fields = {"id": "C" * 32, "profile": "ArliMode", "pin1": "do-all", "pin2": "open-cafe", "pin3": ""}
        self.assertEqual(self.http("POST", "/preferences", urlencode(fields), {**owner, "Origin": "https://bad.test"})[0], 403)
        for key, bad in (("profile", "<script>"), ("pin2", "do-all"), ("pin2", "anything"), ("pin2", "wake")):
            invalid = {**fields, key: bad, "id": secrets.token_urlsafe(24)}
            self.assertEqual(self.http("POST", "/preferences", urlencode(invalid), owner)[0], 400)
        self.assertEqual(self.http("POST", "/preferences", urlencode(fields), owner)[0], 303)
        self.assertEqual(self.http("POST", "/preferences", urlencode(fields), owner)[0], 400)
        _, home = self.http("GET", "/", headers=owner)
        self.assertIn("Do All · ArliMode", home)
        power, controls = home.split('id="home-controls"', 1)
        self.assertIn('id="home-power"', power)
        self.assertIn(">Power on</button>", power)
        self.assertEqual(home.count('action="/wake"'), 1)
        self.assertIn("Open Cafe", controls.split("Other controls", 1)[0])
        self.assertNotIn(">Power on</button>", controls)
        _, settings = self.http("GET", "/?view=settings", headers=owner)
        self.assertNotIn('<option value="wake"', settings)
        self.assertIn("Pair a Windows PC in Settings first.", home)
        _, play = self.http("GET", "/?view=play", headers=owner)
        self.assertIn('<option value="ArliMode" selected>', play)
        _, activity = self.http("GET", "/?view=activity", headers=owner)
        self.assertIn("No recent jobs recorded.", activity)
        self.assertEqual(self.wakes, 0)

    def test_freshness_has_specific_copy_and_does_not_infer_sign_in(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        state = {"ready": False, "allowed": ["open-steam"]}
        self.assertEqual(self.device("/device/v2/poll", state, token)[0], 200)
        _, page = self.http("GET", "/?view=play", headers=owner)
        self.assertIn("checked in but is not ready", page)
        self.now += 125
        _, page = self.http("GET", "/?view=play", headers=owner)
        self.assertIn("Last seen 2 min ago", page)
        self.assertIn("No recent Home Agent check-in", page)
        self.assertNotIn("Windows is signed out", page)

    def test_about_uses_only_authenticated_bounded_poll_metadata(self):
        token = self.paired_token()
        owner = {"Tailscale-User-Login": self.server.owner}
        state = json.dumps({"ready": False, "allowed": ["open-steam"]})
        route = "/device/v2/poll"
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json",
                   "X-Cafe-Agent-Build": "abc012def345", "X-Cafe-Agent-Release": "2026.12.18.10",
                   "X-Cafe-Agent-Readiness": "paused"}
        self.assertEqual(self.http("POST", route, state, {**headers, "Authorization": "Bearer " + ("x" * 43)})[0], 401)
        _, before = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Not reported", before)
        self.assertNotIn("abc012def345", before)
        self.assertEqual(self.http("POST", route, state, headers)[0], 200)
        self.assertEqual(self.http("GET", "/?view=settings")[0], 403)
        _, after = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Build abc012def345 · Cafe 2026.12.18.10", after)
        self.assertIn("Last verified deployment", after)
        self.assertIn("Not verified", after)
        self.assertIn("Paused", after)
        _, play = self.http("GET", "/?view=play", headers=owner)
        self.assertIn("Resume it from the Windows tray.", play)
        self.assertNotIn("abc012def345", play)
        self.now += 62
        _, stale = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Last seen 1 min ago", stale)
        self.assertNotIn(">Paused<", stale)
        malformed = {**headers, "X-Cafe-Agent-Build": "../private", "X-Cafe-Agent-Release": "2026.13.80.1"}
        self.assertEqual(self.http("POST", route, state, malformed)[0], 200)
        _, legacy = self.http("GET", "/?view=settings", headers=owner)
        self.assertNotIn("../private", legacy)
        self.assertNotIn("abc012def345", legacy)
        self.assertEqual(self.device(route, {"ready": True, "allowed": []}, token)[0], 200)
        _, legacy = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Not reported", legacy)
        self.assertNotIn(">Paused<", legacy)

    def test_icon_manifest_and_script_stay_same_origin_and_owner_only(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        for path, size in (("/apple-touch-icon.png", 180), ("/home-remote-icon-192.png", 192),
                           ("/home-remote-icon-512.png", 512),
                           ("/home-remote.webmanifest", None), ("/home-remote.js", None)):
            self.assertEqual(self.http("GET", path)[0], 403)
            con = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
            try:
                con.request("GET", path, headers=owner)
                response = con.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                body = response.read()
                if size:
                    self.assertEqual(response.getheader("Content-Type"), "image/png")
                    self.assertEqual(body[:8], bytes.fromhex("89504e470d0a1a0a"))
                    self.assertEqual([int.from_bytes(body[i:i+4], "big") for i in (16, 20)], [size, size])
                elif path.endswith("webmanifest"):
                    manifest = json.loads(body)
                    self.assertEqual((manifest["start_url"], manifest["scope"], manifest["display"]),
                                     ("/", "/", "standalone"))
                else:
                    self.assertIn(b'credentials: "same-origin"', body)
                    self.assertNotIn(b"serviceWorker", body)
            finally:
                con.close()

    def test_result_retry_before_save_and_lost_reply_never_redispatch(self):
        token = self.paired_token()
        allowed = {"ready": True, "allowed": ["detect-pc"]}
        poll = "/device/poll"  # verify older agent request envelopes remain valid
        path = "/device/result"
        owner = {"Tailscale-User-Login": self.server.owner}
        self.assertEqual(self.device(poll, allowed, token)[0], 200)
        for index, fault in enumerate(("before-save", "after-save")):
            with self.subTest(fault=fault):
                job_id = str(index) * 32
                self.assertEqual(self.form("/action", "detect-pc", job_id)[0], 303)
                self.assertEqual(json.loads(self.device(poll, allowed, token)[1])["job"]["id"], job_id)
                self.result_fault = fault
                result = {"id": job_id, "result": "detected_steam"}
                if fault == "before-save":
                    self.assertEqual(self.device(path, result, token)[0], 503)
                    self.assertIn("Claimed", self.http("GET", "/?view=activity", headers=owner)[1])
                else:
                    with self.assertRaises(http.client.RemoteDisconnected):
                        self.device(path, result, token)
                    self.assertIn("Steam found", self.http("GET", "/?view=activity", headers=owner)[1])
                self.assertEqual(self.device(path, result, token), (200, '{"ok": true}'))
                self.assertIsNone(json.loads(self.device(poll, allowed, token)[1])["job"])
                self.assertEqual(self.device(path, {**result, "result": "not_found"}, token)[0], 400)
                self.assertEqual(self.device("/device/v2/result", result, token)[0], 400)
        self.now += 60
        self.assertEqual(self.device(path, result, token)[0], 400)
        self.device(poll, allowed, token)
        pending_id = "Q" * 32
        self.assertEqual(self.form("/action", "detect-pc", pending_id)[0], 303)
        self.assertEqual(json.loads(self.device(poll, allowed, token)[1])["job"]["id"], pending_id)
        self.now += 60
        self.assertEqual(self.device(path, {**result, "id": pending_id}, token)[0], 400)
        self.assertIn("Outcome unknown", self.http("GET", "/?view=activity", headers=owner)[1])

    def test_result_receipt_is_invalidated_on_repairing(self):
        token = self.paired_token()
        poll = "/device/v2/poll"
        path = "/device/v2/result"
        allowed = {"ready": True, "allowed": ["detect-pc"]}
        job_id = "R" * 32
        result = {"id": job_id, "result": "detected_steam"}
        self.device(poll, allowed, token)
        self.assertEqual(self.form("/action", "detect-pc", job_id)[0], 303)
        self.assertEqual(json.loads(self.device(poll, allowed, token)[1])["job"]["id"], job_id)
        self.assertEqual(self.device(path, result, token)[0], 200)
        replacement = self.paired_token(form_id="P" * 32)
        self.assertEqual(self.device(path, result, token)[0], 401)
        self.assertEqual(self.device(path, result, replacement)[0], 400)

    def test_play_pins_revision_and_shares_global_lock_and_results(self):
        token = self.paired_token()
        allowed = {"ready": True, "allowed": ["open-steam", "apply-profile", "rdyrepeek"]}
        self.assertEqual(self.device("/device/v2/poll", allowed, token)[0], 200)
        self.assertEqual(self.play_form("apply-profile", "FabMode")[0], 303)
        self.assertEqual(self.play_lookups, ["FabMode"])
        self.play_revision = 999  # Transport always sends the pinned revision, not the next one.
        self.assertEqual(self.play_form("apply-profile", "FabMode")[0], 303)
        self.assertEqual(self.play_form("apply-profile", "ArliMode")[0], 400)
        self.assertEqual(self.play_form("rdyrepeek", job_id="y" * 43)[0], 400)
        self.assertEqual(self.form("/action", "open-steam", "d" * 32)[0], 400)
        code, payload = self.device("/device/v2/poll", allowed, token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(payload)["job"], {"id": "z" * 43, "action": "apply-profile",
                                                     "profile": "FabMode", "revision": 17})
        self.assertEqual(self.play_lookups, ["FabMode"])
        self.now += 16
        self.assertEqual(self.form("/wake", id="c" * 32)[0], 400)
        self.assertEqual(self.wakes, 0)
        self.assertIsNone(json.loads(self.device("/device/v2/poll", allowed, token)[1])["job"])
        self.assertEqual(self.device("/device/result", {"id": "z" * 43, "result": "failed"}, token)[0], 400)
        body = {"id": "z" * 43, "result": "arbitrary logs"}
        self.assertEqual(self.device("/device/v2/result", body, token)[0], 400)
        body["result"] = "completed"
        self.assertEqual(self.device("/device/v2/result", body, token)[0], 200)
        self.assertEqual(self.device("/device/v2/result", body, token)[0], 200)
        self.assertEqual(self.device("/device/v2/result", {**body, "result": "failed"}, token)[0], 400)
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("FabMode, revision 17", activity)
        self.assertIn("Completed", activity)
        self.assertNotIn(token, activity)
        self.assertNotIn("arbitrary logs", activity)

    def test_play_timeout_and_legacy_agent_never_claims_play(self):
        token = self.paired_token()
        v2 = {"ready": True, "allowed": ["detect-pc", "logfc", "rdyrepeek"]}
        v1 = {"ready": True, "allowed": ["detect-pc"]}
        self.assertEqual(self.device("/device/v2/poll", v2, token)[0], 200)
        self.assertEqual(self.play_form("logfc", "FabMode")[0], 303)
        self.assertIsNone(json.loads(self.device("/device/poll", v1, token)[1])["job"])
        self.assertEqual(self.play_form("logfc", "FabMode", job_id="y" * 43)[0], 400)
        self.assertEqual(self.device("/device/v2/poll", v2, token)[0], 200)
        self.assertEqual(self.play_form("logfc", "FabMode", job_id="x" * 43)[0], 303)
        self.assertEqual(json.loads(self.device("/device/v2/poll", v2, token)[1])["job"]["id"], "x" * 43)
        self.now += 240
        self.assertEqual(self.device("/device/v2/result", {"id": "x" * 43, "result": "completed"}, token)[0], 400)
        self.assertIsNone(json.loads(self.device("/device/v2/poll", v2, token)[1])["job"])
        activity = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})[1]
        self.assertIn("Outcome unknown", activity)
        self.assertEqual(self.play_form("rdyrepeek", "FabMode", job_id="u" * 43)[0], 400)
        self.assertEqual(self.play_form("rdyrepeek", job_id="u" * 43)[0], 303)
        self.assertEqual(json.loads(self.device("/device/v2/poll", v2, token)[1])["job"],
                         {"id": "u" * 43, "action": "rdyrepeek", "profile": None, "revision": None})
        self.assertEqual(self.device("/device/v2/result", {"id": "u" * 43, "result": "skipped"}, token)[0], 200)
        self.assertEqual(self.form("/action", "detect-pc", "d" * 32)[0], 303)
        self.assertEqual(json.loads(self.device("/device/v2/poll", v2, token)[1])["job"],
                         {"id": "d" * 32, "action": "detect-pc", "profile": None, "revision": None})
        self.assertEqual(self.device("/device/v2/result", {"id": "d" * 32, "result": "detected_steam"}, token)[0], 200)

    def test_profile_revision_uses_only_fixed_loopback_and_typed_header(self):
        with patch("dashboard.http.client.HTTPConnection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.headers.get_all.return_value = ["17"]
            self.assertEqual(published_profile_revision("FabMode"), 17)
            connect.assert_called_once_with("127.0.0.1", 8090, timeout=1.5)
            connect.return_value.request.assert_called_once_with("GET", "/v1/profiles/FabMode/bundle")
            connect.reset_mock()
            with self.assertRaises(ValueError):
                published_profile_revision("../../unexpected")
            connect.assert_not_called()
            for invalid in ("+1", "0", "abc", " 17", "0.1"):
                response.headers.get_all.return_value = [invalid]
                with self.assertRaises(ValueError):
                    published_profile_revision("FabMode")
            response.headers.get_all.return_value = ["17"]
            response.status = 302
            with self.assertRaises(ValueError):
                published_profile_revision("FabMode")

    def test_controls_uses_same_agent_queue_and_shares_results(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        enrollment_page = self.form("/pair")[1]
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", enrollment_page)[1]
        token = json.loads(self.device("/device/enroll", {}, secret)[1])["token"]
        ready = {"ready": True, "allowed": ["detect-pc"]}
        self.assertEqual(self.device("/device/poll", ready, token)[0], 200)
        code, page = self.http("GET", "/", headers=owner)
        self.assertEqual(code, 200)
        self.assertRegex(page, r'<button class="action-button" data-inline-action="detect-pc">Check Steam</button>')
        self.assertRegex(page, r'<button class="action-button" disabled[^>]*>Open Steam</button>')
        self.assertEqual(self.form("/action", "open-steam")[0], 400)
        request_id = "c" * 32
        self.assertEqual(self.form("/action", "detect-pc", request_id)[0], 303)
        self.assertEqual(self.form("/action", "detect-pc", request_id)[0], 303)
        self.assertEqual(self.form("/action", "detect-pc", "d" * 32)[0], 400)
        code, body = self.device("/device/poll", ready, token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["job"], {"action": "detect-pc", "id": request_id})
        self.assertIsNone(json.loads(self.device("/device/poll", ready, token)[1])["job"])
        self.assertEqual(self.device("/device/result", {"id": request_id, "result": "detected_steam"}, token)[0], 200)
        code, activity = self.http("GET", "/?view=activity", headers=owner)
        self.assertEqual(code, 200)
        self.assertIn("Steam found", activity)
        self.assertNotIn("http-equiv", activity)
        self.assertNotIn(token, activity)
        self.assertNotIn(request_id, activity)

    def test_controls_wake_runs_once_and_preserves_legacy_poll(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", self.form("/pair")[1])[1]
        token = json.loads(self.device("/device/enroll", {}, secret)[1])["token"]
        self.assertEqual(self.device("/device/poll", {"ready": True, "allowed": []}, token)[0], 200)
        self.assertEqual(self.form("/wake", id="a" * 32)[0], 400)
        self.now += 16
        self.assertEqual(self.form("/wake", id="e" * 32)[0], 303)
        self.assertEqual(self.form("/wake", id="e" * 32)[0], 400)
        self.assertEqual(self.form("/wake", id="f" * 32)[0], 400)
        code, page = self.http("GET", "/", headers=owner)
        self.assertEqual(code, 200)
        self.assertIn("reachability check unavailable", page)
        self.assertIn('<button class="wake-button" disabled', page)
        self.assertEqual(self.wakes, 1)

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
        _, pending_page = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})
        self.assertIn('data-refresh="2"', pending_page)
        code, body = self.device("/device/poll", {"ready": True, "allowed": ["detect-pc"]}, token)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body)["job"]["action"], "detect-pc")
        self.assertEqual(self.device("/device/result", {"id": "a" * 32, "result": "detected_steam"}, token)[0], 200)
        self.assertEqual(self.form("/revoke", id="b" * 32)[0], 303)
        self.assertEqual(self.device("/device/poll", {"ready": True}, token)[0], 401)

    def test_authorized_wake_confirms_reachability_and_refreshes_until_heartbeat(self):
        confirmation = WakeConfirmation(FIXTURE_PEER, lambda _: True)
        self.server.remote.confirmation = confirmation
        self.addCleanup(confirmation.cancel)
        _, page = self.form("/pair")
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        status, body = self.device("/device/enroll", {}, secret)
        self.assertEqual(status, 200)
        token = json.loads(body)["token"]
        device_state = {"ready": True, "allowed": ["detect-pc"]}
        status, body = self.device("/device/poll", device_state, token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"job": None})  # Old clients receive the same shape before a wake.
        self.now += 16
        self.assertEqual(self.form("/wake", id="b" * 32, valid_origin=False)[0], 403)
        self.assertEqual(confirmation.state, "idle")
        self.assertEqual(self.form("/wake", id="b" * 32)[0], 303)
        self.assertTrue(wait_for_confirmation(confirmation, "reachable"))
        self.assertEqual(self.form("/wake", id="b" * 32)[0], 400)
        self.assertEqual(self.wakes, 1)
        headers = {"Tailscale-User-Login": self.server.owner}
        _, page = self.http("GET", "/", headers=headers)
        self.assertIn("Peer replied at last check", page)
        self.assertIn("<h2 data-home-headline>PC replied; waiting for Cafe</h2>", page)
        self.assertIn("does not confirm Windows sign-in", page)
        self.assertIn('data-refresh="4"', page)
        self.assertNotIn(FIXTURE_PEER, page)
        self.assertEqual(self.form("/action", "detect-pc", id="c" * 32)[0], 400)
        requested = int(self.now)
        self.now += 1
        status, body = self.device("/device/poll", device_state, token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"job": None, "last_wake": {"at": requested, "status": "reachable"}})
        self.assertNotIn(FIXTURE_PEER, body)
        status, body = self.device("/device/poll", device_state, "x" * 43)
        self.assertEqual(status, 401)
        self.assertNotIn("last_wake", body)
        _, page = self.http("GET", "/", headers=headers)
        self.assertIn("<h2 data-home-headline>Cafe ready</h2>", page)
        self.assertIn("Peer replied at last check", page)
        self.assertNotIn("http-equiv=\"refresh\"", page)
        self.assertEqual(self.device("/device/revoke", {}, token)[0], 200)
        _, page = self.form("/pair", id="d" * 32)
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        status, body = self.device("/device/enroll", {}, secret)
        self.assertEqual(status, 200)
        replacement_token = json.loads(body)["token"]
        status, body = self.device("/device/poll", device_state, replacement_token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"job": None})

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
        _, page = self.http("GET", "/?view=activity", headers={"Tailscale-User-Login": self.server.owner})
        self.assertIn("Open Steam", page)
        self.assertIn("Blocked while CS2 is running", page)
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
            self.assertIn(b'<form method="post" action="/action">', page)
            self.assertIn(b"check-in", page)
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
