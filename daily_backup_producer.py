#!/usr/bin/env python3
"""Opt-in one-shot writer; never installs a timer or deletes any path."""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path('/var/lib/cafelauncher-backup-snapshots')
STAGING = Path('/var/lib/cafelauncher-backup-staging')
RELEASES = Path('/opt/cafelauncher-backend/releases')
CURRENT = RELEASES.parent / 'current'
DATA = Path('/var/lib/cafelauncher-backend')
DB = 'cafelauncher.sqlite3'
MAX_BYTES = 64 * 1024**3
RESERVE = 1024**3
MAX_NAMES = 8192
RUNTIME = 600
RECEIPT = re.compile(r'auto-([0-9]{8}T[0-9]{6}Z)-[a-f0-9]{32}\Z')
FIELDS = {'version', 'snapshot', 'completed_at', 'snapshot_dev', 'snapshot_inode', 'db_dev', 'db_inode'}
DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
FILEFLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def require(condition, category):
    if not condition:
        raise ValueError(category)


def deadline(end):
    require(time.monotonic() < end, 'WholeBackupDeadlineExceeded')


def stamp(name):
    match = RECEIPT.fullmatch(name) if isinstance(name, str) else None
    require(match is not None, 'BackupNameInvalid')
    return int(datetime.strptime(match.group(1), '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc).timestamp())


def canonical_receipt(value, now):
    require(type(value) is dict and set(value) == FIELDS, 'ReceiptFieldsInvalid')
    require(type(value['version']) is int and value['version'] == 1, 'ReceiptVersionInvalid')
    created = stamp(value['snapshot'])
    require(type(value['completed_at']) is int and max(0,created) <= value['completed_at'] <= now
            and value['completed_at'] - created <= 3600, 'ReceiptTimeInvalid')
    require(all(type(value[k]) is int and 0 <= value[k] < (1 << 64) for k in
                ('snapshot_dev','snapshot_inode','db_dev','db_inode'))
            and value['snapshot_inode'] > 0 and value['db_inode'] > 0, 'ReceiptIdentityInvalid')
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode('ascii')


def decode_receipt(raw, now):
    require(len(raw) <= 1024, 'ReceiptTooLarge')
    value = json.loads(raw.decode('ascii'))
    require(raw == canonical_receipt(value, now), 'ReceiptNotCanonical')
    return value


def identity(s):
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink, s.st_uid, s.st_gid, s.st_mode)


def exact_dir(fd, uid, gid, mode):
    s = os.fstat(fd)
    require(stat.S_ISDIR(s.st_mode) and (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode)) == (uid,gid,mode), 'DirectoryAuthorityInvalid')
    return s


def exact_file(fd, uid, gid, mode):
    s = os.fstat(fd)
    require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode)) == (uid,gid,mode), 'FileAuthorityInvalid')
    return s


def read_receipt(root_fd, name, gid):
    fd = os.open(name, FILEFLAGS, dir_fd=root_fd)
    with os.fdopen(fd, 'rb') as f:
        before = exact_file(f.fileno(), 0, gid, 0o640)
        raw = f.read(1025)
        require(identity(before) == identity(os.fstat(f.fileno())) == identity(os.stat(name, dir_fd=root_fd, follow_symlinks=False)), 'ReceiptChanged')
        return raw


def held_snapshot(root_fd, raw, gid, now):
    value = decode_receipt(raw, now)
    fd = os.open(value['snapshot'], DIRFLAGS, dir_fd=root_fd)
    try:
        d = exact_dir(fd, 0, gid, 0o750)
        db = os.open(DB, FILEFLAGS, dir_fd=fd)
        try:
            s = exact_file(db, 0, gid, 0o640)
            require((d.st_dev,d.st_ino,s.st_dev,s.st_ino) == tuple(value[k] for k in
                    ('snapshot_dev','snapshot_inode','db_dev','db_inode')), 'SnapshotIdentityInvalid')
            require(read_receipt(fd, 'completion.json', gid) == raw, 'CompletionReceiptDiffers')
            require(not any(x in os.listdir(fd) for x in (DB+'-wal', DB+'-shm', DB+'-journal')), 'SnapshotSidecarsPresent')
        finally:
            os.close(db)
    finally:
        os.close(fd)
    return value


