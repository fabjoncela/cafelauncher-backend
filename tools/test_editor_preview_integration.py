"""Actual disposable backend GETs with the inert adapter DOM fixture; no live service."""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_backend import ApiTests, profile_payload, graphics_payload
import json
import server

if __name__ == "__main__":
    test = ApiTests()
    test.setUp()
    try:
        token = "sync-token-"+"s"*40  # Fabricated fixture token, never passed to Node.
        for name in server.PROFILE_CFG_FILES:
            payload = {"expectedRevision": 0, "profile": profile_payload(name),
                       "graphics": graphics_payload(name), "cfg": 'sensitivity "1.2"\n'}
            test.assertEqual(test.request(f"/v1/profiles/{name}/sync", method="PUT",
                                         body=json.dumps(payload).encode(), token=token)[0], 200)
        changed=graphics_payload()
        changed["Settings"]["MSAASamples"]=4
        test.assertEqual(test.put_bundle(1, token=token, graphics=changed)[0], 200)
        with server._connect() as connection:
            before = tuple(connection.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()) + tuple(connection.execute("SELECT COUNT(*) FROM action_requests").fetchone())
        with patch.dict(os.environ, {"CAFE_EDITOR_PREVIEW_REVIEW": "1"}):
            # Fixed loopback URL only; no backend config/fixture tokens inherited.
            env = {k: v for k, v in os.environ.items() if k.upper() in
                   {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"}}
            result = subprocess.run(["node", str(ROOT/"tools"/"test_editor_preview_adapter.mjs"),test.base],
                                    env=env, check=False, timeout=20, capture_output=True,text=True)
            test.assertEqual(result.returncode,0,result.stdout+result.stderr)
            test.assertIn("PASS",result.stdout)
            print(result.stdout.strip())
        with server._connect() as connection:
            after = tuple(connection.execute("SELECT COUNT(*) FROM profile_revisions").fetchone()) + tuple(connection.execute("SELECT COUNT(*) FROM action_requests").fetchone())
        test.assertEqual(before,after)
    finally:
        test.tearDown()
