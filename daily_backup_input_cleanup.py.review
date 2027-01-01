"""Private successful-input cleanup, only inside the guarded daily one-shot.

Never provide a standalone cleanup CLI or delete anything in snapshot roots.
The trusted backend service UID is the source authority, not a malicious-UID
isolation claim. Cgroup evidence covers only this unit's supervised children.
"""
from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import time
from pathlib import Path

from daily_backup_producer import DIRFLAGS, FILEFLAGS, MAX_NAMES, deadline, identity, require
from daily_backup_supervision_fixture_review import (
    _read_bounded, _verify_membership, mount_id, require_same_mount,
)

UNIT = "cafelauncher-daily-backup.service"
UNIT_PATH = Path("/etc/systemd/system") / UNIT
CGROUP_PATH = "/system.slice/" + UNIT
PRODUCER = "/opt/cafelauncher-backend/current/daily_backup_producer.py"
COMMAND = ["/usr/bin/python3", "-I", PRODUCER, "--create-one", "--cleanup-input", "--retain-seven"]


def verify_daily_scope():
    """Only the fixed installed unit, actual PID/command and kernel scope."""
    require(os.name == "posix" and os.geteuid() == 0, "ActualLinuxRootRequired")
    require(_read_bounded("/proc/1/comm").strip() == "systemd", "ActualSystemdRequired")
    require(_read_bounded("/proc/self/cgroup") == "0::"+CGROUP_PATH+"\n", "WrongDailyScope")
    cmdline = _read_bounded("/proc/self/cmdline").split("\0")
    require(cmdline == COMMAND+[""], "WrongDailyCommand")
    s = UNIT_PATH.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and s.st_nlink == 1
            and not stat.S_IMODE(s.st_mode)&0o022 and UNIT_PATH.resolve()==UNIT_PATH,
            "DailyUnitAuthorityInvalid")
    expected = {
        "Id":UNIT, "Type":"oneshot", "Transient":"no", "FragmentPath":str(UNIT_PATH),
        "DropInPaths":"", "KillMode":"control-group", "Delegate":"no",
        "ControlGroup":CGROUP_PATH, "MainPID":str(os.getpid()),
        "ProtectControlGroups":"yes", "PrivateMounts":"yes",
        "TimeoutStartUSec":"11min", "TimeoutStopUSec":"30s",
    }
    command = ["/usr/bin/systemctl","--system","show","--no-pager"]
    command.extend("--property="+key for key in expected)
    command.extend(["--",UNIT])
    raw=subprocess.run(command,check=True,capture_output=True,timeout=5,
                       env={"PATH":"/usr/bin:/bin","LANG":"C"}).stdout
    require(len(raw)<=8192,"DailyUnitPropertiesTooLarge")
    rows=raw.decode("ascii").splitlines()
    require(len(rows)==len(expected) and all("=" in row for row in rows)
            and dict(row.split("=",1) for row in rows)==expected, "WrongDailyUnitProperties")
    require(identity(UNIT_PATH.lstat())==identity(s),"DailyUnitChanged")
    require(os.readlink("/proc/self/ns/mnt")!=os.readlink("/proc/1/ns/mnt"),
            "PrivateMountNamespaceRequired")
    _verify_membership(CGROUP_PATH)
    require(_read_bounded("/proc/self/cgroup")=="0::"+CGROUP_PATH+"\n","DailyScopeChanged")


def _stable_dir(s):
    """Directory size, link count and change timestamps evolve during cleanup."""
    return (s.st_dev,s.st_ino,s.st_uid,s.st_gid,s.st_mode)


def _saved_dir(snapshot):
    return (snapshot[0],snapshot[1],snapshot[6],snapshot[7],snapshot[8])


