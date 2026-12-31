#!/usr/bin/env python3
"""Compare Rust and paired service requests with the same temporary account and graph."""
import argparse
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess as sp
import sys
import tempfile

import vm_access_pam as pam
from vm_access_pam import ROOT, LAB, image, ram_lab
from vm_access_timing import BUSYBOX, paired_record, require
import personal

ORDER = ("rust", "paired", "paired", "rust", "paired", "rust", "rust", "paired")
SERVICE = ("accelerator", "boot", "path", "index", "request_ns", "service_pid", "identity_pid")
BATCH = ("accelerator", "boot", "batch", "calls", "rust_ns", "paired_ns")
PREFIX = "NX-SERVICE-COST "
CALLS = 544 * 128
BATCHES = 22


def tools(work):
    clock, rules = work / "measure-action", work / "measure-rules"
    rust = (os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O", "-C", "strip=symbols")
    image.run(*rust, "--cfg", "bench_action", LAB / "timing.rs", "-o", clock)
    image.run(*rust, "--cfg", "access_console_lab", "--cfg", "access_pam_lab", "--cfg", "access_paired",
              "--extern", f"nith_access={ROOT}/build/libnith_access.rlib", "-L", f"native={pam.PAIRED_LIB.parent}",
              "-C", f"link-arg=-Wl,-rpath,{pam.PAIRED_LIB.parent}", LAB / "rules_timing.rs", "-o", rules)
    return clock, rules


def guest(parent, args, kind, pair, count, programs):
    require(kind in ORDER and count in (2, 22), "invalid service timing fixture")
    paired = kind == "paired"
    work = parent / kind
    work.mkdir(mode=0o700)
    options = argparse.Namespace(**vars(args), doas_service=True, paired=paired, policy=pam.SERVICE_POLICY,
                                 doas=True, doas_action=True, local=True, console=True,
                                 sudo_validate=False, sudo_session=False)
    root = pam.prepare_tree(work, options, service_clock=True)
    shutil.copyfile(LAB / "timing-input", root / "etc/nixith/timing-input")
    shutil.copyfile(LAB / "check-service-timing", root / "bin/check-access")
    clock, rules = programs
    image.trusted_program(root, clock, "bin/measure-action", runtime="clock")
    if paired:
        # Only the unprivileged batch test runs after the service has stopped.
        # It uses the same witness bytes as the live verifier.
        image.trusted_program(root, rules, "bin/measure-rules", runtime="clock")
        for library in (root / "lib/clock").iterdir():
            if image.run("patchelf", "--print-rpath", library).strip():
                image.run("patchelf", "--remove-rpath", library)
        require(image.sha(root / "lib/clock/libnx_policy.so") == image.sha(root / "lib/auth/libnx_policy.so"),
                "different Rattle code in batch and service")
    for name, value in zip(("paired-token", "paired-record", "samples"), (*pair, str(count).encode()), strict=True):
        with (root / "root" / name).open("xb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(value)
    for name, enabled in (("bin/sudo", False), ("etc/shadow", False), ("lib/auth/pam_unix.so", False),
                          ("lib/auth/libnx_policy.so", paired), ("bin/measure-rules", paired),
                          ("libexec/nixith/identity", True), ("bin/verdict-probe", True)):
        require(os.path.lexists(root / name) == enabled, "unexpected service benchmark contents")
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    archive = work / "test.cpio"
    image.cpio(root, archive)
    return archive


def parse(serial, kind, count, pair):
    require(kind in ORDER and count in (2, 22), "invalid service mode")
    require(all(v and v not in serial for v in pair) and b"$argon2" not in serial, "credential in output")
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [s for s in lines if s.startswith(("NX-", "ACCESS-LAB ", "NIXITH-SHUTDOWN"))]
    for line in markers:
        if re.fullmatch(PREFIX + r"stopped [a-z-]{1,16}", line):
            raise ValueError("service timing stopped at " + line.split()[-1])
    batches = BATCHES if kind == "paired" else 0
    require(len(markers) == 3 + count + batches and markers[-2:] == [PREFIX + "complete", "NIXITH-SHUTDOWN"]
            and not any("panicked at " in row or (row.startswith("ninit: ") and row.endswith(" failed"))
                        for row in lines), "incomplete service timing trace")
    first = re.fullmatch(PREFIX + r"start " + kind + r" ([1-9][0-9]{0,6})", markers[0])
    require(first and 1 < int(first[1]) < 4194304, "invalid verifier identity")
    server = int(first[1])
    actions, blocks, seen = [], [], {server}
    for i, marker in enumerate(markers[1:count + 1], 1):
        m = re.fullmatch(PREFIX + rf"sample {i} ([1-9][0-9]{{0,10}}) ([1-9][0-9]{{0,6}})", marker)
        require(m, "bad service sample order")
        elapsed, pid = map(int, m.groups())
        require(0 < elapsed < 25_000_000_000 and 1 < pid < 4194304 and pid not in seen,
                "invalid timing or reused action")
        seen.add(pid)
        actions.append((elapsed, server, pid))
    for i, marker in enumerate(markers[count + 1:-2], 1):
        m = re.fullmatch(PREFIX + rf"batch {i} {CALLS} ([1-9][0-9]{{0,10}}) ([1-9][0-9]{{0,10}})", marker)
        require(m, "bad comparison batch")
        times = tuple(map(int, m.groups()))
        require(all(0 < t < 30_000_000_000 for t in times), "batch out of range")
        blocks.append((CALLS, *times))
    return actions, blocks


def save(output, actions, blocks):
    with tempfile.TemporaryDirectory(prefix=".service-cost-", dir=output.parent) as tmp:
        stage = Path(tmp) / "results"
        stage.mkdir()
        for filename, head, rows in (("service.tsv", SERVICE, actions), ("batch.tsv", BATCH, blocks)):
            with (stage / filename).open("x", encoding="ascii") as f:
                print(*head, sep="\t", file=f)
                for row in rows:
                    print(*row, sep="\t", file=f)
        personal.publish(stage, output)


def summarize(actions, blocks):
    for mode in ORDER[:2]:
        warm = sorted(row[4] for row in actions if row[2] == mode and row[3])
        first = [row[4] for row in actions if row[2] == mode and not row[3]]
        p95 = warm[(95 * len(warm) + 99) // 100 - 1]
        print(mode, "first_ms", [round(v / 1e6, 3) for v in first], "n", len(warm),
              f"median_ms {statistics.median(warm)/1e6:.3f} p95_ms {p95/1e6:.3f}")
    for mode, i in zip(ORDER[:2], (4, 5), strict=True):
        print(mode, "batches", len(blocks), "ns/call", round(statistics.median(r[i] / r[3] for r in blocks), 3))
    print("median paired minus raw per batch, ns/call", round(statistics.median((r[5]-r[4])/r[3] for r in blocks), 3))


def exercise(args):
    require(sp.check_output(["stat", "-f", "-c", "%T", "/dev/shm"]).strip() == b"tmpfs",
            "service measurements require tmpfs")
    require(image.sha(args.busybox) == BUSYBOX, "wrong BusyBox")
    require(args.tcg or (os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)),
            "KVM is unavailable, choose --tcg explicitly")
    count, order = (2, ORDER[:2]) if args.smoke else (22, ORDER)
    accel = "tcg" if args.tcg else "kvm"
    actions, blocks = [], []
    with tempfile.TemporaryDirectory(prefix="access-service-cost-", dir="/dev/shm") as folder:
        root = Path(folder)
        programs = tools(root)
        pair = paired_record()
        guests = {kind: guest(root, args, kind, pair, count, programs) for kind in ORDER[:2]}
        for name in ("etc/nixith/services/plan", "etc/nixith/access.plan", "libexec/nixith/identity",
                     "bin/ninit", "lib/auth/pam_nx_test.so", "bin/measure-action", "etc/pam.d/nx-doas",
                     "root/paired-token", "root/paired-record"):
            require(len({image.sha(root / k / "root" / name) for k in guests}) == 1, "unequal benchmark inputs")
        print(accel, "kernel", image.sha(args.kernel), "ninit", image.sha(args.ninit))
        print("identity", image.sha(root / "paired/root/libexec/nixith/identity"))
        for boot, name in enumerate(order, 1):
            serial = ram_lab.launch(root, args.kernel, guests[name], lab="access", tcg=args.tcg)
            samples, batches = parse(serial, name, count, pair)
            actions.extend((accel, boot, name, i, *row) for i, row in enumerate(samples))
            blocks.extend((accel, boot, i, *row) for i, row in enumerate(batches))
            print(f"PASS boot {boot} {name} service, {len(samples)} requests, {len(batches)} batch pairs", flush=True)
    if not args.smoke:
        summarize(actions, blocks)
        if args.results:
            save(args.results, actions, blocks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--tcg", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true")
    mode.add_argument("--results", type=Path, help="save the two TSV files under a new directory")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not args.busybox:
        parser.error("run as a normal build user with BUSYBOX set")
    if args.results and os.path.lexists(args.results):
        parser.error("choose a new path for the results")
    os.umask(0o022)
    try:
        exercise(args)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"service benchmark: {error}")
