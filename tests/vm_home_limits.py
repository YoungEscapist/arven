#!/usr/bin/env python3
"""Exercise the 16 MiB wire limit and fork an older home in real Linux 7.4 guests."""
import hashlib
import os
from pathlib import Path
import struct
import sys
import tempfile

from vm_home import guest, require, snapshot


LIMIT = 16 << 20
# One regular file "z". Count, kind, name length, content length and the name
# are included in the limit. Mark both ends of a sparse file to detect clipping.
SIZE = LIMIT - len(b"NXHOME1\n") - struct.calcsize(">IBHI") - len(b"z")
NAME = "Заметка 例.txt"


def set_name(check):
    # Only ASCII passes through the serial line editor. The guest creates
    # a real UTF-8 name with a space so the save and restore exercise its bytes.
    octets = "".join(f"\\{b:03o}" for b in NAME.encode())
    check(f"name=$(printf '{octets}')")


def exercise(store):
    with guest(store) as check:
        check(f"busybox rm services.nith && busybox truncate -s {SIZE + 1} z")
        check("test ! -e .ash_history")
        require(b"home exceeds 16 MiB" in check("! home save"), "oversized home accepted")
        require(b"No pending snapshot" in check("home status"), "failed save queued data")
    require(not os.path.lexists(store), "failed save created the home store")

    with guest(store) as check:
        check("busybox rm services.nith && printf H >z")
        check(f"busybox truncate -s {SIZE - 1} z && printf '\\377' >>z")
        require(f"Queued {LIMIT} bytes".encode() in check("home save", timeout=90), "wrong queued size")
    first = snapshot(store)
    content = b"H" + bytes(SIZE - 2) + b"\xff"
    digest = hashlib.sha256(b"NXHOME1\n" + struct.pack(">IBHI", 1, 1, 1, SIZE) + b"z")
    digest.update(content)
    filename = Path(f"00000001-{digest.hexdigest()}.nxh")
    require(first.get(filename) == digest.digest() and (store / filename).stat().st_size == LIMIT,
            "full-size snapshot changed during transfer")
    print("PASS 16 MiB + 1 rejected without publication, exactly 16 MiB saved byte for byte")

    with guest(store, "aarch64") as check:
        expected = hashlib.sha256(content).hexdigest()
        require(f"{expected}  z".encode() in check("busybox sha256sum z", timeout=90), "restored data changed")
        check("busybox cmp services.nith /etc/nixith/user/services.nith")
        check("test ! -e .ash_history")
        set_name(check)
        check('busybox rm z && echo second >"$name"')
        check("home save", timeout=60)
    second = snapshot(store)
    require(first.items() < second.items() and len(second) == 3, "missing second generation")

    with guest(store, restore=1) as check:
        set_name(check)
        check('test -f z && test ! -e "$name"')
        check('busybox rm z && echo third >"$name"')
        check("home save", timeout=60)
    third = snapshot(store)
    require(second.items() < third.items() and len(third) == 4, "restoring generation 1 rewrote history")

    with guest(store) as check:
        require(b"Loaded generation 3" in check("home status"), "wrong default generation")
        set_name(check)
        check('test ! -e z && test "$(cat "$name")" = third')
        require(NAME.encode() in check('busybox sha256sum "$name"'), "UTF-8 name changed")
        check('echo unsaved >"$name"')
    require(snapshot(store) == third, "shutdown without home save changed history")
    print("PASS full ARM64 restore, default Nith draft, UTF-8 path, 1 to 3 fork and no implicit save")


if __name__ == "__main__":
    if not os.getuid() or not os.geteuid():
        sys.exit("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="nixith home limits ") as tmp:
        exercise(Path(tmp).resolve() / "store")
