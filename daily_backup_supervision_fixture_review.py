"""Read-only disposable systemd fixture observer, not production cleanup authority."""
from __future__ import annotations

import os
import re
import stat
import subprocess
from pathlib import Path

_CGROUP = Path("/sys/fs/cgroup")
_UNIT = re.compile(r"/system.slice/(cafe-backup-supervision-fixture-[0-9a-f]{32}\.service)\Z")
_DIRFLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)


def require(condition, category):
    if not condition:
        raise ValueError(category)


def _read_bounded(path, limit=8192):
    with open(path, "rb") as f:
        data = f.read(limit + 1)
    require(len(data) <= limit, "EvidenceTooLarge")
    return data.decode("ascii")


def mount_id(fd):
    """Real kernel mount identifier for an already-open descriptor."""
    os.fstat(fd)
    data = _read_bounded(f"/proc/self/fdinfo/{fd}")
    rows = re.findall(r"^mnt_id:\s*([0-9]+)\s*$", data, re.MULTILINE)
    require(len(rows) == 1 and int(rows[0]) > 0, "MountIdentityUnavailable")
    return int(rows[0])


def require_same_mount(root_fd, child_fd):
    require(os.fstat(root_fd).st_dev == os.fstat(child_fd).st_dev
            and mount_id(root_fd) == mount_id(child_fd), "MountIdentityChanged")


def _one_cgroup_path():
    data = _read_bounded("/proc/self/cgroup")
    rows = data.splitlines()
    require(len(rows) == 1 and rows[0].startswith("0::"), "UnifiedCgroupRequired")
    path = rows[0][3:]
    match = _UNIT.fullmatch(path)
    require(match is not None, "NotDisposableFixtureScope")
    return path, match.group(1)


def _properties(unit):
    keys = ("Id", "Type", "Transient", "FragmentPath", "DropInPaths",
            "KillMode", "Delegate", "ControlGroup", "MainPID", "ProtectControlGroups",
            "PrivateMounts", "TimeoutStartUSec")
    command = ["/usr/bin/systemctl", "--system", "show", "--no-pager"]
    command.extend("--property=" + key for key in keys)
    command.extend(["--", unit])
    data = subprocess.run(command, check=True, capture_output=True, timeout=5,
                          env={"PATH": "/usr/bin:/bin", "LANG": "C"}).stdout
    require(len(data) <= 8192, "UnitPropertiesTooLarge")
    rows = data.decode("ascii").splitlines()
    require(len(rows) == len(keys) and all("=" in row for row in rows), "UnitPropertiesInvalid")
    props = dict(row.split("=", 1) for row in rows)
    require(set(props) == set(keys), "UnitPropertiesInvalid")
    return props


def _read_at(fd, name):
    leaf = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(leaf, "rb") as f:
        data = f.read(8193)
    require(len(data) <= 8192, "EvidenceTooLarge")
    return data.decode("ascii")


def _verify_membership(path):
    root = os.open(_CGROUP, _DIRFLAGS)
    fd = root
    try:
        require(os.statvfs(root).f_flag & os.ST_RDONLY, "CgroupViewWritable")
        for part in path[1:].split("/"):
            child = os.open(part, _DIRFLAGS, dir_fd=fd)
            try:
                require_same_mount(root, child)
                s = os.fstat(child)
                require(stat.S_ISDIR(s.st_mode) and s.st_uid == 0
                        and not stat.S_IMODE(s.st_mode) & 0o022, "CgroupDirectoryUntrusted")
            except BaseException:
                os.close(child)
                raise
            if fd != root:
                os.close(fd)
            fd = child
        for name in os.listdir(fd):
            s = os.stat(name, dir_fd=fd, follow_symlinks=False)
            require(stat.S_ISREG(s.st_mode), "UnexpectedCgroupChild")
        rows = _read_at(fd, "cgroup.procs").splitlines()
        require(rows == [str(os.getpid())], "UnexpectedCgroupProcess")
    finally:
        if fd != root:
            os.close(fd)
        os.close(root)


def verify_disposable_scope():
    """Demonstrates own unit membership only; no global FD or deletion claim."""
    require(os.name == "posix" and os.geteuid() == 0, "ActualLinuxRootRequired")
    require(_read_bounded("/proc/1/comm").strip() == "systemd", "ActualSystemdRequired")
    path, unit = _one_cgroup_path()
    props = _properties(unit)
    timeout = props.pop("TimeoutStartUSec")
    require(props == {
        "Id": unit, "Type": "oneshot", "Transient": "yes",
        "FragmentPath": "/run/systemd/transient/" + unit, "DropInPaths": "",
        "KillMode": "control-group", "Delegate": "no", "ControlGroup": path,
        "MainPID": str(os.getpid()), "ProtectControlGroups": "yes", "PrivateMounts": "yes"
    }, "UnexpectedUnitProperties")
    require(os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt"),
            "PrivateMountNamespaceRequired")
    _verify_membership(path)
    require(_one_cgroup_path() == (path, unit), "CgroupScopeChanged")
    # systemctl show renders a 60-second time_usec as 1min. Any other output
    # (including absent/ambiguous properties) fails closed; actual host proof
    # remains mandatory.
    require(timeout == "1min", "UnexpectedUnitTimeout")
