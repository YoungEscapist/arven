#!/usr/bin/env python3
"""Compare pinned Base64, SHA-256, ls or dd applets in a disposable Linux 7.4.0 RAM guest."""
import argparse
from contextlib import ExitStack
import hashlib
from math import ceil
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "tests/uutils"
sys.path.insert(0, str(ROOT / "tools"))
import image  # noqa: E402
import vm_runtime as runtime  # noqa: E402
from ram_lab import sealed  # noqa: E402
import workstation_uutils as uutils  # noqa: E402

BUSYBOX_DIGEST = "f8155068994d1fd504e8bbdaa7fd4ad5eacc2b69fb52dd5ba5b2a3d8100214eb"
CONTEXT = "UUTILS-BENCH Linux 7.4.0 ninit uid=1000 gid=1000"
WORKLOADS = {"empty": "empty_file", "input": "encode_64_MiB"}
SHA_WORKLOADS = {"sha256_sample": "sha256_7_B", "sha256_input": "sha256_64_MiB"}
DD_WORKLOADS = {"dd_sample": "dd_7_B", "dd_input": "dd_64_MiB"}
DD_BLOCK_SIZE = 65536
LISTINGS = (8, 128, 512, 1024, 2048, 8192)
IMPLEMENTATIONS = ("busybox", "uutils")
ROUNDS = 21
SAMPLE = re.compile(r"UUTILS-BENCH sample (empty|input|(?:sha256|dd)_(?:sample|input)|ls_[1-9][0-9]{0,3}) "
                    r"([1-9][0-9]?) (busybox|uutils) ([1-9][0-9]{0,18}) ([0-9]{1,9})")


def compressed_size(work, archive):
    output = work / "lab.cpio.zst"
    image.run("zstd", "-q", "--single-thread", "-10", "-f", archive, "-o", output)
    return output.stat().st_size


def populate(work, args):
    if image.sha(args.busybox) != BUSYBOX_DIGEST:
        raise ValueError("expected the pinned Workstation BusyBox 1.37.0 binary")
    optional = args.extra or args.files or args.plan is not None
    root = work / "root"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "tmp"):
        (root / folder).mkdir(parents=True)
    for name in ("passwd", "group"):
        shutil.copyfile(ROOT / "configs/console/etc" / name, root / "etc" / name)
    for source, dest in (
        (args.busybox, "bin/busybox"),
        (LAB / "init", "init"),
        (LAB / ("extra-session" if optional else "benchmark"), "bin/benchmark"),
        (ROOT / "boot/final", "bin/final"),
    ):
        shutil.copyfile(source, root / dest)
        (root / dest).chmod(0o755)
    for name in ("sh", "false", "true"):
        (root / "bin" / name).symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    if optional:
        (root / "bin/cat").symlink_to("busybox")
        if args.plan is not None:
            image.trusted_program(root, args.nith, "bin/nith", runtime="bench")
            check = "profile-check"
            selected = set(uutils.selected(args.plan))
            for group, script in ((uutils.FILESYSTEM_COMMANDS, "filesystem-check"),
                                  (uutils.LISTING_COMMANDS, "listing-check")):
                if set(group) <= selected:
                    shutil.copyfile(LAB / script, root / "etc/nixith" / script)
        else:
            check = "files-check" if args.files else "extra-check"
        shutil.copyfile(LAB / check, root / "etc/nixith" / check)
    elapsed = work / "elapsed"
    image.run(os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
              LAB / "elapsed.c", "-o", elapsed)
    image.trusted_program(root, elapsed, "bin/elapsed", runtime="bench")
    image.trusted_program(root, args.ninit, "bin/ninit", runtime="bench")
    image.run(args.nith, "compile", LAB / "bench.nith", root / "etc/nixith/services")
    image.run(args.ninit, "--check", root / "etc/nixith/services")
    archive = work / "lab.cpio"
    if args.size:
        base_archive = work / "baseline.cpio"
        image.cpio(root, base_archive)
        baseline = compressed_size(work, base_archive)
    plan = args.plan
    if args.listing:
        plan = uutils.compile_profile(args.nith, ROOT / "configs/console/next-shell.nith")
        if "ls" not in uutils.selected(plan):
            raise ValueError("the System r5 shell must include ls")
    if args.dd:
        plan = uutils.compile_profile(args.nith, ROOT / "configs/console/next-r17.nith")
        if "dd" not in uutils.selected(plan):
            raise ValueError("the System r17 shell must include dd")
    shell = uutils.stage(root, extra=args.extra, files=args.files, plan=plan)
    if optional:
        (root / "etc/nixith/shell-path").write_bytes(shell)
    image.cpio(root, archive)
    if args.size:
        expanded = compressed_size(work, archive)
        print(f"RAM initrd compressed bytes (zstd -10): baseline={baseline} "
              f"with_uutils={expanded} delta={expanded - baseline}", flush=True)
    return archive


