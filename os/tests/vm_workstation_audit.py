#!/usr/bin/env python3
"""Check installed --changes or --request with two UIDs and checker failures in RAM guests."""
import argparse
import os
from pathlib import Path
import tempfile

import vm_access_inspect as inspector
from vm_access_inspect import ROOT, access_policy, image, ram_lab

# Only hard-coded scripts in the private guest. No user policy reaches a shell.
# One exact rule produces four numeric responses. The disabled side has just one.
FIRST = b'''system {
    hostname = "audit" init = ninit etc = ["passwd"]
    access = {
        provider = doas-rs
        permit = [
            ["demo","root","/bin/busybox","touch","/run/proposal-1000/requested"],
            ["alice","root","/bin/busybox","touch","/run/proposal-1001/requested"]
        ]
    }
}
'''
OFF = b'system { hostname = "off" init = ninit access = { provider = none } }\n'
CORRECT = "printf '%s\\n' 12 12 13 15"
SECOND = {
    "wrong": "echo 11",
    "eof": "exit 0",
    "extra": "echo 10; echo 10",
    "nonzero": "echo 10; exit 1",
    "blocked": "echo 10; exec 1>&-; exec /bin/busybox sleep 90",
    # Each delay fits a fresh 15 s deadline. Only their sum exceeds one.
    "shared": "echo 10; if ! test -e retry; then echo $$ >slow-pid; exec /bin/busybox sleep 9; fi",
    "correct": "echo 10",
}
REJECT = ("missing", "mode", "parent", "link")
CASES = ("real", *REJECT, "reordered", *SECOND)


def expected(uid, request):
    if request:
        return f'''Nith  two proposals, system.access only (imports ignored)
Simulation only  uid={uid}  provider=doas-rs -> none
Rust + Rattle  before=4  after=1  engine-mismatches=0
One request  before=authenticate  after=disabled
request-changed=true
'''
    return f'''Nith  two proposals, system.access only (imports ignored)
Simulation only  uid={uid}  provider=doas-rs -> none
Rust + Rattle  before=4  after=1  engine-mismatches=0
Joint cases=4  paths=2  vectors=2  (including unlisted)
authenticate  kept=0  gained=0  lost=1
deny  same=0  reason-changed=3
policy-changed=true
Changed requests  listed=1  other-denials=3
authenticate -> disabled  ["/bin/busybox", "touch", "/run/proposal-{uid}/requested"]
'''


def checker(path, case):
    if case == "real":
        return
    if case == "parent":
        path.parent.chmod(0o775)
        return
    if case == "mode":
        path.chmod(0o775)
        return
    if case == "link":
        path.rename(path.with_name("original"))
        path.symlink_to("original")
        return
    path.unlink()
    if case == "missing":
        return
    first = "printf '%s\\n' 12 12 15 13" if case == "reordered" else CORRECT
    if case == "shared":
        first = "if ! test -e retry; then /bin/busybox sleep 9; fi; " + first
    second = SECOND.get(case, "echo 10")
    # Match the entire numeric protocol. A request for any other UID, leaked
    # arguments or a different number of rows must break the positive control.
    path.write_text(f"""#!/bin/sh
set -eu
uid=$(/bin/busybox id -u)
cd "/run/proposal-$uid"
data=$(/bin/busybox cat)
case "$data" in
    'review 1 0 0 1 1 1
review 1 0 1 1 1 1
review 1 1 0 1 1 1
review 1 1 1 1 1 1') echo first >>calls; {first} ;;
    'review 0 0 0') echo second >>calls; {second} ;;
    *) exit 2 ;;
esac
""")
    path.chmod(0o755)


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="changes-") as directory:
        work = Path(directory)
        root = inspector.prepare(work, args, False, audit=True)
        client = image.sha(root / "bin/doas-rs")
        print("Client SHA-256", client, flush=True)
        (root / "first.nith").write_bytes(FIRST)
        (root / "off.nith").write_bytes(OFF)
        view = "request" if args.request else "changes"
        (root / "audit-view").write_text(view + "\n")
        for uid in (1000, 1001):
            (root / f"expected-{uid}").write_text(expected(uid, args.request))
        engine = root / "libexec/nixith/access-rattle"
        original = engine.read_bytes()
        for case in args.case or CASES:
            result = "success" if case in ("real", "correct") else "unavailable" if case in REJECT else "failed"
            (root / "etc/nixith/expected").write_text(result + "\n")
            calls = "first\nsecond\n" if case in SECOND else "first\n" if case == "reordered" else ""
            (root / "expected-calls").write_text(calls)
            (root / "test-case").write_text(case + "\n")
            checker(engine, case)
            initrd = work / "inspect.cpio"
            image.cpio(root, initrd)
            output = ram_lab.launch(work, args.kernel, initrd, lab="inspect", tcg=args.tcg)
            lines = output.decode("utf-8", "replace").splitlines()
            marks = [line for line in lines if line.startswith("NX-INSPECT ")]
            if (marks != ["NX-INSPECT root declined", f"NX-INSPECT {view} 1000 {result}",
                          f"NX-INSPECT {view} 1001 {result}"] or "NIXITH-SHUTDOWN" not in lines
                    or any(line.startswith("ninit: ") and line.endswith(" failed") for line in lines)):
                raise ValueError(f"{case}: incomplete inspection, {len(marks)} markers")
            if b"/run/proposal-" in output or b"authenticate ->" in output:
                raise ValueError(f"{case}: detailed report in serial output")
            print("PASS", view, case, result, "UID 1000 and 1001, no command ran", flush=True)
            initrd.unlink()
            engine.unlink(missing_ok=True)
            engine.with_name("original").unlink(missing_ok=True)
            engine.parent.chmod(0o755)
            engine.write_bytes(original)
            engine.chmod(0o755)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--request", action="store_true", help="check the private one-request report")
    parser.add_argument("--case", action="append", choices=CASES)
    parser.set_defaults(system="x86_64-linux")
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary account")
    os.umask(0o022)
    exercise(parser.parse_args())
