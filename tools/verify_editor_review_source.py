"""Verify fixed review-only vendor sources against exact committed upstream bytes."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

PIN="64f848566ec5978515edf8c78e495e63de86e082"
SOURCE_PATHS={name+".mjs":"tools/"+name+".mjs" for name in (
    "browser_strict_shared_draft_review","browser_edit_profile_draft_review",
    "browser_public_bundle_read_review","browser_graphics_history_draft_review",
    "browser_profile_editor_panel_review","browser_cs2_graphics_panel_review")}
SOURCE_PATHS["shared-schema-v1.json"]="tools/fixtures/shared-schema-v1.json"
ROOT=Path(__file__).resolve().parents[1]/"web"/"editor-review"

def check(launcher_root):
    # Historical Git object, not mutable checked-out files, filters or replace refs.
    env={k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
    def git(*args):
        return subprocess.check_output(["git","--no-replace-objects","-C",str(launcher_root),*args],
                                       env=env,timeout=10)
    manifest=json.loads((ROOT/"source-manifest.json").read_text(encoding="utf-8"))
    expected={"source":PIN,"files":{}}
    if git("rev-parse",PIN+"^{commit}").decode().strip()!=PIN:
        raise ValueError("Unexpected upstream source")
    for name,path in SOURCE_PATHS.items():
        raw=git("show",PIN+":"+path)
        if raw!=(ROOT/name).read_bytes():
            raise ValueError("Vendored editor source differs: "+name)
        expected["files"][name]={"sourcePath":path,"sha256":hashlib.sha256(raw).hexdigest()}
    if manifest!=expected:
        raise ValueError("Vendored editor source manifest differs")
    if set(p.name for p in ROOT.iterdir()) != set(SOURCE_PATHS)|{"editor-preview.mjs","source-manifest.json"}:
        raise ValueError("Unexpected editor preview asset")
    print("PASS: seven exact pinned upstream editor sources, no divergent copies.")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--launcher-root",required=True,type=Path)
    check(p.parse_args().launcher_root)
