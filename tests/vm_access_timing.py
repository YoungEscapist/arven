#!/usr/bin/env python3
"""Measure validation or a fixed diagnostic in separate offline RAM guests."""
import argparse
import ctypes
import os
from pathlib import Path
import re
import secrets
import shutil
import statistics
import subprocess as sp
import sys
import tempfile

import vm_access_pam as pam
from vm_access_pam import ROOT, LAB, image, ram_lab

ORDER = ("doas-rs", "sudo-rs", "sudo-rs", "doas-rs")
COLUMNS = ("request_ns", "credential_ns", "account_ns")
HEADER = ("accelerator", "boot", "provider", "iteration", *COLUMNS)
ACTION_HEADER = (*HEADER[:4], "request_ns", "identity_pid")
BUSYBOX = "f8155068994d1fd504e8bbdaa7fd4ad5eacc2b69fb52dd5ba5b2a3d8100214eb"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def paired_record():
    # A single random synthetic credential for every guest of one run.
    # No account database, login, environment variable or password prompt on the host.
    library = pam.SODIUM / "libsodium.so.26"
    require(image.sha(library) == pam.SODIUM_SHA256, "expected the pinned test library")
    sodium = ctypes.CDLL(str(library))
    require(sodium.sodium_init() >= 0, "could not initialize the test library")
    for option in ("strbytes", "opslimit_interactive", "memlimit_interactive"):
        getattr(sodium, "crypto_pwhash_" + option).restype = ctypes.c_size_t
    size = sodium.crypto_pwhash_strbytes()
    ops = sodium.crypto_pwhash_opslimit_interactive()
    memory = sodium.crypto_pwhash_memlimit_interactive()
    require((size, ops, memory) == (128, 2, 64 << 20), "unexpected test credential parameters")
    token = secrets.token_hex(24).encode("ascii")
    encoded = ctypes.create_string_buffer(size)
    encode = sodium.crypto_pwhash_str
    encode.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulonglong, ctypes.c_ulonglong, ctypes.c_size_t]
    require(encode(encoded, token, len(token), ops, memory) == 0, "test enrollment failed")
    require(re.fullmatch(rb"\$argon2id\$v=19\$m=65536,t=2,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}",
                         encoded.value), "unexpected credential format")
    return token, encoded.value


def initrd(parent, args, provider, pair, count, timer):
    require(provider in ORDER and count in (2, 22), "unknown timing configuration")
    work = parent / provider
    work.mkdir(mode=0o700)
    doas = provider == "doas-rs"
    action = args.action
    options = argparse.Namespace(**vars(args), doas=doas, local=doas, console=True, doas_action=doas and action,
                                 sudo_session=not doas and action, sudo_validate=not doas and not action,
                                 policy=ROOT / "configs/console" / ("access-pam.nith" if doas else "access-sudo.nith"))
    root = pam.prepare_tree(work, options, timing=not action, action_clock=action)
    shutil.copyfile(LAB / "timing-input", root / "etc/nixith/timing-input")
    shutil.copyfile(LAB / ("check-action-timing" if action else "check-timing"), root / "bin/check-access")
    image.trusted_program(root, timer, "bin/" + timer.name, runtime="clock")
    for name, value in zip(("paired-token", "paired-record", "samples"),
                           (*pair, str(count).encode("ascii")), strict=True):
        dest = root / "root" / name
        with dest.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(value)
        require(dest.read_bytes() == value, "credential staging mismatch")
    for name, wanted in (("etc/shadow", False), ("libexec/nixith/unix_chkpwd", False),
                         ("libexec/nixith/identity", action), ("lib/auth/pam_unix.so", action and not doas),
                         ("bin/measure-action", action), ("bin/measure-auth", not action),
                         ("bin/verdict-probe", doas), ("bin/sudo", not doas)):
        require(os.path.lexists(root / name) == wanted, "unexpected capability in timing guest")
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    archive = work / "timing.cpio"
    image.cpio(root, archive)
    return archive


def parse(serial, provider, count, pair):
    require(all(v and v not in serial for v in pair) and b"$argon2" not in serial, "test credential in console")
    require(provider in ORDER and count in (2, 22), "unknown timing configuration")
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [row for row in lines if row.startswith(("NX-TIMING", "NIXITH-SHUTDOWN"))]
    for row in markers:
        if re.fullmatch(r"NX-TIMING stopped (guard|console|ready|client|result|spans|cache|audit)", row):
            raise ValueError("failure at validation stage " + row.split()[-1])
    require(len(markers) == count + 3 and markers[0] == "NX-TIMING start " + provider
            and markers[-2:] == ["NX-TIMING complete", "NIXITH-SHUTDOWN"]
            and not any("panicked at " in row or row.startswith(("NX-RUN ", "NX-IDENTITY-", "ACCESS-LAB ", "NX-COST ", "NX-ACTION-COST"))
                        or (row.startswith("ninit: ") and row.endswith(" failed")) for row in lines),
            "unexpected timing trace")
    samples = []
    for i, marker in enumerate(markers[1:-2], 1):
        m = re.fullmatch(rf"NX-TIMING sample {i} ([1-9][0-9]{{0,10}}) ([1-9][0-9]{{0,10}}) ([1-9][0-9]{{0,10}})", marker)
        require(m, "bad timing sample or sequence")
        elapsed, auth, account = map(int, m.groups())
        require(auth + account < elapsed < 25_000_000_000, "inconsistent timing spans")
        samples.append((elapsed, auth, account))
    return samples


