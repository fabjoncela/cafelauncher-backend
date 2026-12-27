"""Fail on drift from the exact qualified Cs-script preview modules."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

PIN = "66722c1e3631c5644a569a97e56067b262f8d933"
SOURCE_PATHS = {name: "tools/" + name for name in (
    "browser_crosshair_preview_review.mjs", "browser_viewmodel_preview_review.mjs",
)}
ROOT = Path(__file__).resolve().parents[1] / "web" / "editor-local-previews"

def unique_object(rows):
    result = {}
    for key, value in rows:
        if key in result:
            raise ValueError("Duplicate source manifest key")
        result[key] = value
    return result

def check(launcher_root):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(launcher_root), *args],
                                       env=env, timeout=10)
    if git("rev-parse", PIN + "^{commit}").decode("ascii").strip() != PIN:
        raise ValueError("Unexpected pinned upstream source")
    expected = {"source": PIN, "files": {}}
    for name, path in SOURCE_PATHS.items():
        raw = git("show", PIN + ":" + path)
        if raw != (ROOT / name).read_bytes():
            raise ValueError("Vendored local preview differs: " + name)
        expected["files"][name] = {"sourcePath": path, "sha256": hashlib.sha256(raw).hexdigest()}
    manifest = json.loads((ROOT / "source-manifest.json").read_text(encoding="utf-8"),
                          object_pairs_hook=unique_object)
    if manifest != expected:
        raise ValueError("Local preview source manifest differs")
    inventory = {p.name for p in ROOT.iterdir() if p.is_file() and not p.is_symlink()}
    closed = set(SOURCE_PATHS) | {"local-cs2-previews.mjs", "source-manifest.json"}
    if inventory != closed or len(list(ROOT.iterdir())) != len(closed):
        raise ValueError("Unexpected local preview asset")
    print("PASS: two exact pinned shared CS2 preview modules, closed inventory, no source drift.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--launcher-root", required=True, type=Path)
    check(parser.parse_args().launcher_root)
