import hashlib
import base64
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import sys
import subprocess
import time
from pathlib import Path
import os

from backend_health_alerts import (
    HealthMonitor, PENDING_TTL, backup_status, collect, mirror_status, read_projection,
    validate_projection, write_projection, _load_notification_store,
)


class HealthAlertTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "live.sqlite3"
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE github_mirror_state(singleton INTEGER,generation INTEGER,mirrored_generation INTEGER,last_success_utc TEXT)")
            c.execute("INSERT INTO github_mirror_state VALUES(1,10,10,'2026-12-30T00:00:00Z')")
        self.backup = self.root / "backup"
        self.backup.mkdir()
        self.backup_db = self.backup / "cafelauncher.sqlite3"
        asset = b"not a real release"
        sha = hashlib.sha256(asset).hexdigest()
        with sqlite3.connect(self.backup_db) as c:
            c.execute("CREATE TABLE releases(version TEXT, launcher_size INT, launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)")
            c.execute("CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)")
            c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",("1.2",len(asset),sha,len(asset),sha))
            c.execute("INSERT INTO tool_assets VALUES(?,?,?,?)",("tool","1.2",len(asset),sha))
        for rel in ("releases/1.2/launcher.bin","releases/1.2/graphics-module.ps1","tools/tool/1.2/asset.bin"):
            path = self.backup / rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(asset)
        self.state = self.root / "state.sqlite"
        self.monitor = HealthMonitor(self.state, lag_seconds=100,max_gap=60)
        self.events = []

    def enqueue(self, key, **kw):
        self.events.append((key,kw))

    def observe(self, t, mirror="current", backup="verified"):
        return self.monitor.observe({"version":1,"observed_at":t,"mirror":mirror,"backup":backup},t,self.enqueue)

    def test_collect_current_lag_unknown(self):
        self.assertEqual(collect(self.db,self.backup,1),{"version":1,"observed_at":1,"mirror":"current","backup":"verified"})
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET last_success_utc=NULL")
        self.assertEqual(mirror_status(self.db),"unknown")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET generation=11")
        self.assertEqual(mirror_status(self.db),"lag")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET generation=9")
        self.assertEqual(mirror_status(self.db),"unknown")
        missing = self.root/"missing"
        self.assertEqual(mirror_status(missing),"unknown")
        self.assertFalse(missing.exists())

    def test_backup_actual_hash_and_integrity(self):
        self.assertEqual(backup_status(self.backup),"verified")
        asset=self.backup/"tools/tool/1.2/asset.bin"
        original=asset.read_bytes()
        asset.write_bytes(b"X"*len(original))
        self.assertEqual(backup_status(self.backup),"failed")
        asset.write_bytes(original)
        self.assertEqual(backup_status(self.backup),"verified")
        asset.unlink()
        self.assertEqual(backup_status(self.backup),"failed")
        self.assertEqual(backup_status(None),"unknown")
        self.assertEqual(backup_status(self.root/"missing"),"unknown")

    def test_persistent_lag_and_recovery_without_duplicates(self):
        for t in (0,50):
            self.assertEqual(self.observe(t,"lag"),0)
        self.assertEqual(self.observe(100,"lag"),1)
        self.monitor = HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.observe(150,"lag"),0)
        self.assertEqual(self.observe(175,"unknown"),0)
        self.assertEqual(self.observe(200,"current"),1)
        self.assertEqual(self.observe(200,"current"),0)
        self.assertEqual([e[1]["title"] for e in self.events],
                         ["GitHub fallback behind","GitHub fallback caught up"])
        self.assertTrue(all(e[1]["url"]=="/?view=activity" for e in self.events))

    def test_lag_streak_resets_after_unknown_or_gap(self):
        self.observe(0,"lag")
        self.observe(50,"unknown")
        self.observe(100,"lag")
        self.observe(180,"lag")
        self.observe(230,"lag")
        self.assertFalse(self.events)
        self.assertEqual(self.observe(280,"lag"),1)

    def test_backup_failure_unknown_recovery_and_replay(self):
        self.assertEqual(self.observe(0,backup="failed"),1)
        self.assertEqual(self.observe(10,backup="failed"),0)
        self.assertEqual(self.observe(20,backup="unknown"),0)
        self.assertEqual(self.observe(30,backup="verified"),1)
        self.assertEqual(self.observe(25,backup="failed"),0)
        self.assertEqual([e[1]["title"] for e in self.events],
                         ["Backup verification failed","Backup verification recovered"])

    def test_durable_delivery_retry_uses_same_event_key(self):
        p={"version":1,"observed_at":0,"mirror":"current","backup":"failed"}
        def fail(key,**kw):
            self.events.append((key,kw))
            raise RuntimeError("simulated uncertain enqueue")
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p,0,fail)
        self.monitor=HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.monitor.observe(p,0,self.enqueue),1)
        self.assertEqual(self.events[0],self.events[1])
        self.assertEqual(self.monitor.observe(p,0,self.enqueue),0)

    def test_real_collector_entrypoint(self):
        path = self.root / "status.json"
        cmd = [sys.executable, "-B", str(Path(__file__).with_name("backend_health_alerts.py")),
               "project", "--backend-db", str(self.db), "--backup-dir", str(self.backup),
               "--projection", str(path)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode,0)
        self.assertEqual(result.stdout.strip(),"Backend health projection written.")
        self.assertEqual(read_projection(path,os.geteuid(),int(time.time()))["backup"],"verified")
        (self.backup/"tools/tool/1.2/asset.bin").write_bytes(b"corrupt")
        self.assertEqual(subprocess.run(cmd,capture_output=True,timeout=15).returncode,0)
        self.assertEqual(read_projection(path,os.geteuid(),int(time.time()))["backup"],"failed")

    def test_real_consumer_entrypoint_enqueues_health_only(self):
        path = self.root / "status.json"
        state = self.root / "consumer-state.sqlite"
        notifications = self.root / "notifications.sqlite"
        now = int(time.time())
        write_projection(path, {"version":1,"observed_at":now,"mirror":"current",
                                "backup":"failed"}, now)
        core = _load_notification_store()(notifications)
        key = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
        auth = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
        core.subscribe("https://fcm.googleapis.com/fcm/send/fixture",key,auth,health=True)
        core.subscribe("https://fcm.googleapis.com/fcm/send/other",key,auth,health=False)
        cmd = [sys.executable, "-I", "-B", str(Path(__file__).with_name("backend_health_alerts.py")),
               "consume", "--projection", str(path), "--publisher-uid", str(os.geteuid()),
               "--state-db", str(state), "--notification-db", str(notifications)]
        for _ in range(2):
            result = subprocess.run(cmd,capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stdout)
        self.assertEqual(state.stat().st_mode & 0o777,0o600)
        with sqlite3.connect(notifications) as c:
            self.assertEqual(c.execute("SELECT kind FROM events").fetchall(),[("health",)])
            self.assertEqual(c.execute("SELECT state FROM deliveries").fetchall(),[("pending",)])
        # Stale/untrusted projections cannot create a health state or trigger delivery.
        bad = cmd.copy()
        bad[bad.index("--publisher-uid")+1] = str(os.geteuid()+1)
        self.assertNotEqual(subprocess.run(bad,capture_output=True,timeout=15).returncode,0)
        with sqlite3.connect(notifications) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0],1)

    def test_health_state_requires_private_file(self):
        path=self.root/"exposed-state"
        path.touch(mode=0o644)
        with self.assertRaises(PermissionError):
            HealthMonitor(path)
        self.assertEqual(path.stat().st_size,0)

    def test_pending_expiry_and_coalescing(self):
        def outage(*args, **kw):
            raise RuntimeError("transport unavailable")
        def p(t, state):
            return {"version":1,"observed_at":t,"mirror":"current","backup":state}
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p(0,"failed"),0,outage)
        # Long outage beyond producer TTL cannot enqueue an old incident.
        self.monitor=HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+1,"failed"),PENDING_TTL+1,self.enqueue),0)
        self.assertFalse(self.events)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+2,"verified"),PENDING_TTL+2,self.enqueue),1)
        # Recent opposite transition supersedes pending previous failure.
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p(PENDING_TTL+3,"failed"),PENDING_TTL+3,outage)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+4,"verified"),PENDING_TTL+4,self.enqueue),1)
        self.assertTrue(all(event["title"] == "Backup verification recovered" for _,event in self.events))
        self.assertTrue(all(event["body"].startswith("At last check,") for _,event in self.events))
        with sqlite3.connect(self.state) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM health_pending").fetchone()[0],0)

    def test_backup_unavailable_is_not_missing(self):
        asset=self.backup/"tools/tool/1.2/asset.bin"
        lstat=Path.lstat
        def denied(path, *args, **kwargs):
            if path == asset:
                raise PermissionError("denied")
            return lstat(path,*args,**kwargs)
        with patch.object(Path,"lstat",denied):
            self.assertEqual(backup_status(self.backup),"unknown")
        real_open=os.open
        def denied_open(path,*args,**kwargs):
            if path == asset:
                raise PermissionError("denied")
            return real_open(path,*args,**kwargs)
        with patch("backend_health_alerts.os.open",denied_open):
            self.assertEqual(backup_status(self.backup),"unknown")
        def denied_db(path,*args,**kwargs):
            if path == self.backup_db:
                raise PermissionError("denied")
            return lstat(path,*args,**kwargs)
        with patch.object(Path,"lstat",denied_db):
            self.assertEqual(backup_status(self.backup),"unknown")
        asset.unlink()
        self.assertEqual(backup_status(self.backup),"failed")
        self.backup_db.unlink()
        self.assertEqual(backup_status(self.backup),"failed")

    def test_projection_scope_freshness_and_closed_schema(self):
        path = self.root / "projection"
        p=collect(self.db,self.backup,100)
        write_projection(path,p,100)
        self.assertEqual(read_projection(path,os.geteuid(),110),p)
        with self.assertRaises(ValueError): read_projection(path,os.geteuid()+1,110)
        with self.assertRaises(ValueError): read_projection(path,os.geteuid(),221)
        with self.assertRaises(ValueError): validate_projection(dict(p,secret="x"),110)
        path.write_text('{"version":1,"version":1,"observed_at":100,"mirror":"current","backup":"verified"}')
        with self.assertRaises(ValueError): read_projection(path,os.geteuid(),110)
        path.unlink()
        path.symlink_to(self.db)
        with self.assertRaises(OSError): read_projection(path,os.geteuid(),110)

if __name__=="__main__": unittest.main()
