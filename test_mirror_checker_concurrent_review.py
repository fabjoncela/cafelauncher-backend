"""Exact API sync vs concurrent read-only health checker, disposable and offline."""
import hashlib
import json
import os
import socket
from pathlib import Path
import threading
from contextlib import closing
import unittest
from unittest.mock import patch

import backend_health_alerts
import github_mirror
import server
import test_backend


class ConcurrentMirrorCheckerReview(unittest.TestCase):
    setUp = test_backend.ApiTests.setUp
    def tearDown(self):
        try:
            if hasattr(self, "_rpc_cleanup"):
                self._rpc_cleanup()
        finally:
            test_backend.ApiTests.tearDown(self)
    request = test_backend.ApiTests.request
    put_bundle = test_backend.ApiTests.put_bundle

    def test_checker_cannot_change_atomic_profile_sync(self):
        db = Path(self.temp.name)/"cafelauncher.sqlite3"
        token = os.environ["CAFELAUNCHER_SYNC_TOKEN"]
        expected = []
        mirror_state = None
        rpc = None
        if hasattr(socket, "SO_PEERCRED") and getattr(os, "geteuid", lambda: 0)() > 0:
            rpc = backend_health_alerts.MirrorHealthSocket(Path(self.temp.name) / "m.sock", db)
            rpc_thread = threading.Thread(target=rpc.serve, daemon=True)
            rpc_thread.start()
            def stop_rpc():
                rpc.close()
                rpc_thread.join(4)
                self.assertFalse(rpc_thread.is_alive())
            self._rpc_cleanup = stop_rpc

        def assert_rpc(status):
            if rpc is not None:
                self.assertEqual(backend_health_alerts.local_mirror_status(rpc.path), status)

        def payload(revision):
            profile = test_backend.profile_payload()
            profile["PointerSpeed"] = 5 + revision
            graphics = test_backend.graphics_payload()
            graphics["Settings"]["MSAASamples"] = 4 if revision % 2 else 2
            cfg = f'sensitivity "{revision}.2"\nbind "SPACE" "+jump"\n'
            return profile, graphics, cfg

        def hashes(profile, graphics, cfg):
            return {"profile":hashlib.sha256(server._json_bytes(profile)).hexdigest(),
                    "graphics":hashlib.sha256(server._json_bytes(graphics)).hexdigest(),
                    "cfg":hashlib.sha256(cfg.encode()).hexdigest()}

        original = server._mark_github_mirror_dirty

        with patch.object(github_mirror.GitHubClient,"publish_snapshot",
                          side_effect=AssertionError("unexpected publication")) as publisher:
            for revision in range(1,7):
                profile,graphics,cfg = payload(revision)
                entered = threading.Event()
                release = threading.Event()
                replies, errors = [], []
                def mark(connection):
                    generation = original(connection)
                    entered.set()   # writer transaction contains new complete revision + generation
                    if not release.wait(5):
                        raise RuntimeError("fixture timed out")
                    return generation
                def writer():
                    try:
                        replies.append(self.put_bundle(revision-1,token=token,profile=profile,graphics=graphics,cfg=cfg))
                    except Exception as exc:
                        errors.append(exc)
                before = backend_health_alerts.mirror_status(db)
                assert_rpc(before)
                with patch.object(server,"_mark_github_mirror_dirty",side_effect=mark):
                    worker=threading.Thread(target=writer,daemon=True)
                    worker.start()
                    try:
                        self.assertTrue(entered.wait(3),"no genuine writer transaction")
                        for _ in range(12):
                            self.assertEqual(backend_health_alerts.mirror_status(db),before)
                            assert_rpc(before)
                        with closing(backend_health_alerts._db(db)) as read:
                            self.assertEqual(read.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()[0],revision-1)
                    finally:
                        release.set()
                        worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(errors,[])
                self.assertEqual(len(replies),1)
                self.assertEqual(replies[0][0],200,replies[0][2])
                response=json.loads(replies[0][2])
                self.assertEqual(response["revision"],revision)
                self.assertEqual(response["hashes"],hashes(profile,graphics,cfg))
                expected.append((revision,server._json_bytes(profile).decode(),
                                 server._json_bytes(graphics).decode(),cfg))
                with server._connect() as c:
                    self.assertEqual(c.execute("SELECT generation FROM github_mirror_state WHERE singleton=1").fetchone()[0],
                                     revision+1)
                    self.assertEqual([tuple(x) for x in c.execute("SELECT revision,profile_json,graphics_json,cfg_text FROM profile_revisions ORDER BY revision")],expected)
                self.assertEqual(backend_health_alerts.mirror_status(db),"lag")
                assert_rpc("lag")
                if revision==1:
                    # Fixture establishes recorded successful baseline using only local existing
                    # recorder, not remote publisher, then next actual write transitions to lag.
                    github_mirror._record_success(2)
                    self.assertEqual(backend_health_alerts.mirror_status(db),"current")
                    assert_rpc("current")
                    with server._connect() as c:
                        mirror_state=tuple(c.execute("SELECT mirrored_generation,last_attempt_utc,last_success_utc,last_error FROM github_mirror_state WHERE singleton=1").fetchone())
                else:
                    with server._connect() as c:
                        self.assertEqual(tuple(c.execute("SELECT mirrored_generation,last_attempt_utc,last_success_utc,last_error FROM github_mirror_state WHERE singleton=1").fetchone()),mirror_state)

            readback = self.request("/v1/profiles/FabMode/bundle")
            self.assertEqual(readback[0],200)
            final=json.loads(readback[2])
            self.assertEqual(final["revision"],6)
            self.assertEqual((final["profile"],final["graphics"],final["cfg"]),payload(6))
            for revision in range(1,7):
                hist=self.request(f"/v1/profiles/FabMode/history/{revision}")
                self.assertEqual(hist[0],200)
                returned=json.loads(hist[2])
                self.assertEqual((returned["profile"],returned["graphics"],returned["cfg"]),payload(revision))
            publisher.assert_not_called()


if __name__=="__main__":
    unittest.main()
