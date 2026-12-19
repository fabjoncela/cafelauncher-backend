#!/usr/bin/env python3
"""Pull main and independently deploy only the private dashboard."""
from contextlib import contextmanager
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import quote

REPOSITORY = "https://github.com/fabjoncela/cafelauncher-backend.git"
REF = "refs/cafe-release/main"
SERVICE = "cafe-home-remote.service"
ASSETS = ("dashboard.py", "test_dashboard.py")
DEPLOY_GATE_VERSION = "1"


class DeployError(RuntimeError):
    pass


def run(args, timeout, *, capture=False, cwd=None, env=None):
    return subprocess.run(
        args, check=True, timeout=timeout, cwd=cwd, env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ).stdout


def git(cache, *args, timeout=30):
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           "GIT_TERMINAL_PROMPT": "0", "GIT_TERMINAL_PROMPT": "0"}
    return run(["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-C", str(cache), *args],
               timeout, capture=True, env=env)


def fetch(cache):
    cache.mkdir(mode=0o700, exist_ok=True)
    if not (cache / "HEAD").is_file():
        git(cache, "init", "--bare")
    git(cache, "fetch", "--quiet", "--no-tags", "--depth=1", REPOSITORY,
        f"+refs/heads/main:{REF}", timeout=45)
    return git(cache, "rev-parse", "--verify", REF).decode("ascii").strip()


def health(port, owner, *, require_gate=False):
    def get(headers):
        con = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        try:
            con.request("GET", "/healthz", headers=headers)
            res = con.getresponse()
            return res.status, res.read(1024), res.getheader("X-Cafe-Deploy-Gate")
        finally:
            con.close()

    try:
        status, body, gate = get({"Tailscale-User-Login": owner})
        return (status == 200 and json.loads(body) == {"status": "ok"}
                and (not require_gate or gate == DEPLOY_GATE_VERSION) and get({})[0] == 403)
    except (OSError, ValueError, http.client.HTTPException):
        return False


def restart_and_check(port, owner):
    run(["/usr/bin/systemctl", "--user", "restart", SERVICE], 12)
    until = time.monotonic() + 10
    while time.monotonic() < until:
        if health(port, owner, require_gate=True):
            return
        time.sleep(0.3)
    raise DeployError("dashboard failed its private health check")


def jobs_active(db):
    uri = f"file:{quote(str(db), safe='/')}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=1) as conn:
        return conn.execute(
            "SELECT EXISTS(SELECT 1 FROM job WHERE state IN ('queued','claimed') AND expires>?) "
            "OR EXISTS(SELECT 1 FROM wake_check WHERE status='checking' AND requested_at>?)",
            (time.time(), time.time() - 120),
        ).fetchone()[0]


@contextmanager
def admission_closed(db):
    """Fail fast during an admission; kernel releases this lock after a crash."""
    db = db.resolve()
    with db.with_name(db.name + ".deploy-gate").open("ab") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def atomic(path, content):
    with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".dashboard-", delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def replace(live, backup, candidate, check):
    atomic(backup, live.read_bytes())
    try:
        atomic(live, candidate)
        check()
    except Exception as deploy_failure:
        try:
            atomic(live, backup.read_bytes())
            check()
        except Exception:
            raise DeployError("update and rollback health checks failed; recovery backup retained") from None
        backup.unlink()
        raise DeployError("update failed; restored and verified the previous dashboard") from deploy_failure
    backup.unlink()


def update(root, state, port, owner, db):
    live = root / "dashboard.py"
    backup = root / ".dashboard-gated-recovery"
    checked = state / "verified-revision"
    failed = state / "failed-revision"
    cache = state / "source.git"

    if (root / ".dashboard-recovery").exists():
        raise DeployError("complete the previous updater's recovery before enabling the gated updater")
    if backup.exists():
        with admission_closed(db) as closed:
            if not closed or jobs_active(db):
                print("Dashboard is handling work; deferring interrupted-update recovery.")
                return
            atomic(live, backup.read_bytes())
            restart_and_check(port, owner)
            backup.unlink()
        print("Recovered the previous dashboard after an interrupted update.")

    revision = fetch(cache)
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise DeployError("invalid source revision")
    candidate = git(cache, "show", f"{revision}:home-remote/dashboard.py")
    if candidate == live.read_bytes():
        return
    if failed.exists() and failed.read_text(encoding="ascii").strip() == revision:
        return
    try:
        with tempfile.TemporaryDirectory(prefix="preflight-", dir=state) as tmp:
            stage = Path(tmp)
            for filename in ASSETS:
                data = candidate if filename == "dashboard.py" else git(cache, "show", f"{revision}:home-remote/{filename}")
                (stage / filename).write_bytes(data)
            compile(candidate, "dashboard.py", "exec")
            test_env = {"HOME": str(stage), "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
            run(["/usr/bin/python3", "-s", "-c",
                 f"import dashboard; assert dashboard.DEPLOY_GATE_VERSION == {DEPLOY_GATE_VERSION!r}"],
                5, cwd=stage, env=test_env)
            run(["/usr/bin/python3", "-s", "-m", "unittest", "-q", "test_dashboard"],
                25, cwd=stage, env=test_env)
    except (OSError, subprocess.SubprocessError, SyntaxError):
        atomic(failed, (revision + "\n").encode("ascii"))
        raise DeployError("candidate preflight failed; live dashboard left unchanged") from None

    if not health(port, owner, require_gate=True):
        raise DeployError("live dashboard must be healthy and support the deploy gate before gated updates")
    with admission_closed(db) as closed:
        # Jobs already queued/claimed can still poll and finish. Defer rather than
        # keeping submissions closed while a long job or wake check drains.
        if not closed or jobs_active(db):
            print("Dashboard is handling work; deferring until the next check.")
            return
        try:
            replace(live, backup, candidate, lambda: restart_and_check(port, owner))
        except DeployError:
            atomic(failed, (revision + "\n").encode("ascii"))
            raise
    atomic(checked, (revision + "\n").encode("ascii"))
    failed.unlink(missing_ok=True)
    print(f"Deployed and verified dashboard from {revision}.")


def main():
    os.umask(0o077)
    def interrupted(*_args):
        raise DeployError("deployment interrupted")
    signal.signal(signal.SIGTERM, interrupted)
    root = Path.home() / ".local/lib/cafe-home-remote"
    state = Path.home() / ".local/state/cafe-home-remote/deploy"
    try:
        state.mkdir(parents=True, exist_ok=True)
        port = int(os.environ.get("CAFE_HOME_PORT", "8765"))
        owner = os.environ["CAFE_HOME_OWNER"].strip()
        db = Path(os.environ["CAFE_HOME_DB"])
        if not owner or not db.is_absolute() or not 1 <= port <= 65535:
            raise DeployError("invalid local dashboard configuration")
        with (state / "deploy.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            update(root, state, port, owner, db)
    except DeployError as exc:
        print(str(exc))
        return 1
    except (OSError, KeyError, ValueError, sqlite3.Error, subprocess.SubprocessError):
        print("Could not inspect source or local dashboard; verify configuration and try again.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
