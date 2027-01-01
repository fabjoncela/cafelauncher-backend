import hashlib
import base64
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import sys
import subprocess
import time
from pathlib import Path
import os
import socket
import threading
from contextlib import closing
import backend_health_alerts as health
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from backend_health_alerts import (
    HealthMonitor, PENDING_TTL, backup_status, collect, mirror_status, read_projection,
    validate_projection, write_projection, _load_notification_store,
)

class MirrorRuntimeDeployScopeTests(unittest.TestCase):
    def test_backend_health_runtime_change_is_not_deploy_excluded(self):
        workflow = (Path(__file__).parent / ".github/workflows/backend-ci-deploy.yml").read_text(encoding="utf-8")
        segment = workflow.split('git diff --no-renames --name-only -z "$BEFORE" "$AFTER" -- .', 1)[1].split('> "$changed"', 1)[0]
        paths = [line.strip().split("'")[1] for line in segment.splitlines()
                 if line.strip().startswith("':(exclude)")]
        self.assertEqual(set(paths), {":(exclude)home-remote/**",
                         ":(exclude)test_backend_health_alerts.py",
                         ":(exclude)test_mirror_checker_concurrent_review.py",
                         ":(exclude)context.md", ":(exclude)README.md",
                         ":(exclude).github/workflows/backend-ci-deploy.yml"})
        with tempfile.TemporaryDirectory(prefix="cafe-deploy-scope-") as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.run(["git", "-c", "user.name=Cafe fixture",
                                       "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                                       *args], cwd=root, capture_output=True, check=True, timeout=10).stdout
            def commit(label):
                git("add", ".")
                git("commit", "-qm", label)
                return git("rev-parse", "HEAD").decode().strip()
            git("init", "-q")
            files = ["backend_health_alerts.py", "server.py", "home-remote/notification_delivery.py",
                     "test_backend_health_alerts.py", "test_mirror_checker_concurrent_review.py",
                     "context.md", "README.md", ".github/workflows/backend-ci-deploy.yml"]
            for name in files:
                f = root / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("fixture before")
            before = commit("before")
            for name in files[2:]:
                (root / name).write_text("fixture excluded change")
            standalone = commit("standalone")
            self.assertEqual(git("diff", "--no-renames", "--name-only", "-z",
                                 before, standalone, "--", ".", *paths), b"")
            (root / files[0]).write_text("fixture runtime dependency change")
            runtime = commit("runtime")
            self.assertEqual(git("diff", "--no-renames", "--name-only", "-z",
                                 standalone, runtime, "--", ".", *paths), b"backend_health_alerts.py" + bytes(1))
            (root / files[1]).write_text("fixture ordinary API change")
            core = commit("core")
            self.assertEqual(git("diff", "--no-renames", "--name-only", "-z",
                                 runtime, core, "--", ".", *paths), b"server.py" + bytes(1))


@unittest.skipUnless(hasattr(socket, "SO_PEERCRED") and hasattr(os, "geteuid")
                     and getattr(os, "geteuid", lambda: 0)() > 0,
                     "nonroot Linux same-UID socket fixture required")
class MirrorLocalRpcTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cafe-mhrpc-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "s"
        self.db = self.root / "live.sqlite3"
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE github_mirror_state(singleton INT PRIMARY KEY,generation INT,mirrored_generation INT,last_success_utc TEXT)")
            c.execute("INSERT INTO github_mirror_state VALUES(1,10,10,'2026-12-30T00:00:00Z')")
            c.execute("CREATE TABLE unrelated_profile(profile_json TEXT,cfg TEXT)")
            c.execute("INSERT INTO unrelated_profile VALUES('fixture','cfg')")
        self.assertFalse(Path(str(self.db) + "-wal").exists())
        self.assertFalse(Path(str(self.db) + "-shm").exists())

    def start(self):
        server = health.MirrorHealthSocket(self.path, self.db)
        thread = threading.Thread(target=server.serve, daemon=True)
        thread.start()
        def stop():
            server.close()
            thread.join(4)
            self.assertFalse(thread.is_alive())
        self.addCleanup(stop)
        return server, stop

    def test_real_wal_idle_rpc_fresh_generation_and_no_content_changes(self):
        server, stop = self.start()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        before = self.db.read_bytes()
        self.assertEqual(health.local_mirror_status(self.path), "current")
        self.assertEqual(self.db.read_bytes(), before)
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE github_mirror_state SET generation=11")
            c.execute("UPDATE unrelated_profile SET cfg='new cfg'")
        self.assertEqual(health.local_mirror_status(self.path), "lag")
        with closing(sqlite3.connect(self.db)) as c, c:
            c.execute("UPDATE github_mirror_state SET mirrored_generation=11")
        self.assertEqual(health.local_mirror_status(self.path), "current")
        with closing(sqlite3.connect(self.db)) as c:
            self.assertEqual(c.execute("SELECT * FROM unrelated_profile").fetchall(), [("fixture", "new cfg")])
        stop()
        self.assertFalse(self.path.exists())
        self.assertEqual(health.local_mirror_status(self.path), "unknown")
        missing = self.root / "missing.sqlite3"
        self.assertEqual(health._backend_mirror_status(missing), "unknown")
        self.assertFalse(missing.exists())

    def test_exact_query_only_and_fixed_request(self):
        statements = []
        original = sqlite3.connect
        def traced(*args, **kwargs):
            c = original(*args, **kwargs)
            c.set_trace_callback(statements.append)
            return c
        self.start()
        with patch.object(health.sqlite3, "connect", side_effect=traced):
            self.assertEqual(health.local_mirror_status(self.path), "current")
            self.assertEqual(statements, [
                "PRAGMA query_only=ON",
                "SELECT generation, mirrored_generation, last_success_utc FROM github_mirror_state WHERE singleton=1"])
            statements.clear()
            for payload in (b"wrong", health._RPC_REQUEST + b"extra",
                            health._RPC_REQUEST[:-1], b"SELECT * FROM unrelated_profile"):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    client.connect(str(self.path))
                    client.sendall(payload)
                    client.shutdown(socket.SHUT_WR)
                    try:
                        self.assertEqual(client.recv(256), b"")
                    except ConnectionResetError:
                        pass
            self.assertEqual(statements, [])

    def test_socket_permissions_wrong_peer_and_existing_node(self):
        self.path.write_text("do not touch")
        with self.assertRaises(OSError):
            health.MirrorHealthSocket(self.path, self.db)
        self.assertEqual(self.path.read_text(), "do not touch")
        self.path.unlink()
        self.start()
        self.root.chmod(0o750)
        try:
            self.assertEqual(health.local_mirror_status(self.path), "unknown")
        finally:
            self.root.chmod(0o700)
        self.path.chmod(0o660)
        try:
            self.assertEqual(health.local_mirror_status(self.path), "unknown")
        finally:
            self.path.chmod(0o600)
        a, b = socket.socketpair()
        with a, b:
            health._rpc_peer(a)  # actual SO_PEERCRED
            with patch.object(health, "_rpc_uid", return_value=os.geteuid()+1):
                with self.assertRaises(OSError):
                    health._rpc_peer(a)

    def test_backend_entrypoint_default_off_invalid_and_enabled_isolated(self):
        root = Path(__file__).resolve().parent
        for enabled in (None, "invalid", "1"):
            with self.subTest(enabled=enabled):
                socket_path = self.root / "backend.sock"
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserve:
                    reserve.bind(("127.0.0.1", 0))
                    port = reserve.getsockname()[1]
                env = {k:v for k,v in os.environ.items() if not k.startswith("CAFELAUNCHER_")}
                env.update(CAFELAUNCHER_DATA_DIR=str(self.root/"backend"),
                           CAFELAUNCHER_BIND="127.0.0.1", CAFELAUNCHER_PORT=str(port),
                           CAFELAUNCHER_SYNC_TOKEN="s"*32, CAFELAUNCHER_PUBLISH_TOKEN="p"*32)
                if enabled == "invalid":
                    env["CAFELAUNCHER_MIRROR_HEALTH_RPC_ENABLED"] = "1"
                    socket_path.write_text("preserve")
                elif enabled is not None:
                    env["CAFELAUNCHER_MIRROR_HEALTH_RPC_ENABLED"] = enabled
                code = ("import sys; from pathlib import Path; import backend_health_alerts as h; "
                        "h.MIRROR_RPC_PATH=Path(sys.argv[1]); import server; server.main()")
                process = subprocess.Popen([sys.executable, "-B", "-c", code, str(socket_path)],
                                           cwd=root, env=env, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL)
                try:
                    deadline = time.monotonic()+5
                    while True:
                        try:
                            with urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=0.5) as reply:
                                self.assertEqual(reply.status, 200)
                            break
                        except URLError:
                            self.assertIsNone(process.poll(), "ordinary backend stopped")
                            self.assertLess(time.monotonic(), deadline)
                            time.sleep(0.05)
                    with self.assertRaises(HTTPError) as refused:
                        urlopen(f"http://127.0.0.1:{port}/v1/mirror-health", timeout=1)
                    self.assertEqual(refused.exception.code, 404)
                    refused.exception.close()
                    if enabled == "1":
                        self.assertTrue(socket_path.exists())
                        # Fresh ledger starts with a recorded generation gap; preserve the existing classifier.
                        self.assertEqual(health.local_mirror_status(socket_path), "lag")
                        with closing(sqlite3.connect(self.root/"backend"/"cafelauncher.sqlite3")) as c, c:
                            c.execute("UPDATE github_mirror_state SET generation=2,mirrored_generation=2,last_success_utc='2026-12-30T00:00:00Z'")
                        self.assertEqual(health.local_mirror_status(socket_path), "current")
                    elif enabled == "invalid":
                        self.assertEqual(socket_path.read_text(), "preserve")
                    else:
                        self.assertFalse(socket_path.exists())
                finally:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)
                if enabled == "invalid":
                    self.assertEqual(socket_path.read_text(), "preserve")
                    socket_path.unlink()
                else:
                    self.assertFalse(socket_path.exists())


    def test_stale_malformed_timeout_and_unknown_projection(self):
        # Untrusted responses, even from an allowed-UID fixture, cannot make a
        # healthy state from arbitrary bytes or a substituted socket inode.
        for data, replace, pause in ((b"current", False, 0),
                                     (b"x"*1024, False, 0),
                                     (b"CAFE-MIRROR/1 current\n", True, 0),
                                     (b"CAFE-MIRROR/1 current\n", False, 0.3)):
            with self.subTest(data=data[:20], replace=replace, pause=pause):
                listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                listener.bind(str(self.path))
                self.path.chmod(0o600)
                listener.listen(1)
                listener.settimeout(1)
                def serve():
                    try:
                        with listener:
                            c, _ = listener.accept()
                            with c:
                                c.recv(256)
                                if replace:
                                    self.path.unlink()
                                    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as substitute:
                                        substitute.bind(str(self.path))
                                        self.path.chmod(0o600)
                                        c.sendall(data)
                                else:
                                    time.sleep(pause)
                                    c.sendall(data)
                    except OSError:
                        pass
                t = threading.Thread(target=serve, daemon=True)
                t.start()
                try:
                    with patch.object(health, "_RPC_TIMEOUT", 0.1 if pause else 2):
                        self.assertEqual(health.local_mirror_status(self.path), "unknown")
                finally:
                    t.join(2)
                    self.assertFalse(t.is_alive())
                    self.path.unlink(missing_ok=True)
        projection = self.root / "projection.json"
        # The production CLI uses exactly the fixed path; this fixture knows
        # its test socket is absent and proves no DB path/backup is consulted.
        actual = health.local_mirror_status
        with (patch.object(health, "local_mirror_status", side_effect=lambda: actual(self.path)),
              patch.object(health, "_db", side_effect=AssertionError("collector DB access"))):
            self.assertEqual(health.main(["project", "--mirror-local-rpc", "--projection", str(projection)]), 0)
        p = health.read_projection(projection, os.geteuid(), int(time.time()))
        self.assertEqual((p["mirror"], p["backup"]), ("unknown", "unknown"))
        # An unsafe/unselected backup path must not suppress fresh mirror evidence.
        with (patch.object(health, "local_mirror_status", return_value="current"),
              patch.object(health, "_db", side_effect=AssertionError("collector live DB access"))):
            self.assertEqual(health.main(["project", "--mirror-local-rpc", "--backup-dir",
                                          str(self.root), "--projection", str(projection)]), 0)
        p = health.read_projection(projection, os.geteuid(), int(time.time()))
        self.assertEqual((p["mirror"], p["backup"]), ("current", "unknown"))




