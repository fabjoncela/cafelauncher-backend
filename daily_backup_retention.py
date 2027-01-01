"""Optional retention companion; not a standalone CLI or scheduler.

Call only inside the successful new-selection branch of the reviewed daily
producer, with its existing continuously held lock and exact prior receipt.
"""
from __future__ import annotations

import os
import re
import secrets
import stat
import sys
import time
from pathlib import Path

import daily_backup_producer as producer

MAX_CANDIDATES = 128
# Include root, DB, receipt, all directory entries in the producer bound.
MAX_ENTRIES = producer.MAX_NAMES + 2


def mount_id(fd):
    with open(f'/proc/self/fdinfo/{fd}', encoding='ascii') as stream:
        values = [line.split()[1] for line in stream if line.startswith('mnt_id:')]
    producer.require(len(values) == 1 and values[0].isdigit(), 'MountIdentityUnavailable')
    return int(values[0])


def directory_id(st):
    return st.st_dev, st.st_ino, st.st_uid, st.st_gid, st.st_mode


def assert_root(root_fd, root, gid):
    st = producer.exact_dir(root_fd, 0, gid, 0o750)
    current = os.open(root,producer.DIRFLAGS)
    try:
        producer.require(directory_id(st)==directory_id(producer.exact_dir(current,0,gid,0o750))
                         ==directory_id(root.lstat())
                         and mount_id(root_fd)==mount_id(current),'RetentionRootChanged')
        return mount_id(root_fd)
    finally:
        os.close(current)


def open_entry(parent, name, is_dir, gid, mount, expected=None):
    fd = os.open(name, producer.DIRFLAGS if is_dir else producer.FILEFLAGS, dir_fd=parent)
    try:
        st = (producer.exact_dir(fd, 0, gid, 0o750) if is_dir
              else producer.exact_file(fd, 0, gid, 0o640))
        producer.require(mount_id(fd) == mount, 'RetentionMountChanged')
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
        producer.require(producer.identity(st) == producer.identity(current), 'RetentionEntryChanged')
        if expected is not None:
            producer.require(producer.identity(st) == expected, 'RetentionEntryChanged')
        return fd, st
    except BaseException:
        os.close(fd)
        raise


def scan_tree(fd, gid, mount, end, prefix=(), result=None):
    """Exact ownership, mode, single links, no symlinks, no mount crossing."""
    if result is None:
        result = {}
    producer.deadline(end)
    producer.require(len(prefix) <= 4, 'RetentionDepthLimit')
    with os.scandir(fd) as entries:
        for entry in entries:
            producer.deadline(end)
            name = entry.name
            producer.require(re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', name)
                             and name not in ('.','..'), 'RetentionNameInvalid')
            parts = prefix + (name,)
            st = entry.stat(follow_symlinks=False)
            is_dir = stat.S_ISDIR(st.st_mode)
            child, actual = open_entry(fd, name, is_dir, gid, mount, producer.identity(st))
            try:
                producer.require(len(result) < MAX_ENTRIES, 'RetentionInventoryLimit')
                result[parts] = (is_dir, producer.identity(actual))
                if is_dir:
                    scan_tree(child, gid, mount, end, parts, result)
            finally:
                os.close(child)
    return result


def expected_paths(inventory):
    files = {(producer.DB,), ('completion.json',), *inventory}
    dirs = {('releases',),('tools',)}
    dirs.update(p[:n] for p in inventory for n in range(1,len(p)))
    return {(p,False) for p in files} | {(p,True) for p in dirs}


