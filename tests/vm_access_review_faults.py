#!/usr/bin/env python3
"""Verify the diskless reviewer's behavior when a test-only second opinion fails."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import access_choice as choice  # noqa: E402
import access_review as review  # noqa: E402
import image  # noqa: E402
import make_access_select as selection  # noqa: E402
import ram_lab  # noqa: E402
import vm_runtime as vm  # noqa: E402

# One permit generates four outputs in command-major order. Swap two
# different results to check that comparing totals alone cannot succeed.
EXACT = "12 12 13 15"
FIXTURES = {
    "missing program": None,
    "same counts in wrong order": "echo 12 12 15 13",
    "early EOF": "echo 12 12 13",
    "extra reply": "echo 12 12 13 15 15",
    "failure after exact reply": "echo " + EXACT + "\nexit 1",
    # Outlast the reviewer's own deadline and the outer VM timeout. Exec keeps
    # the stalled process directly under the reviewer's supervision.
    "no reply before deadline": "exec /bin/busybox sleep 120",
    "no exit after exact reply": "echo " + EXACT + "\nexec 1>&-\nexec /bin/busybox sleep 120",
    "exact reply": "echo " + EXACT,
}
# The second table is disabled and therefore has one expected result (10).
# First return the entire correct first grid. A failure on the second side
# must then discard the whole result, including that first grid.
PAIR_FIXTURES = {
    "second table wrong reason": "echo 11",
    "second table missing response": "exit 0",
    "second table extra reply": "echo 10 10",
    "second table failed status": "echo 10\nexit 1",
    "second table hangs after reply": "echo 10\nexec 1>&-\nexec /bin/busybox sleep 120",
    "both tables exact": "echo 10",
    "shared deadline exhausted": "/bin/busybox sleep 6\necho 10",
}


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="nx-review-fixture-") as tmp, ExitStack() as stack:
        work = Path(tmp)
        fd = ram_lab.sealed(args.kernel, stack)
        kernel = Path(f"/proc/self/fd/{fd}")
        if vm.kernel_version(kernel) != "7.4.0":
            raise ValueError("Linux 7.4.0 required")
        root = work / "root"
        for name in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "project"):
            (root / name).mkdir(parents=True)
        image.trusted_program(root, args.reviewer, "bin/review", runtime="selection")
        (root / "project/first.nith").write_bytes(choice.example("doas-rs"))
        (root / "project/request").write_bytes(review.request(False, "demo", [], audit=True))
        # The test image is built from trusted local programs, separately
        # from every release archive. No test hooks are built into the guest.
        original = selection.boot_files(work, args, root, "missing.cpio")
        checker = root / "bin/access-rattle"
        fixtures = PAIR_FIXTURES if args.audit_compare else FIXTURES | PAIR_FIXTURES
        for index, (fault, body) in enumerate(fixtures.items()):
            if args.case and fault not in args.case:
                continue
            paired = fault in PAIR_FIXTURES
            if paired:
                words = ["/libexec/nixith/identity", "--uid"] if args.audit_compare else []
                (root / "project/request").write_bytes(review.request(
                    True, "demo", words, audit_diff=not args.audit_compare, audit_compare=args.audit_compare))
                (root / "project/second.nith").write_bytes(
                    b'system { hostname = "off" init = ninit access = { provider = none } }\n')
                pause = "/bin/busybox sleep 6\n" if fault == "shared deadline exhausted" else ""
                body = f'if [ "$enabled" = 1 ]; then\n{pause}echo {EXACT}\nelse\n{body}\nfi'
            initrd = original
            if body is not None:
                # The fixed script only reads numeric labels and writes a
                # synthetic reply. No part of the project is shell code.
                checker.write_text("#!/bin/sh\nset -eu\nread kind enabled rest\n/bin/busybox cat >/dev/null\n"
                                   + body.replace("echo ", "printf '%s\\n' ") + "\n")
                checker.chmod(0o755)
                initrd = work / f"{index}.cpio"
                image.cpio(root, initrd)
            with ExitStack() as boot:
                initfd = ram_lab.sealed(initrd, boot)
                cmd = choice.command(kernel, Path(f"/proc/self/fd/{initfd}"), args.tcg)
                cmd[cmd.index("-append") + 1] += " nixith.review-test=1"
                guest = sp.run(cmd, pass_fds=(fd, initfd), stdin=sp.DEVNULL,
                               stdout=sp.PIPE, stderr=sp.STDOUT, timeout=100 if args.tcg else 40)
            try:
                status, text = review.report(guest, compare=paired, query=args.audit_compare,
                                             audit=not paired, audit_diff=paired and not args.audit_compare,
                                             audit_compare=args.audit_compare)
            except ValueError as err:
                if fault in ("exact reply", "both tables exact") or "Rattle" not in str(err):
                    raise AssertionError(f"{fault}: expected a completed review") from err
            else:
                if args.audit_compare:
                    if (fault != "both tables exact" or status != 1
                            or "before  doas-rs  authenticate  exact rule, authentication required" not in text
                            or "after   none  deny  provider disabled" not in text or "--uid" in text):
                        raise AssertionError(f"{fault}: invalid audit compare status")
                elif paired:
                    if (fault != "both tables exact" or status != 1
                            or "before=4  after=1  engine-mismatches=0" not in text
                            or "kept=0  gained=0  lost=1" not in text
                            or "same=0  reason-changed=3" not in text):
                        raise AssertionError(f"{fault}: invalid audit diff status")
                elif fault != "exact reply" or status != 0 or "4 checks  0 differences" not in text:
                    raise AssertionError(f"{fault}: invalid audit status")
            print("PASS", fault, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--ninit", type=Path, required=True)
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--reviewer", type=Path, default=ROOT / "build/access-review-guest")
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--audit-compare", action="store_true", help="check the exact two-policy request")
    parser.add_argument("--case", action="append", choices=tuple(FIXTURES | PAIR_FIXTURES))
    args = parser.parse_args()
    if args.audit_compare and args.case and not set(args.case) <= PAIR_FIXTURES.keys():
        parser.error("--audit-compare requires paired fixtures")
    if not os.getuid() or not os.geteuid() or not args.busybox:
        parser.error("use an ordinary account with BUSYBOX set")
    if image.sha(args.busybox) != ram_lab.BUSYBOX["x86_64-linux"]:
        parser.error("expected the reviewed BusyBox")
    exercise(args)
