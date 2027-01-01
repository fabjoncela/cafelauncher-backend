"""Retention tests only use unique disposable temp roots, never production."""
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path

import daily_backup_producer as producer
import daily_backup_retention as retention
from test_daily_backup_producer import receipt


class RetentionDefaultTests(unittest.TestCase):
    def test_default_off_never_touches_arguments(self):
        self.assertEqual(retention.retain_after_selection(root_fd=None,lock_fd=None,
            selected=None,prior=None,end=None),0)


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


if __name__=='__main__':
    unittest.main()
