import hashlib
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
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
        # Inspect before any writable open could clean WAL/SHM and hide a bug.
        actual={str(p.relative_to(self.dest)) for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(actual,{self.db.name,"releases/2026.11.07.1/launcher.bin","releases/2026.11.07.1/graphics-module.ps1","tools/logihub/1.0.0/asset.bin"})
        with closing(sqlite3.connect((self.dest/self.db.name).as_uri()+"?mode=ro",uri=True)) as c:
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone(),("delete",))
            self.assertEqual(c.execute("SELECT value FROM profiles").fetchall(),[("before",)])
            self.assertEqual(c.execute("SELECT version FROM releases").fetchall(),[("2026.11.07.1",)])
        actual={str(p.relative_to(self.dest)) for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(actual,{self.db.name,"releases/2026.11.07.1/launcher.bin","releases/2026.11.07.1/graphics-module.ps1","tools/logihub/1.0.0/asset.bin"})
        self.assertEqual((self.dest/"releases/2026.11.07.1/launcher.bin").read_bytes(),self.asset)

    def test_unexpected_sidecar_refused_before_any_validation_read(self):
        original_connect = sqlite3.connect
        ro_reads = []
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                dest = self.root / ("unexpected" + suffix)
                target_db = dest / self.db.name
                target = None

                def connect(database, *args, **kw):
                    nonlocal target
                    connection = original_connect(database, *args, **kw)
                    if database == target_db:
                        target = connection
                    elif database == target_db.as_uri() + "?mode=ro":
                        ro_reads.append(suffix)
                    return connection

                @contextmanager
                def close_and_inject(connection):
                    try:
                        yield connection
                    finally:
                        connection.close()
                        if connection is target:
                            # Simulate a surviving sidecar at the exact close
                            # boundary, even if a later read could remove it.
                            target_db.with_name(target_db.name + suffix).touch()

                with patch.object(backup.sqlite3, "connect", side_effect=connect), patch.object(
                        backup, "closing", side_effect=close_and_inject):
                    with self.assertRaisesRegex(ValueError, "SQLite sidecars"):
                        backup.create_backup(dest, published_only=True)
                self.assertTrue(target_db.with_name(target_db.name + suffix).exists())
        self.assertEqual(ro_reads, [])

    def test_hash_mismatch_aborts_candidate(self):
        (self.live/"releases/2026.11.07.1/launcher.bin").write_bytes(b"x"*len(self.asset))
        with self.assertRaises(ValueError):backup.create_backup(self.dest,published_only=True)

    def test_symlink_and_malformed_inventory_refused(self):
        path=self.live/"releases/2026.11.07.1/launcher.bin";path.unlink();path.symlink_to(self.live/"tools/logihub/1.0.0/asset.bin")
        with self.assertRaises(OSError):backup.create_backup(self.dest,published_only=True)
        with closing(sqlite3.connect(self.db)) as c,c:
            c.execute("UPDATE releases SET version='../escape'")
        with self.assertRaises(ValueError):backup.create_backup(self.root/"other",published_only=True)

    def test_published_backup_readonly_source_permissions(self):
        # Closed WAL without sidecars is not a safe immutable read. DELETE is
        # readable without directory writes; active WAL with sidecars is too.
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(c.execute("PRAGMA journal_mode=DELETE").fetchone(),("delete",))
        self.db.chmod(0o444);self.live.chmod(0o555)
        try:
            backup.create_backup(self.dest,published_only=True)
            self.assertEqual(list(self.live.glob("cafelauncher.sqlite3-*")),[])
        finally:
            self.live.chmod(0o700);self.db.chmod(0o600)
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(),("wal",))
            writer.execute("UPDATE profiles SET value='active'")
            writer.commit()
            sidecars=[self.db.with_name(self.db.name+s) for s in ("-wal","-shm")]
            self.assertTrue(all(p.exists() for p in sidecars))
            for p in [self.db,*sidecars]:p.chmod(0o444)
            self.live.chmod(0o555)
            try:
                candidate=self.root/"wal-candidate"
                backup.create_backup(candidate,published_only=True)
                self.assertEqual(list(candidate.glob("cafelauncher.sqlite3-*")),[])
                with closing(sqlite3.connect((candidate/self.db.name).as_uri()+"?mode=ro",uri=True)) as c:
                    self.assertEqual(c.execute("PRAGMA journal_mode").fetchone(),("delete",))
                    self.assertEqual(c.execute("SELECT value FROM profiles").fetchall(),[("active",)])
            finally:
                self.live.chmod(0o700)
                for p in [self.db,*sidecars]:p.chmod(0o600)
        self.db.chmod(0o444);self.live.chmod(0o555)
        try:
            self.assertFalse(any(p.exists() for p in sidecars))
            with self.assertRaises(sqlite3.Error):
                backup.create_backup(self.root/"closed-wal",published_only=True)
            self.assertFalse(any(p.exists() for p in sidecars))
        finally:
            self.live.chmod(0o700);self.db.chmod(0o600)

    def test_manual_default_retains_staging(self):
        backup.create_backup(self.dest)
        self.assertTrue((self.dest/"releases/staged/launcher.bin").is_file())