def report(result, sha256=False, listing=False, dd=False):
    workloads = SHA_WORKLOADS if sha256 else WORKLOADS
    expected_hashes = [
        "UUTILS-BENCH encoded_sha256 a100c27321d9eddd72286fe279a159107a66a59839ee94eda9d13aee925d1312",
    ]
    if sha256:
        expected_hashes = [
            "UUTILS-BENCH sha256 sample aaf9ff488e0767da5ea1d56118e6f65a16c5633b0cefc1fa089bd3ab1810613d",
            "UUTILS-BENCH sha256 input 3b6a07d0d404fab4e23b6d34bc6696a6a312dd92821332385e5af7c01c421351",
        ]
    if listing:
        workloads = {f"ls_{count}": f"ls_{count}_files" for count in LISTINGS}
        expected_hashes = []
        for count in LISTINGS:
            output = "".join(f"item-{i:05d}\n" for i in range(count)).encode("ascii")
            expected_hashes.append(f"UUTILS-BENCH listing {count} {hashlib.sha256(output).hexdigest()}")
    if dd:
        workloads = DD_WORKLOADS
        expected_hashes = [
            f"UUTILS-BENCH dd sample {DD_BLOCK_SIZE} aaf9ff488e0767da5ea1d56118e6f65a16c5633b0cefc1fa089bd3ab1810613d",
            f"UUTILS-BENCH dd input {DD_BLOCK_SIZE} 4c4203b7a12a8e34a25fb985ac55da09040200a7752a11e2f34812951401fd62",
        ]
    lines = result.stdout.decode("utf-8", "replace").splitlines()
    sample_lines = [line for line in lines if line.startswith("UUTILS-BENCH sample")]
    samples = [match.groups() for line in sample_lines if (match := SAMPLE.fullmatch(line))]
    expected_order = []
    for workload in workloads:
        for index in range(1, ROUNDS + 1):
            order = IMPLEMENTATIONS if index % 2 else tuple(reversed(IMPLEMENTATIONS))
            expected_order.extend((workload, str(index), name) for name in order)
    protocol = [line for line in lines if line.startswith(("UUTILS-BENCH ", "NIXITH-SHUTDOWN"))
                and not line.startswith("UUTILS-BENCH cpu ")]
    if (result.returncode or len(sample_lines) != len(samples)
            or [sample[:3] for sample in samples] != expected_order
            or protocol != [CONTEXT, *expected_hashes, *sample_lines, "UUTILS-BENCH complete", "NIXITH-SHUTDOWN"]):
        for line in lines[-22:]:
            print("".join(char for char in line if char.isprintable())[:240], file=sys.stderr)
        raise SystemExit("RAM guest benchmark failed or returned incomplete samples")

    for line in lines:
        if line.startswith(("UUTILS-BENCH Linux ", "UUTILS-BENCH cpu ", "UUTILS-BENCH encoded_sha256 ",
                            "UUTILS-BENCH sha256 ", "UUTILS-BENCH listing ", "UUTILS-BENCH dd ",
                            "BusyBox v", "coreutils ")):
            print(line.removeprefix("UUTILS-BENCH "))
    print("workload\titeration\timplementation\telapsed_ns\tpeak_RSS_KiB")
    for workload, iteration, name, ns, rss in samples:
        print(workloads[workload], iteration, name, ns, rss, sep="\t")
    print("\nworkload\timplementation\tmedian_ms\tp95_ms\tmax_RSS_KiB")
    for workload, label in workloads.items():
        for name in IMPLEMENTATIONS:
            readings = [(int(ns), int(rss)) for mode, _, impl, ns, rss in samples
                        if mode == workload and impl == name]
            elapsed = sorted(ns for ns, _ in readings)
            p95 = elapsed[ceil(0.95 * len(elapsed)) - 1]
            peak = max(rss for _, rss in readings)
            print(label, name, f"{statistics.median(elapsed) / 1e6:.3f}", f"{p95 / 1e6:.3f}",
                  peak, sep="\t")


