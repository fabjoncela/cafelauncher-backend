#!/usr/bin/env python3
"""Stable local runner for the private dashboard's GitHub-managed deploy helper."""
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


REPOSITORY = "https://github.com/fabjoncela/cafelauncher-backend.git"
REF = "refs/heads/main"
CACHE_REF = "refs/cafe-helper/main"
SOURCE = "home-remote/deploy_dashboard.py"
CONTRACT = {
    "REPOSITORY": REPOSITORY,
    "REF": "refs/cafe-release/main",
    "SERVICE": "cafe-home-remote.service",
    "DEPLOY_GATE_VERSION": "1",
}
MAX_BYTES = 128 * 1024


class UpdateError(RuntimeError):
    pass


def checksum(content):
    return hashlib.sha256(content).hexdigest()


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".helper-", delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(content)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)
    sync_dir(path.parent)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate(content):
    if not 0 < len(content) <= MAX_BYTES:
        raise UpdateError("unexpected helper size")
    try:
        script = ast.parse(content, SOURCE)
        compile(script, SOURCE, "exec")
        constants = {key: [] for key in CONTRACT}
        functions = {}
        for node in script.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id in constants:
                        constants[target.id].append(ast.literal_eval(node.value))
            if isinstance(node, ast.FunctionDef):
                functions.setdefault(node.name, []).append(node)
        if constants != {key: [value] for key, value in CONTRACT.items()}:
            raise UpdateError("helper targets or gate version are incompatible")
        for fn, expected in {
            "main": (), "update": ("root", "state", "port", "owner", "db"),
            "restart_and_check": ("port", "owner"), "admission_closed": ("db",),
        }.items():
            defs = functions.get(fn, [])
            if len(defs) != 1:
                raise UpdateError("missing or repeated helper interface")
            args = defs[0].args
            if (tuple(arg.arg for arg in args.args) != expected or args.posonlyargs
                    or args.kwonlyargs or args.vararg or args.kwarg or args.defaults):
                raise UpdateError("changed helper interface")
        guard = ast.parse('if __name__ == "__main__": raise SystemExit(main())').body[0]
        if ast.dump(script.body[-1]) != ast.dump(guard):
            raise UpdateError("changed helper entry point")
    except (SyntaxError, ValueError, TypeError, IndexError) as exc:
        raise UpdateError("helper syntax or static interface check failed") from exc


def git(cache, *args, timeout=35):
    # Do not use user/system Git config, alternate protocols, hooks, or HTTP redirects.
    env = {"PATH": "/usr/bin:/bin", "HOME": str(cache.parent), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
    # Keep standard host proxy/CA settings, without accepting a replacement Git origin.
    for key in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy", "SSL_CERT_FILE", "CURL_CA_BUNDLE"):
        if key in os.environ:
            env[key] = os.environ[key]
    return subprocess.run(
        ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "http.followRedirects=false",
         "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
         "-C", str(cache), *args],
        check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        env=env, timeout=timeout,
    ).stdout


def source_candidate(state):
    cache = state / "helper-source.git"
    cache.mkdir(mode=0o700, exist_ok=True)
    if not (cache / "HEAD").is_file():
        git(cache, "init", "--bare")
    git(cache, "fetch", "--quiet", "--no-tags", "--depth=1", REPOSITORY, f"+{REF}:{CACHE_REF}")
    revision = git(cache, "rev-parse", "--verify", f"{CACHE_REF}^{{commit}}").decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise UpdateError("unrecognized GitHub commit")
    spec = f"{revision}:{SOURCE}"
    obj = git(cache, "rev-parse", "--verify", spec).decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", obj) or git(cache, "cat-file", "-t", obj).strip() != b"blob":
        raise UpdateError("unrecognized GitHub helper object")
    if not 0 < int(git(cache, "cat-file", "-s", obj)) <= MAX_BYTES:
        raise UpdateError("unexpected GitHub helper size")
    content = git(cache, "cat-file", "blob", obj)
    # Verify the actual bytes, not a file from a checkout or a moving ref.
    with tempfile.NamedTemporaryFile(dir=state) as tmp:
        tmp.write(content)
        tmp.flush()
        if git(cache, "hash-object", "--no-filters", tmp.name).decode("ascii").strip() != obj:
            raise UpdateError("GitHub helper bytes did not match the fetched blob")
    return revision, content


