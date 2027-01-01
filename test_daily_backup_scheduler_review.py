"""Review-only daily unit contract and isolated Linux systemd sandbox probe.

No repository installation or production path is touched. The root-only host
probe uses a random transient fixture service, a closed synthetic /run tree,
and never invokes the actual backup writer or modifies the live backend.
"""
import configparser
import contextlib
import errno
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid

DEPLOY = Path(__file__).resolve().parent / "deploy"
SERVICE = {
    "Type": "oneshot", "User": "root", "Group": "root",
    "WorkingDirectory": "/opt/cafelauncher-backend/current",
    "ExecStart": "/usr/bin/env -i PATH=/usr/bin:/bin LANG=C /usr/bin/python3 -I -B /opt/cafelauncher-backend/current/daily_backup_producer.py --create-one --cleanup-input --retain-seven",
    "TimeoutStartSec": "660s", "TimeoutStopSec": "30s",
    "KillMode": "control-group", "SendSIGKILL": "yes", "Restart": "no",
    "Delegate": "no", "UMask": "0077", "NoNewPrivileges": "yes",
    "PrivateMounts": "yes", "PrivateNetwork": "yes",
    "RestrictAddressFamilies": "AF_UNIX", "PrivateTmp": "yes",
    "PrivateDevices": "yes", "ProtectSystem": "strict", "ProtectHome": "yes",
    "ProtectControlGroups": "yes", "ProtectKernelTunables": "yes",
    "ProtectKernelModules": "yes", "ProtectKernelLogs": "yes",
    "CapabilityBoundingSet": "CAP_CHOWN CAP_DAC_OVERRIDE CAP_FOWNER CAP_SETUID CAP_SETGID CAP_KILL",
    "ReadOnlyPaths": "/opt/cafelauncher-backend /var/lib/cafelauncher-backend",
    "ReadWritePaths": "/var/lib/cafelauncher-backup-snapshots /var/lib/cafelauncher-backup-staging",
    "InaccessiblePaths": "-/etc/cafelauncher-backend.env",
}
TIMER = {"OnCalendar": "*-*-* 03:00:00 Europe/Tirane", "AccuracySec": "1min",
         "Persistent": "true", "Unit": "cafelauncher-daily-backup.service"}


def read_unit(path):
    unit = configparser.ConfigParser(interpolation=None)
    unit.optionxform = str
    unit.read_string(path.read_text(encoding="ascii"))
    return unit


class SchedulerContractTests(unittest.TestCase):
    def test_exact_review_only_units(self):
        service = read_unit(DEPLOY / "cafelauncher-daily-backup.service.review")
        timer = read_unit(DEPLOY / "cafelauncher-daily-backup.timer.review")
        self.assertEqual(service.sections(), ["Unit", "Service"])
        self.assertEqual(timer.sections(), ["Unit", "Timer", "Install"])
        self.assertEqual(dict(service["Unit"]), {"Description": "CafeLauncher verified daily backup (explicit opt-in)"})
        self.assertEqual(dict(timer["Unit"]), {"Description": "CafeLauncher verified daily backup schedule (explicit opt-in)"})
        self.assertEqual(dict(service["Service"]), SERVICE)
        self.assertEqual(dict(timer["Timer"]), TIMER)
        self.assertEqual(dict(timer["Install"]), {"WantedBy": "timers.target"})
        self.assertFalse((DEPLOY / "cafelauncher-daily-backup.service").exists())
        self.assertFalse((DEPLOY / "cafelauncher-daily-backup.timer").exists())


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def synthetic_probe():
    # Called only by the disposable systemd host fixture; not an install hook.
    base = Path(__file__).resolve().parent
    require(bool(re.fullmatch(r"/run/cafe-backup-scheduler-fixture-[0-9a-f]{32}", str(base))),
            "unexpected fixture root")
    require(os.geteuid() == 0 and Path("/proc/1/comm").read_text().strip() == "systemd",
            "true systemd root probe required")
    require(Path("/proc/self/cgroup").read_text().strip() ==
            "0::/system.slice/" + base.name + ".service", "unexpected actual fixture cgroup")
    require(set(os.environ) <= {"PATH", "LANG", "LC_CTYPE"}, "manager environment inherited")
    require(os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt"),
            "private mount namespace missing")
    for name in ("source", "release"):
        require(os.statvfs(base / name).f_flag & os.ST_RDONLY, "source mount not read-only")
        try:
            (base / name / "prohibited-write").write_bytes(b"x")
        except OSError as ex:
            require(ex.errno == errno.EROFS, "source write not denied by read-only mount")
        else:
            raise AssertionError("source write allowed")
    for name in ("snapshots", "staging"):
        require(not os.statvfs(base / name).f_flag & os.ST_RDONLY, "output mount read-only")
    try:
        (base / "secret.env").read_bytes()
    except OSError:
        pass
    else:
        raise AssertionError("secret path readable")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM):
            pass
    except OSError:
        pass
    else:
        raise AssertionError("AF_INET socket allowed")
    require(os.statvfs("/sys/fs/cgroup").f_flag & os.ST_RDONLY, "cgroup view writable")
    status = Path("/proc/self/status").read_text()
    require(bool(re.search(r"^NoNewPrivs:\s+1$", status, re.M)), "new privileges not fenced")
    # Actual separate UID, empty supplementary groups, current live WAL bytes.
    code = """
import contextlib, os, pathlib, sqlite3, sys
base=pathlib.Path(sys.argv[1])
assert os.geteuid() == 65534 and os.getegid() == 65534 and os.getgroups() == []
source=base/'source'/'db.sqlite3'
assert not os.access(source,os.W_OK)
with contextlib.closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True,timeout=2)) as src, contextlib.closing(sqlite3.connect(base/'staging'/'copy.sqlite3')) as dst:
    src.execute('PRAGMA query_only=ON')
    src.backup(dst,pages=128,sleep=.1)
    assert dst.execute('PRAGMA integrity_check').fetchall()==[('ok',)]
    assert dst.execute('SELECT value FROM proof').fetchall()==[(17,)]
"""
    subprocess.run(["/usr/bin/python3", "-I", "-B", "-c", code, str(base)],
                   user=65534, group=65534, extra_groups=[], umask=0o077,
                   env={"PATH": "/usr/bin:/bin", "LANG": "C"}, check=True, timeout=15)
    (base / "snapshots" / "proof").write_text("ok", encoding="ascii")
    print("DisposableDailyBackupSystemdSandboxPassed")


