"""Retention tests only use unique disposable temp roots, never production."""
import os
import stat
import tempfile
import time
import unittest
import sys
import subprocess
from unittest.mock import patch
from pathlib import Path

import daily_backup_producer as producer
import daily_backup_retention as retention
from test_daily_backup_producer import receipt


class RetentionDefaultTests(unittest.TestCase):
    def test_default_off_and_no_standalone_retention_or_lock_entry(self):
        self.assertFalse(hasattr(retention,'retain_after_selection'))
        with patch.object(producer,'create_one',return_value=0) as create, patch.object(sys,'argv',['producer','--create-one']):
            self.assertEqual(producer.main(),0)
            create.assert_called_once_with(retain_seven=False)
        with patch.object(producer,'create_one') as create, patch.object(sys,'argv',['producer','--retain-seven']):
            with self.assertRaises(SystemExit) as error: producer.main()
            self.assertEqual(error.exception.code,2)
            create.assert_not_called()
        result=subprocess.run([sys.executable,'-B',retention.__file__],capture_output=True,timeout=5)
        self.assertNotEqual(result.returncode,0)
        self.assertIn(b'newly completed producer transaction',result.stderr)


@unittest.skipUnless(__import__('sys').platform=='linux' and os.geteuid()==0,
                     'Actual disposable Linux root fixture required')
class RootRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.gid=os.getegid()
        self.root.chmod(0o750)
        self.fd=os.open(self.root,producer.DIRFLAGS)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(os.close,self.fd)
        self.now=int(time.time())
        self.raws=[]
        self.bad=set()
        self.names=[]
        for index in range(10):
            # Fixture bytes and synthetic receipts test retention mechanics only,
            # not a real SQLite proof. Integrated Linux API fixture remains required.
            when=self.now-index*86400
            data=producer.decode_receipt(receipt(when,index+1),self.now)
            name=data['snapshot']; self.names.append(name)
            snap=self.root/name
            snap.mkdir(mode=0o750)
            for child in ('tools','releases'):
                (snap/child).mkdir(mode=0o750)
            (snap/producer.DB).write_bytes(b'disposable fixture')
            (snap/producer.DB).chmod(0o640)
            snap.chmod(0o750)
            for p in (snap,*snap.iterdir()):
                os.chown(p,0,self.gid)
                p.chmod(0o750 if p.is_dir() else 0o640)
            s=snap.stat(); db=(snap/producer.DB).stat()
            data.update(snapshot_dev=s.st_dev,snapshot_inode=s.st_ino,db_dev=db.st_dev,db_inode=db.st_ino)
            raw=producer.canonical_receipt(data,self.now)
            self.raws.append(raw)
            d=os.open(snap,producer.DIRFLAGS)
            try:
                producer.write_new(d,'completion.json',raw,self.gid)
            finally:
                os.close(d)
        producer.switch_selection(self.fd,None,self.raws[0],self.gid,self.now)

    def run_retention(self, selected=None, prior=None, verify=None):
        return retention._retain(self.fd,self.root,selected or self.raws[0],
            self.raws[8] if prior is None else prior,self.gid,time.monotonic()+15,
            lambda _: {}, verify or (lambda p:p.name not in self.bad))

    def test_only_eligible_seven_plus_prior_and_unrelated_preserved(self):
        extra=self.root/'manual'
        extra.mkdir()
        failed=self.root/'failed-stage'
        failed.mkdir()
        (self.root/'.retention-already-unknown').mkdir()
        self.assertEqual(self.run_retention(),2)
        self.assertTrue(extra.is_dir() and failed.is_dir() and
                        (self.root/'.retention-already-unknown').is_dir())
        self.assertEqual({p.name for p in self.root.iterdir() if producer.RECEIPT.fullmatch(p.name)},
                         set(self.names[:7]+[self.names[8]]))

    def test_failed_snapshot_and_unexpected_inventory_do_not_count(self):
        self.bad.add(self.names[1])
        extra=self.root/self.names[9]/'unexpected'
        extra.write_bytes(b'not inventory'); extra.chmod(0o640)
        self.assertEqual(self.run_retention(),0)
        self.assertTrue(extra.exists() and (self.root/self.names[1]).is_dir())

    def test_symlink_and_hardlink_not_followed_or_removed(self):
        target=self.root/'manual-file'
        target.write_bytes(b'untouched')
        a=self.root/self.names[7]/'symlink'
        a.symlink_to(target)
        b=self.root/self.names[9]/'hardlink'
        os.link(target,b)
        self.assertEqual(self.run_retention(),0)
        self.assertTrue(a.is_symlink() and b.is_file())
        self.assertEqual(target.read_bytes(),b'untouched')

    def test_missing_prior_refuses_all_mutations(self):
        with self.assertRaisesRegex(ValueError,'NewSelectionRequired'):
            retention._retain(self.fd,self.root,self.raws[0],None,self.gid,time.monotonic()+15,
                              lambda _: {},lambda _:True)
        self.assertTrue(all((self.root/n).is_dir() for n in self.names))

    def test_protected_receipt_mismatch_refuses_all_mutations(self):
        data=producer.decode_receipt(self.raws[8],self.now)
        data['completed_at']-=1
        changed=producer.canonical_receipt(data,self.now)
        with self.assertRaises(ValueError):
            self.run_retention(prior=changed)
        self.assertTrue(all((self.root/n).is_dir() for n in self.names))

    def test_selection_change_before_candidate_mutation_refuses(self):
        seen={}
        def changed(p):
            seen[p.name]=seen.get(p.name,0)+1
            if seen[p.name]==2:
                producer.switch_selection(self.fd,self.raws[0],self.raws[1],self.gid,self.now)
            return True
        with self.assertRaisesRegex(ValueError,'RetentionSelectionChanged'):
            self.run_retention(verify=changed)
        self.assertTrue(all((self.root/n).is_dir() for n in self.names))

    def test_candidate_changed_on_second_verification_never_quarantined(self):
        seen={}
        def changed(p):
            seen[p.name]=seen.get(p.name,0)+1
            if seen[p.name]==2:
                target=p/'new-entry'
                target.write_bytes(b'unknown')
                target.chmod(0o640)
            return True
        with self.assertRaisesRegex(ValueError,'RetentionCandidateChanged'):
            self.run_retention(verify=changed)
        self.assertTrue(all((self.root/n).is_dir() for n in self.names))


    def test_interrupted_quarantine_is_not_resumed_or_recounted(self):
        from unittest.mock import patch
        with patch.object(retention,'delete_tree',side_effect=OSError('fixture interrupted')):
            with self.assertRaises(OSError):
                self.run_retention()
        quarantines=list(self.root.glob('.retention-*'))
        self.assertEqual(len(quarantines),1)
        self.assertTrue((quarantines[0]/producer.DB).is_file())
        self.assertEqual(producer.read_selection(self.fd,self.gid,self.now),self.raws[0])
        self.assertTrue((self.root/self.names[8]).is_dir())
        self.assertEqual(self.run_retention(),1)
        self.assertTrue((quarantines[0]/producer.DB).is_file())