def read_selection(root_fd, gid, now):
    try:
        raw = read_receipt(root_fd, 'selected.json', gid)
    except FileNotFoundError:
        return None
    held_snapshot(root_fd, raw, gid, now)
    return raw


def write_new(fd, name, raw, gid):
    f = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    with os.fdopen(f, 'wb') as out:
        out.write(raw)
        out.flush()
        os.fchown(out.fileno(), 0, gid)
        os.fchmod(out.fileno(), 0o640)
        os.fsync(out.fileno())
    os.fsync(fd)


def switch_selection(root_fd, previous, raw, gid, now):
    held_snapshot(root_fd, raw, gid, now)
    require(read_selection(root_fd, gid, now) == previous, 'SelectionChanged')
    tmp = '.selector-' + secrets.token_hex(16)
    write_new(root_fd, tmp, raw, gid)
    require(read_selection(root_fd, gid, now) == previous, 'SelectionChanged')
    os.replace(tmp, 'selected.json', src_dir_fd=root_fd, dst_dir_fd=root_fd)
    # Failure after atomic rename is uncertain; never schedule retention then.
    os.fsync(root_fd)
    require(read_selection(root_fd, gid, now) == raw, 'SelectionReadbackFailed')


def retention_plan(receipts, selected, prior, now):
    """Pure planning only; input must first be individually held/verified by caller."""
    receipts = tuple(receipts)
    rows = [decode_receipt(raw, now) for raw in receipts]
    require(len({r['snapshot'] for r in rows}) == len(rows), 'DuplicateReceipt')
    ordered = sorted(rows, key=lambda r:(r['completed_at'], r['snapshot']), reverse=True)
    protected = {r['snapshot'] for r in ordered[:7]}
    for raw in (selected, prior):
        if raw is not None:
            name = decode_receipt(raw, now)['snapshot']
            require(raw in receipts, 'ProtectedReceiptUnverified')
            protected.add(name)
    return tuple(r['snapshot'] for r in ordered if r['snapshot'] not in protected)


def run_child(argv, uid, gid, end, cwd):
    deadline(end)
    # Fixed trusted Python only, no shell, no inherited credentials, no stderr leak.
    with subprocess.Popen(argv, cwd=cwd, env={'PATH':'/usr/bin:/bin','LANG':'C','CAFELAUNCHER_DATA_DIR':str(DATA)},
                          user=uid, group=gid, extra_groups=[], umask=0o077, start_new_session=True,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
        try:
            require(p.wait(timeout=max(0.01,end-time.monotonic())) == 0, 'BackupChildFailed')
        except BaseException:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
            raise


def stage_tree(fd, uid, end, prefix=(), depth=0, *, observed=None, device=None):
    deadline(end)
    require(depth <= 4, 'StagingDepthInvalid')
    result = set()
    if device is None:
        device = os.fstat(fd).st_dev
    for name in os.listdir(fd):
        require(re.fullmatch(r'[A-Za-z0-9_.-]{1,100}',name) and name not in ('.','..'), 'StagingNameInvalid')
        s = os.stat(name, dir_fd=fd, follow_symlinks=False)
        require(s.st_uid == uid and not stat.S_IMODE(s.st_mode) & 0o022, 'StagingAuthorityInvalid')
        parts = prefix + (name,)
        require(s.st_dev == device, 'StagingDeviceChanged')
        if observed is not None:
            require(parts not in observed and len(observed) < MAX_NAMES, 'StagingInventoryLimit')
            observed[parts] = identity(s)
        if stat.S_ISDIR(s.st_mode):
            child = os.open(name, DIRFLAGS, dir_fd=fd)
            try:
                require(identity(os.fstat(child)) == identity(s), 'StagingDirectoryChanged')
                result.add((parts, True))
                result.update(stage_tree(child, uid, end, parts, depth+1, observed=observed, device=device))
                require(identity(os.fstat(child)) == identity(s), 'StagingDirectoryChanged')
            finally:
                os.close(child)
        else:
            require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, 'StagingFileInvalid')
            result.add((parts, False))
        require(identity(os.stat(name, dir_fd=fd, follow_symlinks=False)) == identity(s), 'StagingEntryChanged')
        require(len(result) <= MAX_NAMES, 'StagingInventoryLimit')
    return result