@unittest.skipUnless(hasattr(socket, "SO_PEERCRED") and hasattr(os, "geteuid")
                     and getattr(os, "geteuid", lambda: 0)() > 0,
                     "nonroot Linux completed-snapshot fixture required")
class CompletedBackupRpcTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="cafe-completed-backup-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.archive = self.root / "archive"
        self.snapshot = self.archive / "completed"
        self.snapshot.mkdir(parents=True)
        self.db = self.snapshot / "cafelauncher.sqlite3"
        self.live = self.root / "live.sqlite3"
        asset = b"disposable backup bytes"
        sha = hashlib.sha256(asset).hexdigest()
        with closing(sqlite3.connect(self.live)) as c, c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("CREATE TABLE releases(version TEXT, launcher_size INT, launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)")
            c.execute("CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)")
            c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",("1.2",len(asset),sha,len(asset),sha))
            c.execute("INSERT INTO tool_assets VALUES(?,?,?,?)",("tool","1.2",len(asset),sha))
        with closing(sqlite3.connect(self.live)) as source, closing(sqlite3.connect(self.db)) as target:
            source.backup(target)
        for rel in ("releases/1.2/launcher.bin", "releases/1.2/graphics-module.ps1",
                    "tools/tool/1.2/asset.bin"):
            path = self.snapshot / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(asset)
        self.asset = self.snapshot / "tools/tool/1.2/asset.bin"
        for path in [self.archive, *self.archive.rglob("*")]:
            path.chmod(0o750 if path.is_dir() else 0o640)
        # Only disposable fixtures substitute their own owner for production root.
        root_patch = patch.object(health, "COMPLETED_BACKUP_ROOT", self.archive)
        root_patch.start()
        self.addCleanup(root_patch.stop)
        owner_patch = patch.object(health, "_COMPLETED_BACKUP_OWNER", os.geteuid())
        owner_patch.start()
        self.addCleanup(owner_patch.stop)

    def test_known_completed_snapshot_and_no_live_db_access(self):
        before = {str(p): p.read_bytes() for p in self.archive.rglob("*") if p.is_file()}
        live_before = self.live.read_bytes()
        connect = sqlite3.connect
        def exact(uri_text, *args, **kwargs):
            self.assertEqual(uri_text, self.db.as_uri() + "?mode=ro&immutable=1")
            self.assertTrue(kwargs["uri"])
            return connect(uri_text, *args, **kwargs)
        with (patch.object(health, "_db", side_effect=AssertionError("collector live DB access")),
              patch.object(health.sqlite3, "connect", side_effect=exact),
              patch.object(health, "local_mirror_status", return_value="current")):
            self.assertEqual(health.collect_local_mirror(5, self.snapshot),
                             {"version": 1, "observed_at": 5, "mirror": "current", "backup": "verified"})
            self.assertEqual(health.collect_local_mirror(6)["backup"], "unknown")
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.archive.rglob("*") if p.is_file()})
        self.assertEqual(self.live.read_bytes(), live_before)

    def test_closed_failures_and_recovery_preserve_mirror(self):
        original = self.asset.read_bytes()
        with patch.object(health, "local_mirror_status", return_value="lag"):
            self.asset.write_bytes(b"x" * len(original))
            self.assertEqual(health.collect_local_mirror(5, self.snapshot)["backup"], "failed")
            self.asset.write_bytes(original)
            self.assertEqual(health.collect_local_mirror(6, self.snapshot),
                             {"version": 1, "observed_at": 6, "mirror": "lag", "backup": "verified"})
            self.asset.unlink()
            self.assertEqual(health.collect_local_mirror(7, self.snapshot)["backup"], "failed")
            self.db.unlink()
            self.assertEqual(health.collect_local_mirror(8, self.snapshot)["backup"], "failed")

    def test_unsafe_paths_owner_mode_sidecars_and_budget_unknown(self):
        with patch.object(health.sqlite3, "connect", side_effect=AssertionError("unsafe DB opened")):
            self.assertEqual(health.completed_backup_status(self.root), "unknown")
            self.assertEqual(health.completed_backup_status(self.archive / "missing"), "unknown")
            self.assertEqual(health.completed_backup_status(Path("completed")), "unknown")
            with patch.object(health, "_COMPLETED_BACKUP_OWNER", 0):
                self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
            self.db.chmod(0o660)
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
            self.db.chmod(0o640)
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = self.db.with_name(self.db.name + suffix)
                sidecar.touch()
                self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
                sidecar.unlink()
            helper = self.snapshot / "hardlink"
            os.link(self.db, helper)
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
            helper.unlink()
            self.db.rename(helper)
            self.db.symlink_to(self.live)
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
            self.db.unlink()
            helper.rename(self.db)
        with patch.object(health, "_BACKUP_BUDGET_SECONDS", 0):
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")

    def test_unsafe_asset_or_replaced_evidence_unknown(self):
        link = self.snapshot / "asset-hardlink"
        os.link(self.asset, link)
        self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
        link.unlink()
        self.asset.rename(link)
        self.asset.symlink_to(link)
        self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
        self.asset.unlink()
        link.rename(self.asset)
        original = health._verify_backup
        def changing(*args):
            result = original(*args)
            self.db.touch()
            return result
        with patch.object(health, "_verify_backup", side_effect=changing):
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")

    def test_earlier_nested_asset_changes_during_later_scan_are_unknown(self):
        first = self.snapshot / "releases/1.2/launcher.bin"
        original_bytes = first.read_bytes()
        original = health._asset_matches
        def changing(root, components, *args):
            result = original(root, components, *args)
            if components[-1] == "asset.bin":
                first.write_bytes(b"x" * len(original_bytes))
            return result
        with patch.object(health, "_asset_matches", side_effect=changing):
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
        first.write_bytes(original_bytes)
        self.assertEqual(health.completed_backup_status(self.snapshot), "verified")

    def test_missing_observed_asset_returning_during_scan_is_unknown(self):
        data = self.asset.read_bytes()
        self.asset.unlink()
        original = health._asset_matches
        def changing(root, components, *args):
            result = original(root, components, *args)
            if components[-1] == "asset.bin":
                self.asset.write_bytes(data)
                self.asset.chmod(0o640)
            return result
        with patch.object(health, "_asset_matches", side_effect=changing):
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")
        self.assertEqual(health.completed_backup_status(self.snapshot), "verified")

    def test_completed_witness_bound_is_unknown(self):
        with patch.object(health, "_MAX_COMPLETED_WITNESSES", 1):
            self.assertEqual(health.completed_backup_status(self.snapshot), "unknown")

    def selected_receipt(self, completed=1767225600):
        name = "auto-20260101T000000Z-" + "a" * 32
        # Rename the disposable snapshot only; its stable inode is retained.
        target = self.archive / name
        if self.snapshot != target:
            self.snapshot.rename(target)
            self.snapshot = target
            self.db = target / "cafelauncher.sqlite3"
            self.asset = target / "tools/tool/1.2/asset.bin"
        ds, bs = target.stat(), self.db.stat()
        data = {"version": 1, "snapshot": name, "completed_at": completed,
                "snapshot_dev": ds.st_dev, "snapshot_inode": ds.st_ino,
                "db_dev": bs.st_dev, "db_inode": bs.st_ino}
        import json
        raw = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
        for path in (self.archive / "selected.json", target / "completion.json"):
            path.write_bytes(raw)
            path.chmod(0o640)
        return data

    def test_selected_receipt_age_boundary_and_integrity_are_independent(self):
        data = self.selected_receipt()
        stamp = data["completed_at"]
        self.assertEqual(health.selected_backup_status(stamp + 86400), ("verified", "current"))
        self.assertEqual(health.selected_backup_status(stamp + 86401), ("verified", "stale"))
        original = self.asset.read_bytes()
        self.asset.write_bytes(b"x" * len(original))
        self.assertEqual(health.selected_backup_status(stamp + 1), ("failed", "current"))
        self.asset.write_bytes(original)
        self.assertEqual(health.selected_backup_status(stamp + 1), ("verified", "current"))

    def test_selection_refuses_future_mismatch_symlink_or_replacement(self):
        data = self.selected_receipt()
        stamp = data["completed_at"]
        self.assertEqual(health.selected_backup_status(stamp - 1), ("unknown", "unknown"))
        selected = self.archive / "selected.json"
        initial = selected.read_bytes()
        selected.write_bytes(initial + b" ")
        self.assertEqual(health.selected_backup_status(stamp), ("unknown", "unknown"))
        selected.write_bytes(initial)
        other = self.archive / "other.json"
        selected.rename(other)
        selected.symlink_to(other)
        self.assertEqual(health.selected_backup_status(stamp), ("unknown", "unknown"))
        selected.unlink()
        other.rename(selected)
        original = health.completed_backup_status
        def replaced(path):
            result = original(path)
            # A same-byte pointer replacement is an uncertain multi-step observation.
            other.write_bytes(initial)
            other.chmod(0o640)
            os.replace(other, selected)
            return result
        with patch.object(health, "completed_backup_status", side_effect=replaced):
            self.assertEqual(health.selected_backup_status(stamp), ("unknown", "unknown"))

    def test_selected_cli_v2_only_and_reader_accepts_v1(self):
        data = self.selected_receipt()
        stamp = data["completed_at"]
        projection = self.root / "projection.json"
        with (patch.object(health, "local_mirror_status", return_value="current"),
              patch.object(health.time, "time", return_value=stamp + 1)):
            self.assertEqual(health.main(["project", "--mirror-local-rpc", "--backup-selection",
                                          "--projection", str(projection)]), 0)
        p = health.read_projection(projection, os.geteuid(), stamp + 1)
        self.assertEqual(p, {"version": 2, "observed_at": stamp + 1, "mirror": "current",
                             "backup": "verified", "backup_age": "current"})
        v1 = {"version": 1, "observed_at": stamp, "mirror": "current", "backup": "unknown"}
        self.assertEqual(health.validate_projection(v1, stamp), v1)
        with self.assertRaises(ValueError):
            health.validate_projection({**v1, "backup_age": "current"}, stamp)
        with self.assertRaises(ValueError):
            health.validate_projection({**v1, "version": 2}, stamp)

    def test_cli_combined_projection_uses_only_existing_static_copy(self):
        projection = self.root / "projection.json"
        with (patch.object(health, "local_mirror_status", return_value="lag"),
              patch.object(health, "_db", side_effect=AssertionError("collector live DB access"))):
            self.assertEqual(health.main(["project", "--mirror-local-rpc", "--backup-dir",
                                         str(self.snapshot), "--projection", str(projection)]), 0)
        result = health.read_projection(projection, os.geteuid(), int(time.time()))
        self.assertEqual((result["mirror"], result["backup"]), ("lag", "verified"))


class HealthAlertTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / "live.sqlite3"
        with sqlite3.connect(self.db) as c:
            c.execute("CREATE TABLE github_mirror_state(singleton INTEGER,generation INTEGER,mirrored_generation INTEGER,last_success_utc TEXT)")
            c.execute("INSERT INTO github_mirror_state VALUES(1,10,10,'2026-12-30T00:00:00Z')")
        self.backup = self.root / "backup"
        self.backup.mkdir()
        self.backup_db = self.backup / "cafelauncher.sqlite3"
        asset = b"not a real release"
        sha = hashlib.sha256(asset).hexdigest()
        with sqlite3.connect(self.backup_db) as c:
            c.execute("CREATE TABLE releases(version TEXT, launcher_size INT, launcher_sha256 TEXT,module_size INT,module_sha256 TEXT)")
            c.execute("CREATE TABLE tool_assets(tool_name TEXT,version TEXT,size INT,sha256 TEXT)")
            c.execute("INSERT INTO releases VALUES(?,?,?,?,?)",("1.2",len(asset),sha,len(asset),sha))
            c.execute("INSERT INTO tool_assets VALUES(?,?,?,?)",("tool","1.2",len(asset),sha))
        for rel in ("releases/1.2/launcher.bin","releases/1.2/graphics-module.ps1","tools/tool/1.2/asset.bin"):
            path = self.backup / rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(asset)
        self.state = self.root / "state.sqlite"
        self.monitor = HealthMonitor(self.state, lag_seconds=100,max_gap=60)
        self.events = []

    def enqueue(self, key, **kw):
        self.events.append((key,kw))

    def observe(self, t, mirror="current", backup="verified"):
        return self.monitor.observe({"version":1,"observed_at":t,"mirror":mirror,"backup":backup},t,self.enqueue)

    def test_collect_current_lag_unknown(self):
        self.assertEqual(collect(self.db,self.backup,1),{"version":1,"observed_at":1,"mirror":"current","backup":"verified"})
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET last_success_utc=NULL")
        self.assertEqual(mirror_status(self.db),"unknown")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET generation=11")
        self.assertEqual(mirror_status(self.db),"lag")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE github_mirror_state SET generation=9")
        self.assertEqual(mirror_status(self.db),"unknown")
        missing = self.root/"missing"
        self.assertEqual(mirror_status(missing),"unknown")
        self.assertFalse(missing.exists())

    def test_backup_actual_hash_and_integrity(self):
        self.assertEqual(backup_status(self.backup),"verified")
        asset=self.backup/"tools/tool/1.2/asset.bin"
        original=asset.read_bytes()
        asset.write_bytes(b"X"*len(original))
        self.assertEqual(backup_status(self.backup),"failed")
        asset.write_bytes(original)
        self.assertEqual(backup_status(self.backup),"verified")
        asset.unlink()
        self.assertEqual(backup_status(self.backup),"failed")
        self.assertEqual(backup_status(None),"unknown")
        self.assertEqual(backup_status(self.root/"missing"),"unknown")

    def test_persistent_lag_and_recovery_without_duplicates(self):
        for t in (0,50):
            self.assertEqual(self.observe(t,"lag"),0)
        self.assertEqual(self.observe(100,"lag"),1)
        self.monitor = HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.observe(150,"lag"),0)
        self.assertEqual(self.observe(175,"unknown"),0)
        self.assertEqual(self.observe(200,"current"),1)
        self.assertEqual(self.observe(200,"current"),0)
        self.assertEqual([e[1]["title"] for e in self.events],
                         ["GitHub fallback behind","GitHub fallback caught up"])
        self.assertTrue(all(e[1]["url"]=="/?view=activity" for e in self.events))

    def test_lag_streak_resets_after_unknown_or_gap(self):
        self.observe(0,"lag")
        self.observe(50,"unknown")
        self.observe(100,"lag")
        self.observe(180,"lag")
        self.observe(230,"lag")
        self.assertFalse(self.events)
        self.assertEqual(self.observe(280,"lag"),1)

    def test_backup_failure_unknown_recovery_and_replay(self):
        self.assertEqual(self.observe(0,backup="failed"),1)
        self.assertEqual(self.observe(10,backup="failed"),0)
        self.assertEqual(self.observe(20,backup="unknown"),0)
        self.assertEqual(self.observe(30,backup="verified"),1)
        self.assertEqual(self.observe(25,backup="failed"),0)
        self.assertEqual([e[1]["title"] for e in self.events],
                         ["Backup verification failed","Backup verification recovered"])

    def test_durable_delivery_retry_uses_same_event_key(self):
        p={"version":1,"observed_at":0,"mirror":"current","backup":"failed"}
        def fail(key,**kw):
            self.events.append((key,kw))
            raise RuntimeError("simulated uncertain enqueue")
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p,0,fail)
        self.monitor=HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.monitor.observe(p,0,self.enqueue),1)
        self.assertEqual(self.events[0],self.events[1])
        self.assertEqual(self.monitor.observe(p,0,self.enqueue),0)

    def test_real_collector_entrypoint(self):
        path = self.root / "status.json"
        cmd = [sys.executable, "-B", str(Path(__file__).with_name("backend_health_alerts.py")),
               "project", "--backend-db", str(self.db), "--backup-dir", str(self.backup),
               "--projection", str(path)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode,0)
        self.assertEqual(result.stdout.strip(),"Backend health projection written.")
        self.assertEqual(read_projection(path,os.geteuid(),int(time.time()))["backup"],"verified")
        (self.backup/"tools/tool/1.2/asset.bin").write_bytes(b"corrupt")
        self.assertEqual(subprocess.run(cmd,capture_output=True,timeout=15).returncode,0)
        self.assertEqual(read_projection(path,os.geteuid(),int(time.time()))["backup"],"failed")

    def test_backup_age_baseline_stale_recovery_and_v1_isolation(self):
        def sample(stamp, age=None, integrity="verified"):
            p = {"version": 1 if age is None else 2, "observed_at": stamp,
                 "mirror": "current", "backup": integrity}
            if age is not None:
                p["backup_age"] = age
            return self.monitor.observe(p, stamp, self.enqueue)
        self.assertEqual(sample(0), 0)
        with closing(sqlite3.connect(self.state)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM health_state WHERE name='backup_age'").fetchone(), (0,))
        self.assertEqual(sample(10, "stale"), 0)  # initial old receipt, no historical alert
        self.assertEqual(sample(20, "unknown"), 0)
        self.assertEqual(sample(30, "current"), 0)  # first genuine good baseline
        self.assertEqual(sample(40, "stale"), 1)
        self.monitor = HealthMonitor(self.state, lag_seconds=100, max_gap=60)
        self.assertEqual(sample(50, "stale"), 0)  # persisted dedup
        self.assertEqual(sample(60, None), 0)     # v1 fallback is not age recovery
        self.assertEqual(sample(70, "unknown"), 0)
        self.assertEqual(sample(80, "current", "failed"), 2)  # independent integrity failure
        self.assertEqual(sample(90, "current"), 1)
        self.assertEqual([e[1]["title"] for e in self.events],
                         ["Backup is overdue","Backup verification failed","Backup is current again",
                          "Backup verification recovered"])
        self.assertTrue(self.events[0][0].startswith("health:backup_age:"))
        self.assertTrue(self.events[2][0].startswith("health:backup_age:"))
        self.assertTrue(all(e[1]["kind"]=="health" and e[1]["url"]=="/?view=activity" for e in self.events))

    def test_age_pending_unknown_or_expiry_does_not_replay(self):
        def sample(stamp, age, enqueue):
            return self.monitor.observe({"version":2,"observed_at":stamp,"mirror":"current",
                                         "backup":"verified","backup_age":age},stamp,enqueue)
        def fail(*_args, **_kwargs):
            raise RuntimeError("fixture uncertain")
        self.assertEqual(sample(0,"current",self.enqueue),0)
        with self.assertRaises(RuntimeError):sample(10,"stale",fail)
        self.assertEqual(sample(20,"unknown",self.enqueue),0)
        self.assertEqual(sample(30,"stale",self.enqueue),0)
        self.assertEqual(sample(40,"current",self.enqueue),1)
        with self.assertRaises(RuntimeError):sample(50,"stale",fail)
        self.assertEqual(sample(50+PENDING_TTL,"stale",self.enqueue),0)
        self.assertEqual([e[1]["title"] for e in self.events],["Backup is current again"])

    def test_v1_rollback_does_not_drain_new_age_pending(self):
        def fail(*_args, **_kwargs):
            raise RuntimeError("fixture uncertain")
        def v2(stamp, age):
            return {"version":2,"observed_at":stamp,"mirror":"current",
                    "backup":"verified","backup_age":age}
        self.assertEqual(self.monitor.observe(v2(0,"current"),0,self.enqueue),0)
        with self.assertRaises(RuntimeError):
            self.monitor.observe(v2(10,"stale"),10,fail)
        # Same-timestamp V1 cannot drain the retained age event; a newer V1
        # observation clears it. Existing consumer implementation is retained.
        v1={"version":1,"observed_at":10,"mirror":"current","backup":"verified"}
        self.assertEqual(self.monitor.observe(v1,10,self.enqueue),0)
        self.assertEqual(self.monitor.observe({**v1,"observed_at":20},20,self.enqueue),0)
        self.assertEqual(self.monitor.observe(v2(30,"stale"),30,self.enqueue),0)
        self.assertEqual(self.events,[])

    def test_real_age_consumer_respects_health_subscription_and_dedup(self):
        path = self.root / "age-projection.json"
        state = self.root / "age-state.sqlite"
        notifications = self.root / "age-outbox.sqlite"
        core = _load_notification_store()(notifications)
        key = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
        auth = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
        core.subscribe("https://fcm.googleapis.com/fcm/send/age-fixture",key,auth,health=True)
        core.subscribe("https://fcm.googleapis.com/fcm/send/age-other",key,auth,health=False)
        cmd = [sys.executable,"-I","-B",str(Path(__file__).with_name("backend_health_alerts.py")),
               "consume","--projection",str(path),"--publisher-uid",str(os.geteuid()),
               "--state-db",str(state),"--notification-db",str(notifications)]
        now = int(time.time())
        for stamp, age in ((now-1,"current"),(now,"stale"),(now,"stale")):
            write_projection(path,{"version":2,"observed_at":stamp,"mirror":"current",
                                   "backup":"verified","backup_age":age},now)
            result=subprocess.run(cmd,capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stdout)
        with closing(sqlite3.connect(notifications)) as c:
            rows=c.execute("SELECT event_key,kind FROM events").fetchall()
            self.assertEqual(len(rows),1)
            self.assertTrue(rows[0][0].startswith("health:backup_age:"))
            self.assertEqual(rows[0][1],"health")
            self.assertEqual(c.execute("SELECT state FROM deliveries").fetchall(),[("pending",)])

    def test_real_consumer_entrypoint_enqueues_health_only(self):
        path = self.root / "status.json"
        state = self.root / "consumer-state.sqlite"
        notifications = self.root / "notifications.sqlite"
        now = int(time.time())
        write_projection(path, {"version":1,"observed_at":now,"mirror":"current",
                                "backup":"failed"}, now)
        core = _load_notification_store()(notifications)
        key = base64.urlsafe_b64encode(b"\x04" + bytes(64)).decode().rstrip("=")
        auth = base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")
        core.subscribe("https://fcm.googleapis.com/fcm/send/fixture",key,auth,health=True)
        core.subscribe("https://fcm.googleapis.com/fcm/send/other",key,auth,health=False)
        cmd = [sys.executable, "-I", "-B", str(Path(__file__).with_name("backend_health_alerts.py")),
               "consume", "--projection", str(path), "--publisher-uid", str(os.geteuid()),
               "--state-db", str(state), "--notification-db", str(notifications)]
        for _ in range(2):
            result = subprocess.run(cmd,capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stdout)
        self.assertEqual(state.stat().st_mode & 0o777,0o600)
        with sqlite3.connect(notifications) as c:
            self.assertEqual(c.execute("SELECT kind FROM events").fetchall(),[("health",)])
            self.assertEqual(c.execute("SELECT state FROM deliveries").fetchall(),[("pending",)])
        # Stale/untrusted projections cannot create a health state or trigger delivery.
        bad = cmd.copy()
        bad[bad.index("--publisher-uid")+1] = str(os.geteuid()+1)
        self.assertNotEqual(subprocess.run(bad,capture_output=True,timeout=15).returncode,0)
        with sqlite3.connect(notifications) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0],1)

    def test_health_state_requires_private_file(self):
        path=self.root/"exposed-state"
        path.touch(mode=0o644)
        with self.assertRaises(PermissionError):
            HealthMonitor(path)
        self.assertEqual(path.stat().st_size,0)

    def test_pending_expiry_and_coalescing(self):
        def outage(*args, **kw):
            raise RuntimeError("transport unavailable")
        def p(t, state):
            return {"version":1,"observed_at":t,"mirror":"current","backup":state}
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p(0,"failed"),0,outage)
        # Long outage beyond producer TTL cannot enqueue an old incident.
        self.monitor=HealthMonitor(self.state,lag_seconds=100,max_gap=60)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+1,"failed"),PENDING_TTL+1,self.enqueue),0)
        self.assertFalse(self.events)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+2,"verified"),PENDING_TTL+2,self.enqueue),1)
        # Recent opposite transition supersedes pending previous failure.
        with self.assertRaises(RuntimeError):
            self.monitor.observe(p(PENDING_TTL+3,"failed"),PENDING_TTL+3,outage)
        self.assertEqual(self.monitor.observe(p(PENDING_TTL+4,"verified"),PENDING_TTL+4,self.enqueue),1)
        self.assertTrue(all(event["title"] == "Backup verification recovered" for _,event in self.events))
        self.assertTrue(all(event["body"].startswith("At last check,") for _,event in self.events))
        with sqlite3.connect(self.state) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM health_pending").fetchone()[0],0)

    def test_backup_unavailable_is_not_missing(self):
        asset=self.backup/"tools/tool/1.2/asset.bin"
        lstat=Path.lstat
        def denied(path, *args, **kwargs):
            if path == asset:
                raise PermissionError("denied")
            return lstat(path,*args,**kwargs)
        with patch.object(Path,"lstat",denied):
            self.assertEqual(backup_status(self.backup),"unknown")
        real_open=os.open
        def denied_open(path,*args,**kwargs):
            if path == asset:
                raise PermissionError("denied")
            return real_open(path,*args,**kwargs)
        with patch("backend_health_alerts.os.open",denied_open):
            self.assertEqual(backup_status(self.backup),"unknown")
        def denied_db(path,*args,**kwargs):
            if path == self.backup_db:
                raise PermissionError("denied")
            return lstat(path,*args,**kwargs)
        with patch.object(Path,"lstat",denied_db):
            self.assertEqual(backup_status(self.backup),"unknown")
        asset.unlink()
        self.assertEqual(backup_status(self.backup),"failed")
        self.backup_db.unlink()
        self.assertEqual(backup_status(self.backup),"failed")

    def test_projection_scope_freshness_and_closed_schema(self):
        path = self.root / "projection"
        p=collect(self.db,self.backup,100)
        write_projection(path,p,100)
        self.assertEqual(read_projection(path,os.geteuid(),110),p)
        with self.assertRaises(ValueError): read_projection(path,os.geteuid()+1,110)
        with self.assertRaises(ValueError): read_projection(path,os.geteuid(),221)
        with self.assertRaises(ValueError): validate_projection(dict(p,secret="x"),110)
        path.write_text('{"version":1,"version":1,"observed_at":100,"mirror":"current","backup":"verified"}')
        with self.assertRaises(ValueError): read_projection(path,os.geteuid(),110)
        path.unlink()
        path.symlink_to(self.db)
        with self.assertRaises(OSError): read_projection(path,os.geteuid(),110)

if __name__=="__main__": unittest.main()
