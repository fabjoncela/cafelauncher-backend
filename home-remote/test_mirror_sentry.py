"""Disposable fixed transport tests: never contact Sentry or use real config."""
from pathlib import Path
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import mirror_sentry as m


class DisabledAndTransportTests(unittest.TestCase):
    def test_default_off_and_unknown_flag_never_access_files_or_transport(self):
        for env in ({}, {m.ENABLED:"0"}, {m.ENABLED:"true"}):
            with (patch.dict(os.environ, env, clear=True),
                  patch.object(m, "load_transport", side_effect=AssertionError("transport import")),
                  patch.object(m, "run_once", side_effect=AssertionError("state access"))):
                self.assertEqual(m.main(), 0)

    def test_fixed_envelope_has_only_closed_fields(self):
        record = ("a"*32, 100, "lag")
        raw = m.build_envelope(record, 101)
        event = json.loads(raw.splitlines()[2])
        self.assertEqual(event["event_id"], "a"*32)
        self.assertEqual(event["tags"], {"component":"backend-mirror-health", "transition":"lag"})
        self.assertEqual(event["fingerprint"], ["cafe-mirror-health", "lag"])
        self.assertEqual(event["level"], "warning")
        self.assertEqual(event["message"], "Cafe GitHub fallback mirror behind")
        self.assertEqual(set(event), {"event_id","timestamp","platform","environment","level","logger",
                                      "message","tags","fingerprint"})
        self.assertEqual(json.loads(m.build_envelope(("b"*32,100,"recovered"),101).splitlines()[2])["level"],"info")
        for bad in (("bad",100,"lag"),("a"*32,100,"arbitrary"),("a"*32,102,"lag")):
            with self.assertRaises(ValueError):
                m.build_envelope(bad,101)


@unittest.skipUnless(hasattr(os,"getuid") and getattr(os,"getuid",lambda:0)()>0 and hasattr(os,"O_NOFOLLOW"),
                     "nonroot POSIX owner file fixture")
class MirrorSentryObserverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="cafe-mirror-sentry-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.outbox = self.root/"outbox.sqlite3"
        self.state = self.root/"observer.sqlite3"
        with closing(sqlite3.connect(self.outbox)) as c,c:
            c.execute("CREATE TABLE events(event_key TEXT PRIMARY KEY,kind TEXT NOT NULL,payload TEXT NOT NULL,created INTEGER NOT NULL,target_id TEXT)")
            c.execute("CREATE TABLE subscriptions(secret TEXT)")
            c.execute("INSERT INTO subscriptions VALUES('private-endpoint-secret')")
        self.outbox.chmod(0o600)
        self.sent = []

    def event(self, i, created, transition="lag", key=None, kind="health", target=None, mutation=None):
        key = key or "health:mirror:"+f"{i:032x}"
        title = "GitHub fallback behind" if transition=="lag" else "GitHub fallback caught up"
        body = m.LITERALS[title][1]
        payload = {"title":title,"body":body,"url":"/?view=activity",
                   "tag":hashlib.sha256(key.encode()).hexdigest()[:32]}
        if mutation is not None:
            payload.update(mutation)
        with closing(sqlite3.connect(self.outbox)) as c,c:
            c.execute("INSERT INTO events VALUES(?,?,?,?,?)",(key,kind,json.dumps(payload),created,target))
        return key

    def run_at(self, now, transport=None):
        return m.run_once(self.outbox,self.state,now,transport or self.sent.append)

    def state_rows(self):
        with closing(sqlite3.connect(self.state)) as c:
            return c.execute("SELECT event_id,event_stamp,attempted_at,outcome FROM attempts ORDER BY attempted_at").fetchall()

    def test_no_backfill_and_exact_transition_after_first_activation(self):
        self.event(1,990)
        original=self.outbox.read_bytes()
        self.assertEqual(self.run_at(1000),"no-event")
        self.assertEqual(self.outbox.read_bytes(),original)
        self.assertFalse(self.sent)
        key=self.event(2,1001)
        before=self.outbox.read_bytes()
        self.assertEqual(self.run_at(1002),"accepted")
        self.assertEqual(self.outbox.read_bytes(),before)
        self.assertEqual(self.run_at(1003),"no-event")
        self.event(3,1004,"recovered")
        self.assertEqual(self.run_at(1005),"accepted")
        self.assertEqual(self.run_at(1006),"no-event")
        self.assertEqual(len(self.sent),2)
        data=json.loads(self.sent[0].splitlines()[2])
        self.assertNotIn(key.encode(),self.sent[0])
        self.assertNotIn(b"private-endpoint-secret",self.sent[0])
        self.assertEqual(data["tags"]["transition"],"lag")
        self.assertEqual(json.loads(self.sent[1].splitlines()[2])["tags"]["transition"],"recovered")
        self.assertEqual(len(self.state_rows()),2)

    def test_only_closed_mirror_rows_and_no_raw_json(self):
        self.run_at(1000)
        self.event(1,1001,key="health:backup:"+"1"*32)
        self.event(2,1001,kind="action_failure")
        self.event(3,1001,kind="test")
        self.event(4,1001,target="private-target")
        self.event(5,1001,mutation={"title":"profile-secret"})
        self.event(6,1001,mutation={"body":"profile cfg json secret"})
        self.event(7,1001,mutation={"url":"/elsewhere"})
        self.event(8,1001,mutation={"tag":"wrong"})
        self.event(9,1001,mutation={"extra":"secret"})
        self.event(10,1001,key="health:mirror:not-a-uuid")
        with closing(sqlite3.connect(self.outbox)) as c,c:
            c.execute("INSERT INTO events VALUES(?,?,?,?,NULL)",("health:mirror:"+"b"*32,"health","{broken",1001))
            c.execute("INSERT INTO events VALUES(?,?,?,?,NULL)",("health:mirror:"+"c"*32,"health",
                      '{"title":"GitHub fallback behind","title":"GitHub fallback behind","body":"At last check, the backend recorded a persistent mirror generation gap.","url":"/?view=activity","tag":"bad"}',1001))
        self.event(11,1001)
        self.assertEqual(self.run_at(1002),"accepted")
        self.assertEqual(self.run_at(1003),"no-event")
        self.assertEqual(len(self.sent),1)
        self.assertNotIn(b"secret",self.sent[0])

    def test_uncertain_attempt_persisted_and_no_replay_even_after_crash(self):
        self.run_at(1000)
        self.event(1,1001)
        def timeout(_):
            self.sent.append("one attempt")
            raise TimeoutError("synthetic")
        self.assertEqual(self.run_at(1002,timeout),"unknown")
        self.assertEqual(self.run_at(1003),"no-event")
        self.assertEqual(self.state_rows()[0][-1],"unknown")
        self.event(2,1004)
        def crash(_):raise RuntimeError("synthetic crash after claim")
        with self.assertRaises(RuntimeError):self.run_at(1005,crash)
        self.assertEqual(self.state_rows()[1][-1],"attempted")
        self.assertEqual(self.run_at(1006),"no-event")
        self.assertEqual(self.sent,["one attempt"])

    def test_gap_clock_rollback_and_future_stale_observations(self):
        self.run_at(1000)
        self.event(1,1001)
        self.assertEqual(self.run_at(1121),"no-event")  # gap resets floor
        self.assertEqual(self.run_at(1100),"no-event")  # backwards clock
        self.event(2,1122)
        self.event(3,2000)
        self.assertEqual(self.run_at(1123),"accepted")
        self.assertEqual(self.run_at(1124),"no-event")
        self.assertEqual(len(self.sent),1)

    def test_daily_cap_and_retention_no_replay(self):
        self.run_at(1000)
        # One new typed record per minute avoids minute caps and preserves continuity.
        for i in range(1,25):
            stamp=1000+i*60-1
            self.event(i,stamp)
            self.assertEqual(self.run_at(stamp+1),"accepted")
        self.event(25,2499)
        self.assertEqual(self.run_at(2500),"no-event")
        self.assertEqual(len(self.sent),m.DAILY_LIMIT)
        # A stale event cannot replay after an outage or after the daily window.
        self.assertEqual(self.run_at(90000),"no-event")
        self.assertEqual(self.run_at(90060),"no-event")
        self.assertEqual(len(self.sent),m.DAILY_LIMIT)
        later=1000+m.RETENTION+10000
        self.assertEqual(self.run_at(later),"no-event")
        self.assertEqual(self.run_at(later+60),"no-event")
        self.assertEqual(self.state_rows(),[])

    def test_minute_cap(self):
        self.run_at(1000)
        for i in range(1,6):self.event(i,1001)
        for now in range(1002,1006):
            self.assertEqual(self.run_at(now),"accepted")
        self.assertEqual(self.run_at(1006),"no-event")
        self.assertEqual(self.run_at(1062),"accepted")
        self.assertEqual(len(self.sent),5)

    def test_exact_private_path_missing_symlink_and_unknown_schema_refusal(self):
        missing=self.root/"missing.sqlite3"
        with self.assertRaises(OSError):m.run_once(missing,self.state,1000,self.sent.append)
        self.assertFalse(missing.exists());self.assertFalse(self.state.exists())
        symlink=self.root/"link.sqlite3";symlink.symlink_to(self.outbox)
        with self.assertRaises(ValueError):m.run_once(symlink,self.state,1000,self.sent.append)
        with self.assertRaises(ValueError):m.run_once(self.outbox,self.outbox,1000,self.sent.append)
        self.state.touch(mode=0o600)
        with self.assertRaises((ValueError,sqlite3.Error)):self.run_at(1000)
        self.assertFalse(self.sent)

    def test_two_workers_claim_one_attempt(self):
        self.run_at(1000)
        self.event(1,1001)
        barrier=threading.Barrier(2);results=[];errors=[]
        def work():
            try:
                barrier.wait(timeout=3);results.append(self.run_at(1002))
            except BaseException as e:errors.append(type(e).__name__)
        workers=[threading.Thread(target=work) for _ in range(2)]
        for w in workers:w.start()
        for w in workers:w.join(5)
        self.assertEqual(errors,[])
        self.assertCountEqual(results,["accepted","no-event"])
        self.assertEqual(len(self.sent),1)

    def test_pinned_transport_source_loaded_but_not_called(self):
        # Canonical Git bytes are LF; Windows checkout may use CRLF.
        source=Path(__file__).resolve().parents[1]/"error_reports.py"
        fixture=self.root/"error_reports.py"
        fixture.write_bytes(source.read_bytes().replace(b"\r\n",b"\n").rstrip(b"\n")+b"\n")
        fixture.chmod(0o600)
        self.assertTrue(callable(m.load_transport(fixture)))
        fixture.write_bytes(b"not reviewed")
        with self.assertRaises(ValueError):m.load_transport(fixture)


if __name__=="__main__":
    unittest.main()
