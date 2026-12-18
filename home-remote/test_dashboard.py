import http.client
import json
import re
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import HTTPServer
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch

from dashboard import (ACTIONS, Handler, Remote, WAKE_CHECKING, WAKE_REACHABLE,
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
        self.assertEqual(snap["jobs"][0][1], "Outcome unknown")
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
        ready = threading.Event()
        def start():
            with HTTPServer(("127.0.0.1", 0), Handler) as server:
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
                    server.serve_forever()
                finally:
                    server.remote.db.close()
        worker = threading.Thread(target=start)
        worker.start()
        self.assertTrue(ready.wait(3))
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)

    def count_wake(self):
        self.wakes += 1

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
            self.assertNotIn("<script", page)
        self.assertEqual(self.wakes, 0)

    def test_existing_pairing_controls_live_in_settings(self):
        owner = {"Tailscale-User-Login": self.server.owner}
        _, page = self.http("GET", "/?view=settings", headers=owner)
        self.assertIn("Pair a PC", page)
        self.assertNotIn('<form', page)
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
        self.assertNotIn('<form', page)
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
        self.assertNotIn("<form", body)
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

    def paired_token(self):
        _, page = self.form("/pair")
        secret = re.search(r"<code>([A-Za-z0-9_-]{43})</code>", page)[1]
        return json.loads(self.device("/device/enroll", {}, secret)[1])["token"]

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
        self.assertEqual(json.loads(self.device(path, {"id": job_id, "stage": 1}, token)[1]), {"stop": False, "do_all_reason_v1": True})
        owner = {"Tailscale-User-Login": self.server.owner, "Origin": self.server.origin,
                 "Content-Type": "application/x-www-form-urlencoded"}
        activity = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("Verifying FACEIT with logFc", activity)
        self.assertIn("Stop Do All", activity)
        form = urlencode({"action": "", "id": job_id})
        self.assertEqual(self.http("POST", "/do-all-stop", form, {**owner, "Origin": "https://outside.test"})[0], 403)
        self.assertEqual(self.http("POST", "/do-all-stop", form, owner)[0], 303)
        self.assertEqual(json.loads(self.device(path, {"id": job_id, "stage": 0}, token)[1]), {"stop": True, "do_all_reason_v1": True})
        self.assertEqual(self.play_form("apply-profile", "FabMode", "R" * 43)[0], 400)
        self.assertEqual(self.device("/device/v2/result", {"id": job_id, "result": "interrupted"}, token)[0], 200)
        activity = self.http("GET", "/?view=activity", headers=owner)[1]
        self.assertIn("Last step: Verifying FACEIT with logFc", activity)
        self.assertNotIn("Stop Do All", activity)
        self.assertEqual(self.device(path, {"id": job_id, "stage": 2}, token)[0], 400)
        self.assertEqual(self.play_form("apply-profile", "FabMode", "R" * 43)[0], 303)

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
        self.assertEqual(self.device(path, valid, token)[0], 400)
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
        self.assertEqual(self.device("/device/v2/result", body, token)[0], 400)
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
        self.assertRegex(page, r'<button class="action-button" >Check Steam</button>')
        self.assertIn('<button class="action-button" disabled>Open Steam</button>', page)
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
        self.assertIn('<button class="wake-button" disabled>', page)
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
        self.assertIn('http-equiv="refresh" content="2;url=/?view=activity"', pending_page)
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
        self.assertIn('http-equiv="refresh" content="4;url=/?view=home"', page)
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
        self.assertIn("<h2>Ready</h2>", page)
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
            self.assertIn(b"Sign in on Windows", page)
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