def inspect_candidate(root_fd, root, name, gid, mount, end, inventory_reader, verify):
    """Only exact completed and independently verified closed snapshots qualify."""
    producer.deadline(end)
    now = int(time.time())
    fd, st = open_entry(root_fd, name, True, gid, mount)
    try:
        raw = producer.read_receipt(fd, 'completion.json', gid)
        value = producer.held_snapshot(root_fd, raw, gid, now)
        producer.require(value['snapshot'] == name, 'RetentionReceiptNameDiffers')
        tree = scan_tree(fd,gid,mount,end)
        expected = expected_paths(inventory_reader(root/name/producer.DB))
        producer.require({(p,is_dir) for p,(is_dir,_) in tree.items()} == expected,
                         'RetentionClosedInventoryDiffers')
        producer.require(verify(root/name), 'RetentionVerificationUnavailable')
        producer.require(scan_tree(fd,gid,mount,end)==tree
                         and producer.held_snapshot(root_fd,raw,gid,now)==value
                         and producer.identity(st)==producer.identity(os.fstat(fd))
                         ==producer.identity(os.stat(name,dir_fd=root_fd,follow_symlinks=False)),
                         'RetentionCandidateChanged')
        return raw, tree, producer.identity(st)
    finally:
        os.close(fd)


def protected_unchanged(root_fd, selected, prior, gid):
    now = int(time.time())
    producer.require(producer.read_selection(root_fd,gid,now)==selected, 'RetentionSelectionChanged')
    if prior is not None:
        producer.held_snapshot(root_fd,prior,gid,now)


def empty_directory(fd):
    with os.scandir(fd) as entries:
        return next(entries,None) is None


def delete_tree(fd, tree, gid, mount, end, guard, prefix=()):
    """Delete only inventoried entries after an atomic root-private quarantine.

    Interrupted/uncertain partial quarantines stay isolated, never resumed by
    this function. The root trust domain excludes adversarial root writers.
    """
    children = sorted(p for p in tree if p[:-1] == prefix)
    for parts in children:
        producer.deadline(end)
        guard()
        is_dir, before = tree[parts]
        name = parts[-1]
        child, st = open_entry(fd,name,is_dir,gid,mount,before)
        try:
            if is_dir:
                delete_tree(child,tree,gid,mount,end,guard,parts)
                guard()
                producer.require(directory_id(os.fstat(child))==directory_id(st)
                                 ==directory_id(os.stat(name,dir_fd=fd,follow_symlinks=False)),
                                 'RetentionDirectoryChanged')
                producer.require(empty_directory(child), 'RetentionUnexpectedEntry')
                os.rmdir(name,dir_fd=fd)
            else:
                producer.require(producer.identity(os.fstat(child))==before
                                 ==producer.identity(os.stat(name,dir_fd=fd,follow_symlinks=False)),
                                 'RetentionFileChanged')
                os.unlink(name,dir_fd=fd)
        finally:
            os.close(child)
        os.fsync(fd)