def run_host_fixture():
    require(sys.platform == "linux" and os.geteuid() == 0, "disposable Linux root only")
    require(Path("/proc/1/comm").read_text().strip() == "systemd", "actual systemd required")
    SchedulerContractTests("test_exact_review_only_units").test_exact_review_only_units()
    base = Path("/run") / ("cafe-backup-scheduler-fixture-" + uuid.uuid4().hex)
    base.mkdir(mode=0o755)
    # Only synthetically created fixture files are removable by this test.
    try:
        for name in ("source", "release", "snapshots", "staging"):
            (base / name).mkdir(mode=0o755)
        os.chown(base / "staging", 65534, 65534)
        (base / "staging").chmod(0o700)
        (base / "secret.env").write_bytes(b"synthetic-not-a-secret")
        probe = base / "probe.py"
        probe.write_bytes(Path(__file__).read_bytes())
        probe.chmod(0o644)
        db = base / "source" / "db.sqlite3"
        with contextlib.closing(sqlite3.connect(db)) as writer:
            require(writer.execute("PRAGMA journal_mode=WAL").fetchall() == [("wal",)],
                    "WAL fixture unavailable")
            writer.execute("CREATE TABLE proof(value INTEGER)")
            writer.execute("INSERT INTO proof VALUES(17)")
            writer.commit()
            for leaf in (base / "source").iterdir():
                os.chown(leaf, 65534, 65534)
                leaf.chmod(0o640)
            props = {key: value for key, value in SERVICE.items() if key != "ExecStart"}
            props.update(WorkingDirectory=str(base),
                         ReadOnlyPaths=f"{base}/source {base}/release",
                         ReadWritePaths=f"{base}/snapshots {base}/staging",
                         InaccessiblePaths=f"{base}/secret.env")
            argv = ["/usr/bin/systemd-run", "--system", "--wait", "--pipe", "--collect",
                    "--unit=" + base.name]
            argv.extend("--property=" + key + "=" + value for key, value in props.items())
            argv.extend(["/usr/bin/env", "-i", "PATH=/usr/bin:/bin", "LANG=C",
                         "/usr/bin/python3", "-I", "-B", str(probe), "--synthetic-probe"])
            output = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                    check=True, timeout=90).stdout
            require(b"DisposableDailyBackupSystemdSandboxPassed" in output, "fixture proof absent")
            require((base / "snapshots" / "proof").read_bytes() == b"ok", "output proof absent")
            require(writer.execute("SELECT value FROM proof").fetchall() == [(17,)],
                    "source database changed")
            print("DisposableDailyBackupSystemdSandboxPassed")
    finally:
        # Root-owned random fixture tree, no user paths and no symlinks admitted.
        # Do not recursively delete if unexpected non-fixture inventory exists.
        exact = {"source", "release", "snapshots", "staging", "secret.env", "probe.py"}
        require(set(p.name for p in base.iterdir()) <= exact, "unexpected fixture inventory retained")
        for directory, names in (
            ("source", {"db.sqlite3", "db.sqlite3-wal", "db.sqlite3-shm"}),
            ("release", set()), ("snapshots", {"proof"}), ("staging", {"copy.sqlite3"}),
        ):
            path = base / directory
            if path.exists():
                require(path.is_dir() and not path.is_symlink(), "unexpected fixture directory retained")
                for leaf in path.iterdir():
                    require(leaf.name in names and leaf.is_file() and not leaf.is_symlink(),
                            "unexpected fixture leaf retained")
                    leaf.unlink()
                path.rmdir()
        for name in ("secret.env", "probe.py"):
            path = base / name
            if path.exists():
                require(path.is_file() and not path.is_symlink(), "unexpected fixture leaf retained")
                path.unlink()
        base.rmdir()


if __name__ == "__main__":
    if sys.argv[1:] == ["--host-fixture"]:
        run_host_fixture()
    elif sys.argv[1:] == ["--synthetic-probe"]:
        synthetic_probe()
    else:
        unittest.main()