def copy_file(source_root, target, parts, uid, gid, limit, end):
    fd = os.dup(source_root)
    try:
        for part in parts[:-1]:
            child = os.open(part, DIRFLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            s = os.fstat(fd)
            require(s.st_uid == uid and not stat.S_IMODE(s.st_mode) & 0o022, 'CopyDirectoryAuthorityInvalid')
        source = os.open(parts[-1], FILEFLAGS, dir_fd=fd)
        with os.fdopen(source, 'rb') as src:
            before = os.fstat(src.fileno())
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and before.st_uid == uid
                    and stat.S_IMODE(before.st_mode) == 0o600 and 0 < before.st_size <= limit, 'CopyFileInvalid')
            dest = target.joinpath(*parts)
            require(shutil.disk_usage(target).free >= RESERVE + before.st_size, 'SealDiskReserveUnavailable')
            with os.fdopen(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as out:
                total = 0
                for chunk in iter(lambda:src.read(1024*1024), b''):
                    deadline(end)
                    total += len(chunk)
                    require(total <= before.st_size, 'CopyLengthChanged')
                    out.write(chunk)
                require(total == before.st_size and identity(before) == identity(os.fstat(src.fileno())) ==
                        identity(os.stat(parts[-1],dir_fd=fd,follow_symlinks=False)), 'CopySourceChanged')
                out.flush()
                os.fchown(out.fileno(),0,gid)
                os.fchmod(out.fileno(),0o640)
                os.fsync(out.fileno())
            return total
    finally:
        os.close(fd)


def seal(source_fd, target, uid, gid, end, inventory_reader):
    # Destination is root-created mode0700; backend-owned files never get chowned.
    source_root = identity(os.fstat(source_fd))
    observed = {}
    first = stage_tree(source_fd, uid, end, observed=observed)
    db_size = copy_file(source_fd,target,(DB,),uid,gid,MAX_BYTES,end)
    inventory = inventory_reader(target/DB)
    expected_files = {(DB,), *inventory}
    expected_dirs = {('releases',),('tools',)}
    expected_dirs.update(parts[:n] for parts in inventory for n in range(1,len(parts)))
    expected = {(p,False) for p in expected_files} | {(p,True) for p in expected_dirs}
    require(first == expected and db_size+sum(size for size,_ in inventory.values()) <= MAX_BYTES, 'SealInventoryDiffers')
    for parts in sorted(expected_dirs,key=lambda p:(len(p),p)):
        target.joinpath(*parts).mkdir(mode=0o700)
    for parts,(size,_) in inventory.items():
        require(copy_file(source_fd,target,parts,uid,gid,size,end)==size, 'SealAssetSizeDiffers')
    final = {}
    require(stage_tree(source_fd,uid,end,observed=final)==expected and observed==final
            and identity(os.fstat(source_fd))==source_root, 'StagingInventoryChanged')
    # Closed target inventory before exposure, no SQLite sidecars.
    actual = {(tuple(p.relative_to(target).parts),p.is_dir()) for p in target.rglob('*')}
    require(actual == expected, 'SealedInventoryDiffers')
    for parts in sorted(expected_dirs,key=lambda p:(-len(p),p)):
        fd = os.open(target.joinpath(*parts), DIRFLAGS)
        try:
            os.fchown(fd,0,gid); os.fchmod(fd,0o750); os.fsync(fd)
        finally:
            os.close(fd)
    return source_root, observed


def review_selected_scratch(root_fd, stage_fd, source_fd, source_name, raw, gid, uid, now, end, captured):
    """Read-only continuity check, NOT cleanup authority or scope quiescence."""
    candidate = decode_receipt(raw, now)
    require(source_name == "input-"+candidate["snapshot"][5:], "ScratchNameMismatch")
    exact_dir(root_fd,0,gid,0o750)
    exact_dir(stage_fd,0,gid,0o710)
    exact_dir(source_fd,uid,gid,0o700)
    require(read_selection(root_fd,gid,now) == raw, "ScratchSelectionChanged")
    origin, entries = captured
    current = {}
    stage_tree(source_fd,uid,end,observed=current)
    require(current == entries and identity(os.fstat(source_fd)) == origin ==
            identity(os.stat(source_name,dir_fd=stage_fd,follow_symlinks=False)), "ScratchIdentityChanged")
    deadline(end)
    require(read_selection(root_fd,gid,now) == raw, "ScratchSelectionChanged")


def trusted_source():
    # Pin this invocation to the current root-owned immutable deployed checkout.
    release = Path(__file__).resolve().parent
    require(release.parent == RELEASES and re.fullmatch(r'[0-9a-f]{40}',release.name)
            and CURRENT.resolve() == release, 'TrustedReleaseRequired')
    for p in (RELEASES.parent,RELEASES,release,release/'backup.py',release/'backend_health_alerts.py',release/'server.py'):
        s = p.lstat()
        require(s.st_uid == 0 and not stat.S_IMODE(s.st_mode) & 0o022 and not stat.S_ISLNK(s.st_mode), 'ReleaseAuthorityInvalid')
    return release


def create_one(*, retain_seven=False):
    require(sys.platform == 'linux' and os.geteuid() == 0, 'RootLinuxRequired')
    require(ROOT.resolve()==ROOT and STAGING.resolve()==STAGING, 'BackupRootInvalid')
    import fcntl
    import pwd
    release = trusted_source()
    require(type(retain_seven) is bool, 'RetentionOptInInvalid')
    if retain_seven:
        companion = release/'daily_backup_retention.py'
        entry = companion.lstat()
        require(stat.S_ISREG(entry.st_mode) and entry.st_uid==0
                and not stat.S_IMODE(entry.st_mode)&0o022, 'RetentionSourceInvalid')
    account = pwd.getpwnam('cafelauncher'); uid,gid=account.pw_uid,account.pw_gid
    require(uid>0 and gid>0, 'BackendUserInvalid')
    sys.path.insert(0,str(release))
    import backup  # trusted checkout only; inventory reader reads sealed DB, never live data
    end=time.monotonic()+RUNTIME
    root_fd=os.open(ROOT,DIRFLAGS); stage_fd=os.open(STAGING,DIRFLAGS)
    try:
        r=exact_dir(root_fd,0,gid,0o750); s=exact_dir(stage_fd,0,gid,0o710)
        require(r.st_dev==s.st_dev, 'StagingFilesystemDiffers')
        lock=os.open('.daily.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600,dir_fd=root_fd)
        try:
            l=os.fstat(lock)
            require(stat.S_ISREG(l.st_mode) and l.st_uid==0 and l.st_nlink==1 and stat.S_IMODE(l.st_mode)==0o600,'ProducerLockInvalid')
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            previous=read_selection(root_fd,gid,int(time.time()))
            suffix=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+secrets.token_hex(16)
            name='auto-'+suffix
            source=STAGING/('input-'+suffix)
            target=ROOT/('.seal-'+suffix)
            os.mkdir(source.name,0o700,dir_fd=stage_fd)
            fd=os.open(source.name,DIRFLAGS,dir_fd=stage_fd)
            try:
                os.fchown(fd,uid,gid); os.fchmod(fd,0o700)
                backup_code=('import sys; sys.path.insert(0,sys.argv[1]); import backup; '
                             'sys.argv=["backup.py","--published-only",sys.argv[2]]; sys.exit(backup.main())')
                run_child(['/usr/bin/python3','-I','-c',backup_code,str(release),str(source)],uid,gid,end,release)
                exact_dir(fd,uid,gid,0o700)
                require(identity(os.fstat(fd))==identity(os.stat(source.name,dir_fd=stage_fd,follow_symlinks=False)),'StagingRootChanged')
                os.mkdir(target.name,0o700,dir_fd=root_fd)
                # Root-owned independent copy; stage never becomes the selected path.
                captured=seal(fd,target,uid,gid,end,backup._published_inventory)
                dest_fd=os.open(target.name,DIRFLAGS,dir_fd=root_fd)
                try:
                    os.fchown(dest_fd,0,gid); os.fchmod(dest_fd,0o750); os.fsync(dest_fd)
                    require(name not in os.listdir(root_fd),'SnapshotExists')
                    os.rename(target.name,name,src_dir_fd=root_fd,dst_dir_fd=root_fd)
                    os.fsync(root_fd)
                    check_code=('import sys; sys.path.insert(0,sys.argv[1]); import backend_health_alerts as h; '
                                'from pathlib import Path; sys.exit(0 if h.completed_backup_status(Path(sys.argv[2]))=="verified" else 71)')
                    run_child(['/usr/bin/python3','-I','-c',check_code,str(release),str(ROOT/name)],uid,gid,end,release)
                    d=exact_dir(dest_fd,0,gid,0o750)
                    db_fd=os.open(DB,FILEFLAGS,dir_fd=dest_fd)
                    try:
                        db=exact_file(db_fd,0,gid,0o640)
                    finally:
                        os.close(db_fd)
                    completed=int(time.time()); deadline(end)
                    raw=canonical_receipt(dict(version=1,snapshot=name,completed_at=completed,snapshot_dev=d.st_dev,
                                               snapshot_inode=d.st_ino,db_dev=db.st_dev,db_inode=db.st_ino),completed)
                    write_new(dest_fd,'completion.json',raw,gid)
                    deadline(end)
                    switch_selection(root_fd,previous,raw,gid,completed)
                    # Post-commit scratch identity failures do not invalidate the verified snapshot.
                    # No cleanup is authorized; the child scope cannot yet prove quiescence.
                    try:
                        review_selected_scratch(root_fd,stage_fd,fd,source.name,raw,gid,uid,completed,end,captured)
                    except Exception:
                        print("BackupScratchIdentityUncertain",file=sys.stderr)
                        if retain_seven and previous is not None:
                            print("BackupCompletedSelectedRetentionUnavailable",file=sys.stderr)
                            return 72
                    else:
                        print("BackupScratchRetainedAwaitingSupervisedCleanup",file=sys.stderr)
                    # Deliberately inline: only this post-switch branch may invoke
                    # retention, after actual verification and durable selection,
                    # using prior captured under the continuously held original
                    # writer lock. No separate lock re-acquisition or sweep entry.
                    # A first selection has no prior receipt; never delete then.
                    if retain_seven and previous is not None:
                        try:
                            import daily_backup_retention
                            require(Path(daily_backup_retention.__file__).resolve()==companion,
                                    'RetentionSourceInvalid')
                            def verify(candidate):
                                run_child(['/usr/bin/python3','-I','-c',check_code,str(release),str(candidate)],
                                          uid,gid,end,release)
                                return True
                            daily_backup_retention._retain(root_fd,ROOT,raw,previous,gid,end,
                                                          backup._published_inventory,verify)
                        except Exception:
                            # Selection has already durably committed. Retention
                            # uncertainty is distinct; do not roll back or retry.
                            print('BackupCompletedSelectedRetentionUnavailable',file=sys.stderr)
                            return 72
                finally:
                    os.close(dest_fd)
            finally:
                os.close(fd)
        finally:
            os.close(lock)
    finally:
        os.close(stage_fd); os.close(root_fd)
    # No scratch deletion in this source branch.
    print('BackupCompletedSelected')
    return 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--create-one',action='store_true')
    parser.add_argument('--retain-seven',action='store_true',
                        help='Explicit opt-in only with a newly created verified backup')
    args=parser.parse_args()
    if not args.create_one:
        parser.error('Explicit one-shot creation required; no default action')
    try:
        return create_one(retain_seven=args.retain_seven)
    except Exception:
        print('BackupUnavailableOrSelectionUncertain',file=sys.stderr)
        return 71
    return 0


if __name__=='__main__':
    raise SystemExit(main())