def extra_report(result, *, files=False, count=None, filesystem=False, listing=False):
    trace = result.stdout.decode("utf-8", "replace").splitlines()
    markers = [line for line in trace if line.startswith(("UUTILS-", "NIXITH-SHUTDOWN"))]
    completed = "UUTILS-FILES checked" if files else "UUTILS-EXTRA complete"
    if count is not None:
        completed = f"UUTILS-PROFILE checked {count}"
    if (result.returncode or markers != [
            "UUTILS-EXTRA Linux 7.4.0 ninit uid=1000 gid=1000",
            *(["UUTILS-FS links, modes, pipe, truncation, full filesystem"] if filesystem else []),
            *(["UUTILS-LIST checked"] if listing else []),
            completed,
            "UUTILS-EXTRA recovery used BusyBox",
            "UUTILS-EXTRA recovery used BusyBox",
            *(["UUTILS-FS restored"] if filesystem else []),
            *(["UUTILS-LIST restored"] if listing else []),
            "UUTILS-EXTRA restored uutils",
            "UUTILS-EXTRA finished", "NIXITH-SHUTDOWN"] or
            any("panicked at " in row or (row.startswith("ninit: ") and row.endswith(" failed")) for row in trace)):
        for row in trace[-14:]:
            print("".join(c for c in row if c.isprintable())[:180], file=sys.stderr)
        raise SystemExit("extra uutils checks failed")
    if listing:
        print("PASS dir, dircolors, pathchk, pr, vdir and post-rescue checks")
    if filesystem:
        print("PASS install, link, mkfifo, truncate, unlink, write errors and post-rescue checks")
    if count is not None:
        print(f"PASS {count} interactive applets match the Nith selection and the compiled plan")
    elif files:
        print("PASS 59 applets, split, csplit, od, sha512sum, b2sum and failure cases")
    else:
        print("PASS 54 applets, additional encodings, cksum, fmt, numfmt and output errors")
    print("PASS safe-profile and nx-busybox worked without coreutils, normal PATH restored")


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="uutils-guest-") as directory, ExitStack() as stack:
        work = Path(directory)
        initrd = populate(work, args)
        fds = [sealed(source, stack) for source in (args.kernel, initrd)]
        kernel, archive = [Path(f"/proc/self/fd/{fd}") for fd in fds]
        if runtime.kernel_version(kernel) != "7.4.0":
            raise ValueError("expected exactly Linux 7.4.0")
        cmd = runtime.qemu(kernel, archive, software=args.tcg)
        cmd[cmd.index("-append") + 1] += " nixith.uutils-bench=1"
        if args.sha256:
            cmd[cmd.index("-append") + 1] += " nixith.uutils-sha256=1"
        if args.listing:
            cmd[cmd.index("-append") + 1] += " nixith.uutils-ls=1"
        if args.dd:
            cmd[cmd.index("-append") + 1] += " nixith.uutils-dd=1"
        cmd += ["-smbios", "type=1,product=NixithUutilsLab1"]
        required = (("-nic", "none"), ("-display", "none"), ("-serial", "stdio"))
        if any(cmd[cmd.index(flag) + 1] != value for flag, value in required) or any(
                flag in cmd for flag in ("-drive", "-virtfs", "-fsdev", "-blockdev", "-netdev",
                                         "-hda", "-qmp", "-monitor", "-chardev", "-device")):
            raise ValueError("expected a RAM guest with only stdout serial, no display, network or disk")
        print(image.run(cmd[0], "--version").splitlines()[0])
        print(f"RAM guest: {cmd[cmd.index('-accel') + 1]}, {cmd[cmd.index('-smp') + 1]} vCPU, "
              f"{cmd[cmd.index('-m') + 1]} MiB", flush=True)
        for label, digest in (("kernel", runtime.sha(kernel)), ("ninit", image.sha(args.ninit)),
                              ("BusyBox", BUSYBOX_DIGEST), ("uutils", uutils.DIGEST)):
            print(f"{label} sha256 {digest}", flush=True)
        result = sp.run(cmd, cwd=work, pass_fds=fds, stdin=sp.DEVNULL,
                        stdout=sp.PIPE, stderr=sp.STDOUT, timeout=180)
        if args.extra or args.files or args.plan is not None:
            selection = set(uutils.selected(args.plan)) if args.plan is not None else set()
            count = None if args.plan is None else len(selection)
            extra_report(result, files=args.files, count=count,
                         filesystem=set(uutils.FILESYSTEM_COMMANDS) <= selection,
                         listing=set(uutils.LISTING_COMMANDS) <= selection)
        else:
            report(result, sha256=args.sha256, listing=args.listing, dd=args.dd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--tcg", action="store_true", help="use software emulation")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--listing", action="store_true", help="measure ls on six directories with 8 to 8192 visible files")
    mode.add_argument("--sha256", action="store_true", help="measure sha256sum on 7 B and 64 MiB")
    mode.add_argument("--dd", action="store_true", help="measure 7 B and 64 MiB tmpfs copies with a 64 KiB block")
    mode.add_argument("--extra", action="store_true", help="check the optional 54-command shell and recovery")
    mode.add_argument("--files", action="store_true", help="check the 59-command file tools profile and recovery")
    mode.add_argument("--uutils-profile", type=Path, help="check the command list chosen in Nith")
    parser.add_argument("--size", action="store_true", help="compare compressed RAM initrds")
    args = parser.parse_args()
    if (args.extra or args.files or args.uutils_profile) and args.size:
        parser.error("--size requires a benchmark")
    if not os.getuid() or not os.geteuid():
        parser.error("run as an ordinary build user")
    if args.busybox is None:
        parser.error("set BUSYBOX or pass --busybox")
    os.umask(0o022)
    args.plan = uutils.compile_profile(args.nith, args.uutils_profile) if args.uutils_profile else None
    exercise(args)