def _retain(root_fd, root, selected, prior, gid, end, inventory_reader, verify):
    """Disposable-test seam. Production entry separately pins root and lock."""
    mount = assert_root(root_fd,root,gid)
    producer.require(selected is not None and selected != prior, 'NewSelectionRequired')
    protected_unchanged(root_fd,selected,prior,gid)
    qualified = {}
    # Count only matching auto paths; manual/failed/staging/quarantine untouched.
    with os.scandir(root_fd) as entries:
        names = []
        for entry in entries:
            producer.deadline(end)
            if producer.RECEIPT.fullmatch(entry.name):
                names.append(entry.name)
                producer.require(len(names)<=MAX_CANDIDATES,'RetentionCandidateLimit')
    for name in sorted(names):
        try:
            qualified[name] = inspect_candidate(root_fd,root,name,gid,mount,end,inventory_reader,verify)
        except (OSError, ValueError):
            # Unknown, failed or malformed candidate never counts/deletes.
            producer.deadline(end)
    plan = producer.retention_plan([x[0] for x in qualified.values()],selected,prior,int(time.time()))
    protected = tuple(raw for raw in (selected,prior) if raw is not None)
    protected_names={producer.decode_receipt(raw,int(time.time()))['snapshot'] for raw in protected}
    # Every protected exact receipt must have passed independent verification above.
    protected_unchanged(root_fd,selected,prior,gid)
    deleted=0
    for name in plan:
        # Reverify the exact candidate before mutation. Entire plan is bounded
        # and never recomputed from a partial/quarantined tree.
        producer.require(name not in protected_names,'RetentionProtectedCandidate')
        raw, tree, before = qualified[name]
        producer.require(inspect_candidate(root_fd,root,name,gid,mount,end,inventory_reader,verify)
                         == (raw,tree,before),'RetentionCandidateChanged')
        def guard():
            producer.deadline(end)
            producer.require(assert_root(root_fd,root,gid)==mount,'RetentionRootMountChanged')
            protected_unchanged(root_fd,selected,prior,gid)
        guard()
        fd, st = open_entry(root_fd,name,True,gid,mount,before)
        try:
            quarantine='.retention-'+secrets.token_hex(16)
            try:
                os.stat(quarantine,dir_fd=root_fd,follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError('RetentionQuarantineExists')
            # Same root, same mount, root-only writers serialized by lock.
            guard()
            producer.require(producer.identity(os.stat(name,dir_fd=root_fd,follow_symlinks=False))==before,
                             'RetentionCandidateChanged')
            os.rename(name,quarantine,src_dir_fd=root_fd,dst_dir_fd=root_fd)
            os.fsync(root_fd)
            def quarantine_guard():
                guard()
                producer.require(directory_id(os.fstat(fd))==directory_id(st)
                                 ==directory_id(os.stat(quarantine,dir_fd=root_fd,follow_symlinks=False)),
                                 'RetentionQuarantineChanged')
            quarantine_guard()
            producer.require(scan_tree(fd,gid,mount,end)==tree,'RetentionQuarantineInventoryChanged')
            # Unknown interruption after rename leaves private quarantine for
            # separate review; never automatically delete a quarantined path.
            delete_tree(fd,tree,gid,mount,end,quarantine_guard)
            quarantine_guard()
            producer.require(empty_directory(fd),'RetentionUnexpectedEntry')
            os.rmdir(quarantine,dir_fd=root_fd)
            os.fsync(root_fd)
            deleted+=1
        finally:
            os.close(fd)
    return deleted


def retain_after_selection(*, enabled=False, root_fd, lock_fd, selected, prior, end):
    """No action by default. Future reviewed producer calls with enabled=True.

    Must be called directly after durable successful selection, with original
    lock FD still continuously held. Never usable as an independent sweep.
    """
    if not enabled:
        return 0
    producer.require(enabled is True and sys.platform=='linux' and os.geteuid()==0,'RootLinuxRequired')
    import fcntl
    import pwd
    release = producer.trusted_source()
    st = Path(__file__).lstat()
    producer.require(Path(__file__).resolve().parent==release and stat.S_ISREG(st.st_mode)
                     and st.st_uid==0 and not stat.S_IMODE(st.st_mode)&0o022,'RetentionSourceInvalid')
    account = pwd.getpwnam('cafelauncher')
    uid,gid=account.pw_uid,account.pw_gid
    producer.require(uid>0 and gid>0 and producer.ROOT.resolve()==producer.ROOT,'RetentionAuthorityInvalid')
    lock = os.fstat(lock_fd)
    producer.require(stat.S_ISREG(lock.st_mode) and lock.st_uid==0 and lock.st_nlink==1
                     and stat.S_IMODE(lock.st_mode)==0o600
                     and producer.identity(lock)==producer.identity(os.stat('.daily.lock',dir_fd=root_fd,follow_symlinks=False)),
                     'RetentionLockInvalid')
    fcntl.flock(lock_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)  # same original open description
    import backup
    check_code=('import sys; sys.path.insert(0,sys.argv[1]); import backend_health_alerts as h; '
                'from pathlib import Path; sys.exit(0 if h.completed_backup_status(Path(sys.argv[2]))=="verified" else 71)')
    def verify(path):
        producer.run_child(['/usr/bin/python3','-I','-c',check_code,str(release),str(path)],uid,gid,end,release)
        return True
    return _retain(root_fd,producer.ROOT,selected,prior,gid,end,backup._published_inventory,verify)
