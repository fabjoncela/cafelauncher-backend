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
