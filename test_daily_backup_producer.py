"""Disposable writer tests; never touch fixed production roots."""
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from datetime import datetime, timezone

import daily_backup_producer as producer


def receipt(when, suffix, snapshot_inode=2, db_inode=3):
    created = datetime.fromtimestamp(when - 1,timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    return producer.canonical_receipt(dict(version=1,snapshot='auto-'+created+'-'+f'{suffix:032x}',
        completed_at=when,snapshot_dev=1,snapshot_inode=snapshot_inode,db_dev=1,db_inode=db_inode), when)


class ReceiptPlanningTests(unittest.TestCase):
    def test_exact_canonical_and_rejects_malformed(self):
        now=1767225600
        raw=receipt(now,1)
        data=producer.decode_receipt(raw,now)
        self.assertEqual(data['completed_at'],now)
        self.assertTrue(raw.endswith(b'\n'))
        for changed in (raw.rstrip(),raw+b'\n',raw.replace(b'auto-',b'../auto-'),
                        raw.replace(b'"version":1',b'"version":true'),
                        raw.replace(b'"db_inode":3',b'"db_inode":0')):
            with self.assertRaises(ValueError): producer.decode_receipt(changed,now)
        with self.assertRaises(ValueError): producer.decode_receipt(raw,now-1)

    def test_retention_never_lists_current_prior_and_only_verified_input(self):
        now=1767225600
        raws=[receipt(now-86400*i,i+1) for i in range(10)]
        planned=producer.retention_plan(raws,raws[0],raws[8],now)
        self.assertEqual(planned,tuple(producer.decode_receipt(raws[i],now)['snapshot'] for i in (7,9)))
        with self.assertRaises(ValueError): producer.retention_plan(raws,raws[0],receipt(now,99),now)
        with self.assertRaises(ValueError): producer.retention_plan(raws+[raws[0]],raws[0],raws[1],now)
        with self.assertRaises(ValueError): producer.retention_plan(raws+[b'{}'],raws[0],raws[1],now)


    def test_retention_rejects_same_name_changed_protected_receipt(self):
        now=1767225600
        raws=[receipt(now-86400*i,i+1) for i in range(10)]
        for index in (0,8):
            original=producer.decode_receipt(raws[index],now)
            for key, replacement in (('snapshot_inode',99),('db_inode',100),
                                      ('completed_at',original['completed_at']-1)):
                changed=producer.canonical_receipt(dict(original,**{key:replacement}),now)
                self.assertNotEqual(changed,raws[index])
                self.assertEqual(producer.decode_receipt(changed,now)['snapshot'],original['snapshot'])
                selected=changed if index==0 else raws[0]
                prior=changed if index==8 else raws[8]
                with self.subTest(index=index,key=key), self.assertRaisesRegex(ValueError,'ProtectedReceiptUnverified'):
                    producer.retention_plan(iter(raws),selected,prior,now)


@unittest.skipUnless(os.name=='posix' and getattr(os,'geteuid',lambda:-1)()==0 and hasattr(os,'O_NOFOLLOW'),
                     'Actual disposable Linux root fixture required, no fake credentials')
class RootDisposableTests(unittest.TestCase):
    def test_exact_seal_copies_and_does_not_chown_inputs(self):
        import hashlib
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch); source=root/'stage'; target=root/'seal'
            source.mkdir(mode=0o700); target.mkdir(mode=0o700)
            uid,gid=65534,65534  # restricted disposable file owner only; no service account or live root
            data=b'fixture asset'
            inventory={('tools','logihub','v1','asset.bin'):(len(data),hashlib.sha256(data).hexdigest())}
            (source/'releases').mkdir()
            (source/'tools'/'logihub'/'v1').mkdir(parents=True)
            (source/producer.DB).write_bytes(b'closed fixture database')
            (source/'tools'/'logihub'/'v1'/'asset.bin').write_bytes(data)
            for p in [source,*source.rglob('*')]:
                os.chown(p,uid,gid); p.chmod(0o700 if p.is_dir() else 0o600)
            fd=os.open(source,producer.DIRFLAGS)
            try:
                producer.seal(fd,target,uid,gid,time.monotonic()+10,lambda _:inventory)
            finally:
                os.close(fd)
            a=target/'tools'/'logihub'/'v1'/'asset.bin'
            self.assertEqual(a.read_bytes(),data)
            self.assertEqual((a.stat().st_uid,a.stat().st_gid,stat.S_IMODE(a.stat().st_mode)),(0,gid,0o640))
            self.assertEqual((source/'tools'/'logihub'/'v1'/'asset.bin').stat().st_uid,uid)

    def test_real_nonroot_producer_seal_and_exact_selected_reader(self):
        import hashlib
        import shutil
        import sqlite3
        import sys
        from contextlib import closing
        from unittest.mock import patch
        import backup
        with tempfile.TemporaryDirectory(prefix="cafe-daily-cross-") as scratch:
            base = Path(scratch).resolve()
            uid = gid = 65534  # disposable synthetic account; no real service or production path
            os.chown(base, 0, gid)
            base.chmod(0o710)
            source_code = base / "code"
            source_code.mkdir(mode=0o750)
            os.chown(source_code,0,gid)
            source_code.chmod(0o750)
            for name in ("backup.py","backend_health_alerts.py","server.py","validation.py","error_reports.py"):
                path = source_code / name
                shutil.copyfile(Path(__file__).resolve().parent / name, path)
                os.chown(path,0,gid)
                path.chmod(0o640)
            live = base / "fixture-live"
            live.mkdir(mode=0o700)
            db = live / producer.DB
            asset = b"real disposable immutable fixture"
            digest = hashlib.sha256(asset).hexdigest()
            with closing(sqlite3.connect(db)) as c,c:
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("CREATE TABLE releases(version TEXT,launcher_size INT,launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)")
                c.execute("CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)")
                c.execute("CREATE TABLE profile_revisions(cfg_text TEXT)")
                c.execute("INSERT INTO profile_revisions VALUES('fixture cfg')")
                c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",("2026.11.07.1",len(asset),digest,len(asset),digest))
                c.execute("INSERT INTO tool_assets VALUES(?,?,?,?)",("logihub","v1.2.3",len(asset),digest))
            for rel in ("releases/2026.11.07.1/launcher.bin","releases/2026.11.07.1/graphics-module.ps1",
                        "tools/logihub/v1.2.3/asset.bin"):
                p=live/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(asset)
            for p in [live,*live.rglob("*")]:
                os.chown(p,uid,gid);p.chmod(0o700 if p.is_dir() else 0o600)
            stage = base / "input"
            stage.mkdir(mode=0o700)
            os.chown(stage,uid,gid)
            stage.chmod(0o700)
            archive = base / "archive"
            archive.mkdir(mode=0o750)
            os.chown(archive,0,gid)
            archive.chmod(0o750)
            seal = archive / ".seal"
            seal.mkdir(mode=0o700)
            start = int(time.time())
            end = time.monotonic()+60
            backup_code = ('import sys;sys.path.insert(0,sys.argv[1]);import backup;'
                           'sys.argv=["backup.py","--published-only",sys.argv[2]];sys.exit(backup.main())')
            with patch.object(producer,"DATA",live):
                producer.run_child([sys.executable,"-I","-B","-c",backup_code,str(source_code),str(stage)],
                                   uid,gid,end,source_code)
            fd=os.open(stage,producer.DIRFLAGS)
            try:
                producer.seal(fd,seal,uid,gid,end,backup._published_inventory)
            finally:
                os.close(fd)
            name="auto-"+datetime.fromtimestamp(start,timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+"a"*32
            final=archive/name
            os.chown(seal,0,gid);seal.chmod(0o750);seal.rename(final)
            check_code=('import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);'
                        'import backend_health_alerts as h;h.COMPLETED_BACKUP_ROOT=Path(sys.argv[2]);'
                        'sys.exit(0 if h.completed_backup_status(Path(sys.argv[3]))=="verified" else 71)')
            with patch.object(producer,"DATA",live):
                producer.run_child([sys.executable,"-I","-B","-c",check_code,str(source_code),str(archive),str(final)],
                                   uid,gid,end,source_code)
            now=int(time.time());d,b=final.stat(),(final/producer.DB).stat()
            raw=producer.canonical_receipt(dict(version=1,snapshot=name,completed_at=now,
                snapshot_dev=d.st_dev,snapshot_inode=d.st_ino,db_dev=b.st_dev,db_inode=b.st_ino),now)
            child=os.open(final,producer.DIRFLAGS);root_fd=os.open(archive,producer.DIRFLAGS)
            try:
                producer.write_new(child,"completion.json",raw,gid)
                producer.switch_selection(root_fd,None,raw,gid,now)
                self.assertEqual(producer.read_selection(root_fd,gid,now),raw)
            finally:
                os.close(child);os.close(root_fd)
            self.assertEqual((archive/"selected.json").read_bytes(),(final/"completion.json").read_bytes())
            for p in (archive/"selected.json",final/"completion.json"):
                st=p.stat()
                self.assertEqual((st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode),st.st_nlink),(0,gid,0o640,1))
            selected_code=('import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);'
                           'import backend_health_alerts as h;h.COMPLETED_BACKUP_ROOT=Path(sys.argv[2]);'
                           'sys.exit(0 if h.selected_backup_status(int(sys.argv[3]))==("verified","current") else 72)')
            with patch.object(producer,"DATA",live):
                producer.run_child([sys.executable,"-I","-B","-c",selected_code,str(source_code),str(archive),str(now)],
                                   uid,gid,end,source_code)

    def test_selected_scratch_review_is_read_only_and_refuses_change(self):
        with tempfile.TemporaryDirectory() as scratch:
            base=Path(scratch); root=base/'snapshots'; stages=base/'stages'
            uid,gid=65534,65534
            for directory,mode in ((root,0o750),(stages,0o710)):
                directory.mkdir(); os.chown(directory,0,gid); directory.chmod(mode)
            now=int(time.time())
            name='auto-'+datetime.fromtimestamp(now-1,timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+('1'*32)
            source_name='input-'+name[5:]
            source=stages/source_name; source.mkdir(); os.chown(source,uid,gid); source.chmod(0o700)
            input_file=source/producer.DB; input_file.write_bytes(b'input')
            os.chown(input_file,uid,gid); input_file.chmod(0o600)
            complete=root/name; complete.mkdir(); os.chown(complete,0,gid); complete.chmod(0o750)
            db=complete/producer.DB; db.write_bytes(b'sealed')
            os.chown(db,0,gid); db.chmod(0o640)
            raw=producer.canonical_receipt(dict(version=1,snapshot=name,completed_at=now,
                snapshot_dev=complete.stat().st_dev,snapshot_inode=complete.stat().st_ino,
                db_dev=db.stat().st_dev,db_inode=db.stat().st_ino),now)
            r,sf,fd,cf=(os.open(x,producer.DIRFLAGS) for x in (root,stages,source,complete))
            try:
                entries={}; producer.stage_tree(fd,uid,time.monotonic()+10,observed=entries)
                captured=(producer.identity(os.fstat(fd)),entries)
                def review(source_name=source_name):
                    producer.review_selected_scratch(r,sf,fd,source_name,raw,gid,uid,
                        now,time.monotonic()+10,captured)
                with self.assertRaisesRegex(ValueError,'ScratchSelectionChanged'): review()
                producer.write_new(cf,'completion.json',raw,gid)
                producer.switch_selection(r,None,raw,gid,now)
                review()
                self.assertEqual(input_file.read_bytes(),b'input')
                with self.assertRaisesRegex(ValueError,'ScratchNameMismatch'): review('manual-copy')
                extra=source/'extra'; extra.write_bytes(b'unknown')
                os.chown(extra,uid,gid); extra.chmod(0o600)
                with self.assertRaisesRegex(ValueError,'ScratchIdentityChanged'): review()
                self.assertEqual(extra.read_bytes(),b'unknown')
                self.assertEqual(db.read_bytes(),b'sealed')
                self.assertEqual(producer.read_selection(r,gid,now),raw)
            finally:
                for handle in (cf,fd,sf,r):
                    os.close(handle)


    def test_selection_atomic_and_refuses_changed_prior(self):
        with tempfile.TemporaryDirectory() as scratch:
            root=Path(scratch); gid=os.getegid(); root.chmod(0o750)
            fd=os.open(root,producer.DIRFLAGS)
            try:
                now=int(time.time())
                def candidate(suffix):
                    name='auto-'+datetime.fromtimestamp(now-1,timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+f'{suffix:032x}'
                    p=root/name; p.mkdir(mode=0o750); p.chmod(0o750)
                    db=p/producer.DB; db.write_bytes(b'fixture'); db.chmod(0o640)
                    d,s=p.stat(),db.stat()
                    raw=producer.canonical_receipt(dict(version=1,snapshot=name,completed_at=now,snapshot_dev=d.st_dev,
                        snapshot_inode=d.st_ino,db_dev=s.st_dev,db_inode=s.st_ino),now)
                    child=os.open(p,producer.DIRFLAGS)
                    try: producer.write_new(child,'completion.json',raw,gid)
                    finally: os.close(child)
                    return raw
                old,new=candidate(1),candidate(2)
                producer.switch_selection(fd,None,old,gid,now)
                with self.assertRaisesRegex(ValueError,'SelectionChanged'):
                    producer.switch_selection(fd,None,new,gid,now)
                self.assertEqual(producer.read_selection(fd,gid,now),old)
                producer.switch_selection(fd,old,new,gid,now)
                self.assertEqual(producer.read_selection(fd,gid,now),new)
                self.assertTrue((root/producer.decode_receipt(old,now)['snapshot']).is_dir())
            finally:
                os.close(fd)


if __name__=='__main__':
    unittest.main()
