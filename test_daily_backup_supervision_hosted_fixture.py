#!/usr/bin/env python3
"""Only for the exact disposable transient unit; no data deletion or production paths."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from daily_backup_supervision_fixture_review import require_same_mount, verify_disposable_scope


def expect_refusal(callback, category):
    try:
        callback()
    except ValueError as exc:
        if str(exc) != category:
            raise
    else:
        raise AssertionError("Expected refusal: " + category)


def main():
    if sys.argv[1:] == ["--expect-timeout-refusal"]:
        # This exercises the actual mismatched unit property, never supplies
        # the value or bypasses the observer.
        expect_refusal(verify_disposable_scope, "UnexpectedUnitTimeout")
        print("DisposableSystemdWrongTimeoutRefused")
        return
    if sys.argv[1:]:
        raise ValueError("Unexpected fixture arguments")
    verify_disposable_scope()
    with subprocess.Popen(["/usr/bin/python3", "-I", "-c", "import time; time.sleep(30)"],
                          user=65534, group=65534, extra_groups=[],
                          start_new_session=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            expect_refusal(verify_disposable_scope, "UnexpectedCgroupProcess")
        finally:
            child.terminate()
    verify_disposable_scope()
    # The leader exits successfully; its setsid descendant remains in the
    # service cgroup. Inherit no terminal or pipes, bounded natural exit.
    subprocess.run(
        ["/usr/bin/python3", "-I", "-c",
         "import os,time; child=os.fork(); os._exit(0) if child else None; os.setsid(); time.sleep(8); os._exit(0)"],
        user=65534, group=65534, extra_groups=[], stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5)
    expect_refusal(verify_disposable_scope, "UnexpectedCgroupProcess")
    end=time.monotonic()+10
    while True:
        try:
            verify_disposable_scope()
            break
        except ValueError as exc:
            if str(exc)!="UnexpectedCgroupProcess" or time.monotonic()>=end:
                raise
            time.sleep(.2)
    with tempfile.TemporaryDirectory(prefix="cafe-backup-mount-fixture-") as scratch:
        root=Path(scratch); source=root/"source"; bound=root/"bound"
        source.mkdir(); bound.mkdir()
        flags=os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        original=os.open(root,flags)
        try:
            pre=os.open(bound,flags)
            try:
                require_same_mount(original,pre)
            finally:
                os.close(pre)
            subprocess.run(["/usr/bin/mount", "--bind", str(source), str(bound)],
                           check=True,timeout=5)
            try:
                new=os.open(bound,flags)
                try:
                    if os.fstat(original).st_dev != os.fstat(new).st_dev:
                        raise AssertionError("Fixture did not exercise same-device bind mount")
                    expect_refusal(lambda:require_same_mount(original,new),"MountIdentityChanged")
                finally:
                    os.close(new)
            finally:
                subprocess.run(["/usr/bin/umount",str(bound)],check=True,timeout=5)
        finally:
            os.close(original)
    verify_disposable_scope()
    print("DisposableSystemdScopeAndMountObservationPassed")


if __name__ == "__main__":
    main()