def parse_action(serial, provider, count, pair):
    require(all(v and v not in serial for v in pair) and b"$argon2" not in serial, "test credential in console")
    require(provider in ORDER and count in (2, 22), "unknown action timing configuration")
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [row for row in lines if row.startswith(("NX-", "NIXITH-SHUTDOWN", "ACCESS-LAB "))]
    for row in markers:
        if re.fullmatch(r"NX-ACTION-COST stopped (guard|console|provider|ready|client|result|stopped|"
                        r"duration|cache|retry|audit|sessions)", row):
            raise ValueError("failure at diagnostic stage " + row.split()[-1])
    require(len(markers) == count + 3 and markers[0] == "NX-ACTION-COST start " + provider
            and markers[-2:] == ["NX-ACTION-COST complete", "NIXITH-SHUTDOWN"]
            and not any("panicked at " in row or (row.startswith("ninit: ") and row.endswith(" failed"))
                        for row in lines), "unexpected diagnostic trace")
    samples, pids = [], set()
    for i, marker in enumerate(markers[1:-2], 1):
        m = re.fullmatch(rf"NX-ACTION-COST sample {i} ([1-9][0-9]{{0,10}}) ([1-9][0-9]{{0,6}})", marker)
        require(m, "bad diagnostic sample or sequence")
        elapsed, pid = map(int, m.groups())
        require(elapsed < 25_000_000_000 and 1 < pid < 4194304 and pid not in pids,
                "invalid timing or reused diagnostic PID")
        pids.add(pid)
        samples.append((elapsed, pid))
    return samples


def summarize(rows, columns=COLUMNS):
    for provider in ORDER[:2]:
        selected = [r for r in rows if r[2] == provider]
        for column, label in enumerate(columns, 4):
            first = [r[column] for r in selected if r[3] == 0]
            values = sorted(r[column] for r in selected if r[3] != 0)
            p95 = values[(95 * len(values) + 99) // 100 - 1]
            print(provider, label, "first_ms=" + ",".join(f"{n / 1e6:.3f}" for n in first),
                  f"n={len(values)} median_ms={statistics.median(values) / 1e6:.3f} p95_ms={p95 / 1e6:.3f}")


def exercise(args):
    require(sp.check_output(["stat", "-f", "-c", "%T", "/dev/shm"]).strip() == b"tmpfs",
            "timing fixtures require a memory-backed temporary directory")
    require(image.sha(args.busybox) == BUSYBOX, "wrong BusyBox")
    require(args.tcg or (os.uname().machine == "x86_64" and os.access("/dev/kvm", os.R_OK | os.W_OK)),
            "KVM is unavailable, choose --tcg explicitly")
    count = 2 if args.smoke else 22
    order = ORDER[:2] if args.smoke else ORDER
    accel = "tcg" if args.tcg else "kvm"
    rows = []
    with tempfile.TemporaryDirectory(prefix="access-timing-", dir="/dev/shm") as folder:
        root = Path(folder)
        timer = root / ("measure-action" if args.action else "measure-auth")
        image.run(os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
                  *(["--cfg", "bench_action"] if args.action else []), LAB / "timing.rs", "-o", timer)
        pair = paired_record()
        images = {name: initrd(root, args, name, pair, count, timer) for name in ORDER[:2]}
        print(f"Linux 7.4.0, PID 1 ninit, {accel}, two vCPUs, 640 MiB, no disk or network")
        print("kernel", image.sha(args.kernel), "ninit", image.sha(args.ninit))
        mode = "fixed identity" if args.action else "validation only"
        if args.action:
            identities = {image.sha(root / provider / "root/libexec/nixith/identity") for provider in images}
            require(len(identities) == 1, "the two diagnostic executables differ")
            print("identity", identities.pop())
        for index, name in enumerate(order, 1):
            print(f"Boot {index} {name} {mode}", flush=True)
            serial = ram_lab.launch(root, args.kernel, images[name], lab="access", tcg=args.tcg)
            samples = (parse_action if args.action else parse)(serial, name, count, pair)
            rows.extend((accel, index, name, i, *row) for i, row in enumerate(samples))
            print(f"PASS {name} {len(samples)} requests ({mode}), fresh authentication each time", flush=True)
    if args.smoke:
        return
    header = ACTION_HEADER if args.action else HEADER
    summarize(rows, ("request_ns",) if args.action else COLUMNS)
    if args.results:
        with args.results.open("x", encoding="ascii") as f:
            print(*header, sep="\t", file=f)
            for row in rows:
                print(*row, sep="\t", file=f)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=pam.access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--tcg", action="store_true")
    parser.add_argument("--action", action="store_true", help="time the full fixed identity request in dedicated guests")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true", help="validate the harness without recording timings")
    mode.add_argument("--results", type=Path, help="save raw timings in a new TSV file")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not options.busybox:
        parser.error("run as a normal build user with BUSYBOX set")
    if options.results and os.path.lexists(options.results):
        parser.error("choose a new path for the measurements")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"authentication timing: {error}")
