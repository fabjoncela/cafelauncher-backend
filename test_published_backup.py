import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import backup


@unittest.skipUnless(hasattr(os, "O_NOFOLLOW") and hasattr(os, "geteuid") and os.geteuid() > 0,
                     "nonroot Linux fixture required")
class PublishedBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.live = self.root / "live"
        self.live.mkdir()
        self.db = self.live / "cafelauncher.sqlite3"
        self.dest = self.root / "candidate"
        self.asset = b"existing immutable bytes"
        self.sha = hashlib.sha256(self.asset).hexdigest()
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE releases(version TEXT, launcher_size INT, launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)")
            c.execute("CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)")
            c.execute("CREATE TABLE profiles(value TEXT)")
            c.execute("INSERT INTO profiles VALUES('before')")
            c.execute("INSERT INTO releases VALUES(?,?,?,?,?)", ("2026.11.07.1",len(self.asset),self.sha,len(self.asset),self.sha))
            c.execute("INSERT INTO tool_assets VALUES(?,?,?,?)", ("logihub","1.0.0",len(self.asset),self.sha))
        for rel in ("releases/2026.11.07.1/launcher.bin","releases/2026.11.07.1/graphics-module.ps1","tools/logihub/1.0.0/asset.bin","releases/staged/launcher.bin"):
            p = self.live / rel
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(self.asset)
        for name,value in (("_db_path",self.db),("_data_dir",self.live)):
            obj=patch.object(backup.server,name,return_value=value);obj.start();self.addCleanup(obj.stop)

    def test_authoritative_snapshot_excludes_new_publish_and_cleanup(self):
        original = backup._published_inventory
        def inventory(db):
            result = original(db)
            errors=[]
            def writer():
                try:
                    with closing(sqlite3.connect(self.db)) as c, c:
                        c.execute("BEGIN IMMEDIATE")
                        c.execute("UPDATE profiles SET value='after'")
                        for name in ("launcher.bin","graphics-module.ps1"):
                            p=self.live/"releases/2026.11.07.2"/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(self.asset)
                        c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",("2026.11.07.2",len(self.asset),self.sha,len(self.asset),self.sha))
                        (self.live/"releases/staged/launcher.bin").unlink()
                except Exception as e:errors.append(e)
            t=threading.Thread(target=writer);t.start();t.join(3)
            self.assertFalse(t.is_alive());self.assertFalse(errors)
            return result
        with patch.object(backup,"_published_inventory",side_effect=inventory):
            backup.create_backup(self.dest,published_only=True)
        with closing(sqlite3.connect(self.dest/self.db.name)) as c:
            self.assertEqual(c.execute("SELECT value FROM profiles").fetchall(),[("before",)])
            self.assertEqual(c.execute("SELECT version FROM releases").fetchall(),[("2026.11.07.1",)])
        actual={str(p.relative_to(self.dest)) for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(actual,{self.db.name,"releases/2026.11.07.1/launcher.bin","releases/2026.11.07.1/graphics-module.ps1","tools/logihub/1.0.0/asset.bin"})
        self.assertEqual((self.dest/"releases/2026.11.07.1/launcher.bin").read_bytes(),self.asset)

    def test_hash_mismatch_aborts_candidate(self):
        (self.live/"releases/2026.11.07.1/launcher.bin").write_bytes(b"x"*len(self.asset))
        with self.assertRaises(ValueError):backup.create_backup(self.dest,published_only=True)

    def test_symlink_and_malformed_inventory_refused(self):
        path=self.live/"releases/2026.11.07.1/launcher.bin";path.unlink();path.symlink_to(self.live/"tools/logihub/1.0.0/asset.bin")
        with self.assertRaises(OSError):backup.create_backup(self.dest,published_only=True)
        with closing(sqlite3.connect(self.db)) as c,c:
            c.execute("UPDATE releases SET version='../escape'")
        with self.assertRaises(ValueError):backup.create_backup(self.root/"other",published_only=True)

    def test_manual_default_retains_staging(self):
        backup.create_backup(self.dest)
        self.assertTrue((self.dest/"releases/staged/launcher.bin").is_file())
