#!/usr/bin/env python3
"""A home created without personal packages can contain an unusable profile.nith."""
import os
from pathlib import Path
import tempfile

from home_wire import record, snapshot
from vm_home import guest, require, snapshot as tree
from tools import home_store


def exercise(work):
    store = work / "history"
    payloads = [snapshot(record(b"profile.nith", kind=0), record(b"profile.nith/note", b"keep")),
                snapshot(record(b"profile.nith", b"#" * ((2 << 20) + 1)))]
    with home_store.Store(store) as history:
        for data in payloads:
            history.publish(data)
    before = tree(store)
    for n in (1, 2):
        with guest(store, packages=True, restore=n, expect_hint=b"Move it to a new name") as check:
            check("! nixith plan && ! command -v jq")
            check("svc status worker")
            check("test ! -e backup && busybox mv profile.nith backup")
            check("cp /etc/nixith/user/profile.nith profile.nith && nixith plan")
            if n == 1:
                check('test "$(cat backup/note)" = keep')
            else:
                check('test "$(busybox stat -c %s backup)" = 2097153')
        require(tree(store) == before, "restoring an incompatible draft changed the home store")
    print("PASS warning and non-destructive recovery for a directory and an oversized profile.nith")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        raise SystemExit("use a regular user")
    with tempfile.TemporaryDirectory(prefix="legacy user home ") as tmp:
        exercise(Path(tmp).resolve())