@unittest.skipUnless(sys.platform=='linux' and os.geteuid()==0,
                     'Actual disposable Linux root fixture required')
class RootWriterRetentionIntegration(unittest.TestCase):
    def test_real_nonroot_writer_verifier_and_retention_under_original_lock(self):
        import hashlib
        import pwd
        import shutil
        import sqlite3
        from contextlib import closing
        owner=pwd.getpwnam('nobody')
        self.assertGreater(owner.pw_uid,0); self.assertGreater(owner.pw_gid,0)
        with tempfile.TemporaryDirectory() as temp:
            sandbox=Path(temp).resolve()
            sandbox.chmod(0o755)  # nonroot child can traverse this unique fixture
            base=sandbox/'deployment'
            release=base/'releases'/('a'*40)
            release.mkdir(parents=True,mode=0o755)
            for d in (base,base/'releases',release):
                d.chmod(0o755)
            (base/'current').symlink_to(release)
            for source in ('daily_backup_producer.py','daily_backup_retention.py','backup.py',
                           'backend_health_alerts.py','server.py','validation.py','error_reports.py'):
                shutil.copyfile(Path(__file__).parent/source,release/source)
                (release/source).chmod(0o644)
            live=sandbox/'live'; root=sandbox/'completed'; stages=sandbox/'staging'
            for directory,uid,mode in ((live,owner.pw_uid,0o700),(root,0,0o750),(stages,0,0o710)):
                directory.mkdir(); os.chown(directory,uid,owner.pw_gid); directory.chmod(mode)
            db=live/producer.DB
            payload=b'genuine-disposable-published-asset'
            sha=hashlib.sha256(payload).hexdigest()
            with closing(sqlite3.connect(db)) as c,c:
                c.execute('CREATE TABLE releases(version TEXT,launcher_size INT,launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)')
                c.execute('CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)')
                c.execute('CREATE TABLE profiles(value TEXT)')
                c.execute('INSERT INTO profiles VALUES("fixture")')
                c.execute('INSERT INTO releases VALUES(?,?,?,?,?)',('2026.11.07.1',len(payload),sha,len(payload),sha))
                c.execute('INSERT INTO tool_assets VALUES(?,?,?,?)',('logihub','1.0.0',len(payload),sha))
            for name in ('releases/2026.11.07.1/launcher.bin','releases/2026.11.07.1/graphics-module.ps1',
                         'tools/logihub/1.0.0/asset.bin'):
                p=live/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(payload)
            for p in live.rglob('*'):
                os.chown(p,owner.pw_uid,owner.pw_gid)
                p.chmod(0o700 if p.is_dir() else 0o600)
            now=int(time.time())
            # Old historical fixtures have real closed DB and assets. Their
            # canonical receipts are test setup only; the real nonroot verifier
            # must independently accept their exact inventory before retention.
            for index in range(9):
                data=producer.decode_receipt(receipt(now-(index+1)*86400,index+1),now)
                snap=root/data['snapshot']
                shutil.copytree(live,snap)
                for p in (snap,*snap.rglob('*')):
                    os.chown(p,0,owner.pw_gid); p.chmod(0o750 if p.is_dir() else 0o640)
                s=snap.stat(); d=(snap/producer.DB).stat()
                data.update(snapshot_dev=s.st_dev,snapshot_inode=s.st_ino,db_dev=d.st_dev,db_inode=d.st_ino)
                fd=os.open(snap,producer.DIRFLAGS)
                try:producer.write_new(fd,'completion.json',producer.canonical_receipt(data,now),owner.pw_gid)
                finally:os.close(fd)
            # Isolated child loads byte-identical source from root-owned temp
            # deployment. Only path/account routing is redirected. The real
            # producer run_child changes actual UID/GID; both actual backup.py
            # and completed_backup_status execute, no mocked verifier result.
            code="""import os, pwd, sys, time
from pathlib import Path
release=Path(sys.argv[1]); sandbox=release.parents[2]
sys.path.insert(0,str(release))
import daily_backup_producer as p
import daily_backup_retention as r
p.RELEASES=release.parent; p.CURRENT=release.parent.parent/'current'
p.ROOT=sandbox/'completed'; p.STAGING=sandbox/'staging'; p.DATA=sandbox/'live'
real_account=pwd.getpwnam('nobody')
real_lookup=pwd.getpwnam
pwd.getpwnam=lambda name:real_account if name=='cafelauncher' else real_lookup(name)
child=p.run_child
def redirected(argv,uid,gid,end,cwd):
    assert uid==real_account.pw_uid and gid==real_account.pw_gid and uid>0 and gid>0
    argv=list(argv)
    if 'completed_backup_status' in argv[3]:
        marker='from pathlib import Path; sys.exit('
        assert argv[3].count(marker)==1
        argv[3]=argv[3].replace(marker,'from pathlib import Path; h.COMPLETED_BACKUP_ROOT=Path('+repr(str(p.ROOT))+'); sys.exit(')
    child(argv,uid,gid,end,cwd)
p.run_child=redirected
def names():return {x.name for x in p.ROOT.iterdir() if p.RECEIPT.fullmatch(x.name)}
assert len(names())==9 and not (p.ROOT/'selected.json').exists()
assert p.create_one(retain_seven=True)==0
assert len(names())==10, 'first selection without prior must never delete'
prior=(p.ROOT/'selected.json').read_bytes()
before=names()
real_retain=r._retain
observed=[]
def observe(fd,root,selected,previous,gid,end,inventory_reader,verify):
    assert previous==prior and selected!=prior
    assert scratch_checks==[selected], 'scratch evidence must precede retention'
    assert p.read_selection(fd,gid,int(time.time()))==selected
    # Demonstrate original producer lock remains held: independent open
    # description must fail nonblocking exclusive acquisition.
    import fcntl
    probe=os.open('.daily.lock',os.O_RDWR|os.O_NOFOLLOW,dir_fd=fd)
    try:
        try:fcntl.flock(probe,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:pass
        else:raise AssertionError('original producer lock not held')
    finally:os.close(probe)
    raws=[(root/name/'completion.json').read_bytes() for name in names()]
    expected=set(p.retention_plan(raws,selected,previous,int(time.time())))
    assert expected and expected<=before
    count=real_retain(fd,root,selected,previous,gid,end,inventory_reader,verify)
    assert count==len(expected)
    observed.append(expected)
    return count
r._retain=observe
scratch_checks=[]
real_scratch_review=p.review_selected_scratch
def scratch_review(*args):
    result=real_scratch_review(*args)
    scratch_checks.append(args[4])
    return result
p.review_selected_scratch=scratch_review
assert p.create_one(retain_seven=True)==0 and len(observed)==1
assert scratch_checks==[(p.ROOT/'selected.json').read_bytes()]
assert before-names()==observed[0]
assert p.decode_receipt(prior,int(time.time()))['snapshot'] in names()
assert not any(x.name.startswith('.retention-') for x in p.ROOT.iterdir())
# A changed/uncertain input after durable selection must prevent retention.
# This injects a refusal at the reviewed boundary, not a fake successful proof.
before=names()
prior=(p.ROOT/'selected.json').read_bytes()
def refuse_scratch(*args):
    raise ValueError('ScratchIdentityChanged')
p.review_selected_scratch=refuse_scratch
assert p.create_one(retain_seven=True)==72
assert len(observed)==1 and before<names()
assert (p.ROOT/'selected.json').read_bytes()!=prior
assert p.decode_receipt(prior,int(time.time()))['snapshot'] in names()
print('REAL_DISPOSABLE_WRITER_RETENTION_PASS')
"""
            result=subprocess.run([sys.executable,'-I','-B','-c',code,str(release)],
                                  capture_output=True,text=True,timeout=120)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('REAL_DISPOSABLE_WRITER_RETENTION_PASS',result.stdout)


if __name__=='__main__':
    unittest.main()