def _closed_tree(fd, entries, mount, end, *, remove=False, prefix=()):
    """Read-only preflight or exact same-UID postorder cleanup on held fds."""
    deadline(end)
    require(len(prefix)<=4 and len(entries)<=MAX_NAMES,"ScratchCleanupInventoryLimit")
    require(mount_id(fd)==mount,"ScratchCleanupMountChanged")
    names={p[-1] for p in entries if len(p)==len(prefix)+1 and p[:-1]==prefix}
    require(set(os.listdir(fd))==names,"ScratchCleanupInventoryChanged")
    for name in sorted(names):
        deadline(end)
        require(re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name) and name not in (".",".."),
                "ScratchCleanupNameInvalid")
        parts=prefix+(name,)
        captured=entries[parts]
        before=os.stat(name,dir_fd=fd,follow_symlinks=False)
        require(identity(before)==captured,"ScratchCleanupIdentityChanged")
        directory=stat.S_ISDIR(before.st_mode)
        require(directory or (stat.S_ISREG(before.st_mode) and before.st_nlink==1),
                "ScratchCleanupTypeInvalid")
        child=os.open(name,DIRFLAGS if directory else FILEFLAGS,dir_fd=fd)
        try:
            require(identity(os.fstat(child))==captured,"ScratchCleanupIdentityChanged")
            require_same_mount(fd,child)
            if directory:
                _closed_tree(child,entries,mount,end,remove=remove,prefix=parts)
                if remove:
                    require(not os.listdir(child)
                            and _stable_dir(os.fstat(child))==_saved_dir(captured)
                            and identity(os.stat(name,dir_fd=fd,follow_symlinks=False))==
                            identity(os.fstat(child)), "ScratchCleanupDirectoryChanged")
                    os.rmdir(name,dir_fd=fd)
                else:
                    require(identity(os.fstat(child))==captured==
                            identity(os.stat(name,dir_fd=fd,follow_symlinks=False)),
                            "ScratchCleanupDirectoryChanged")
            else:
                require(identity(os.fstat(child))==captured==
                        identity(os.stat(name,dir_fd=fd,follow_symlinks=False)),
                        "ScratchCleanupFileChanged")
                if remove:
                    os.unlink(name,dir_fd=fd)
        finally:
            os.close(child)
    if remove:
        require(not os.listdir(fd),"ScratchCleanupNotEmpty")
        os.fsync(fd)


def validate_input_mounts(root_fd,stage_fd,source_fd,captured,end):
    require_same_mount(root_fd,stage_fd)
    require_same_mount(stage_fd,source_fd)
    root_identity,entries=captured
    require(identity(os.fstat(source_fd))==root_identity,"ScratchCleanupRootChanged")
    _closed_tree(source_fd,entries,mount_id(source_fd),end)
    require(identity(os.fstat(source_fd))==root_identity,"ScratchCleanupRootChanged")


def _worker(source_fd,captured,uid,gid,mount,end):
    """Private child only; inherited root authority is discarded before touching files."""
    for name in os.listdir("/proc/self/fd"):
        if name.isdecimal() and int(name)>2 and int(name)!=source_fd:
            try:
                os.close(int(name))
            except OSError:
                # The temporary fd used for listdir itself is already closed.
                pass
    os.setgroups([])
    os.setresgid(gid,gid,gid)
    os.setresuid(uid,uid,uid)
    require(uid>0 and gid>0 and os.getresuid()==(uid,uid,uid)
            and os.getresgid()==(gid,gid,gid) and not os.getgroups(),
            "ScratchCleanupChildIdentityInvalid")
    root_identity,entries=captured
    require(identity(os.fstat(source_fd))==root_identity and mount_id(source_fd)==mount,
            "ScratchCleanupRootChanged")
    _closed_tree(source_fd,entries,mount,end)
    require(identity(os.fstat(source_fd))==root_identity,"ScratchCleanupRootChanged")
    _closed_tree(source_fd,entries,mount,end,remove=True)


def _run_cleanup_worker(source_fd,captured,uid,gid,mount,end):
    """The caller must first verify its own supervised scope and held selection."""
    deadline(end)
    pid=os.fork()
    if pid==0:
        try:
            _worker(source_fd,captured,uid,gid,mount,end)
        except BaseException:
            os._exit(73)
        os._exit(0)
    while True:
        got,status=os.waitpid(pid,os.WNOHANG)
        if got==pid:
            require(os.WIFEXITED(status) and os.WEXITSTATUS(status)==0,"ScratchCleanupChildFailed")
            return
        if time.monotonic()>=end:
            # This exact unreaped child PID cannot have been reused.
            try:
                os.kill(pid,signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid,0)
            raise ValueError("ScratchCleanupDeadlineExceeded")
        time.sleep(.02)