def run_helper(live):
    # Retain the service's environment and journal; the original helper owns dashboard gating.
    return subprocess.run(["/usr/bin/python3", "-I", str(live)], check=False, timeout=150).returncode


def read_marker(path):
    data = json.loads(path.read_text(encoding="ascii"))
    if (not isinstance(data, dict) or set(data) != {"revision", "candidate", "previous", "attempted"}
            or type(data["attempted"]) is not bool
            or any(not isinstance(data[key], str) or not re.fullmatch(pattern, data[key])
                   for key, pattern in {"revision": r"[0-9a-f]{40}",
                                        "candidate": r"[0-9a-f]{64}",
                                        "previous": r"[0-9a-f]{64}"}.items())):
        raise UpdateError("invalid helper update marker")
    return data


def cycle(root, state):
    live = root / "deploy_dashboard.py"
    backup = root / ".deploy-helper-previous"
    staged = root / ".deploy-helper-staged"
    marker = root / ".deploy-helper-update.json"
    failed = root / ".deploy-helper-failed"

    def write_marker(meta):
        atomic(marker, json.dumps(meta, sort_keys=True).encode("ascii"))

    def clear_stage():
        marker.unlink(missing_ok=True)
        sync_dir(root)
        staged.unlink(missing_ok=True)

    def rollback(meta):
        old = backup.read_bytes()
        if checksum(old) != meta["previous"]:
            raise UpdateError("helper recovery copy does not match its recorded digest")
        atomic(live, old)
        atomic(failed, (meta["candidate"] + "\n").encode("ascii"))
        clear_stage()
        print(f"Restored previous deploy helper; quarantined {meta['revision']}.", flush=True)

    if marker.exists():
        meta = read_marker(marker)
        if meta["attempted"]:
            rollback(meta)
            return 1  # Never run a second deploy helper in this recovery tick.
        try:
            revision, content = source_candidate(state)
        except (OSError, ValueError, subprocess.SubprocessError, UpdateError):
            print("Could not reconfirm staged helper with GitHub; using existing helper.", flush=True)
            return run_helper(live)
        if (staged.is_file() and checksum(staged.read_bytes()) == meta["candidate"] == checksum(content)
                and checksum(live.read_bytes()) == meta["previous"]):
            try:
                validate(content)
            except UpdateError:
                atomic(failed, (meta["candidate"] + "\n").encode("ascii"))
                clear_stage()
                print("Staged helper failed validation; using existing helper.", flush=True)
                return run_helper(live)
            meta["revision"] = revision  # Main may have advanced without changing the helper bytes.
            atomic(backup, live.read_bytes())
            meta["attempted"] = True
            write_marker(meta)
            try:
                atomic(live, content)
                if run_helper(live) != 0:
                    raise UpdateError("first helper run failed")
            except (OSError, subprocess.SubprocessError, UpdateError):
                rollback(meta)
                return 1
            clear_stage()
            print(f"Accepted deploy helper from {revision}.", flush=True)
            return 0
        clear_stage()
        print("Discarded a stale or changed helper stage.", flush=True)

    if result := run_helper(live):
        return result
    try:
        revision, content = source_candidate(state)
        digest = checksum(content)
        previous = checksum(live.read_bytes())
        if digest == previous or (failed.exists() and failed.read_text(encoding="ascii").strip() == digest):
            return 0
        try:
            validate(content)
        except UpdateError:
            atomic(failed, (digest + "\n").encode("ascii"))
            print(f"Rejected incompatible deploy helper from {revision}; leaving current helper installed.", flush=True)
            return 1
        atomic(staged, content)
        write_marker({"revision": revision, "candidate": digest, "previous": previous, "attempted": False})
        print(f"Staged verified deploy helper from {revision} for the next timer run.", flush=True)
    except (OSError, ValueError, subprocess.SubprocessError, UpdateError):
        print("Could not stage a deploy helper; dashboard and installed helper were left unchanged.", flush=True)
        return 1
    return 0


def main():
    os.umask(0o077)
    root = Path.home() / ".local/lib/cafe-home-remote"
    state = Path.home() / ".local/state/cafe-home-remote/deploy"
    try:
        state.mkdir(parents=True, exist_ok=True)
        with (state / "helper-update.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 0
            return cycle(root, state)
    except (OSError, ValueError, subprocess.SubprocessError, UpdateError):
        print("Deploy helper runner could not complete safely; inspect its journal and backup.", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
