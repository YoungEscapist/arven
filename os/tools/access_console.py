"""Inspect Nith rules and run one diagnostic with a disposable code in an offline guest."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import zipfile
import zlib

import access_choice as choice
import access_details
import access_review as review
import portable
import vm_runtime as vm

PROVIDERS = choice.NAMES
INDEX = "access-lab.json"
SCRIPTS = ("__main__.py", "vm_runtime.py", "portable.py", "access_details.py", "access_choice.py",
           "access_review.py", "nixith_newc.py")
LIMITS = {**dict.fromkeys(SCRIPTS, 65536), "bzImage": 64 << 20, choice.IMAGE: 32 << 20,
          review.IMAGE: 32 << 20,
          **{p + ".cpio": 64 << 20 for p in PROVIDERS}}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def manifest(rows):
    meta = {"format": "nixith-access-lab-9", "verifier": "nx-verifier", "kernel": "7.4.0", "init": "ninit",
            "uid": 1000, "argv": ["/libexec/nixith/identity", "--uid"], "files": rows}
    return (json.dumps(meta, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def validate(archive):
    items = archive.infolist()
    allowed = {**LIMITS, INDEX: 4096}
    check(len(items) == len(allowed) and {i.filename for i in items} == allowed.keys(),
          "unexpected Access Lab contents")
    for item in items:
        check(0 < item.file_size <= allowed[item.filename] and item.flag_bits & 1 == 0
              and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED), "unsupported archive entry")
    raw = archive.read(INDEX)
    info = json.loads(raw)
    check(isinstance(info, dict) and isinstance(info.get("files"), dict), "bad lab index")
    rows = info["files"]
    check(rows.keys() == LIMITS.keys() and manifest(rows) == raw, "bad format or non-canonical index")
    for name, digest in rows.items():
        check(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest), "bad checksum")
        if name in SCRIPTS:
            check(hashlib.sha256(archive.read(name)).hexdigest() == digest, f"checksum mismatch for {name}")
    check(len({rows[name] for name in rows if name.endswith(".cpio")}) == len(PROVIDERS) + 2,
          "separate selection, review and provider guests required")
    return rows


def load(archive, rows, stack, provider):
    check(provider in PROVIDERS, "unknown provider")
    result = []
    for name in ("bzImage", provider + ".cpio"):
        fd, path = portable.memory(archive, name, stack)
        check(vm.sha(path) == rows[name], f"checksum mismatch for {name}")
        result.append((fd, path))
    (_, kernel), (_, initrd) = result
    check(vm.kernel_version(kernel) == "7.4.0", "Linux 7.4.0 required")
    with initrd.open("rb") as stream:
        check(stream.read(6) == b"070701", "expected an uncompressed guest archive")
    return tuple(fd for fd, _ in result), kernel, initrd


def command(kernel, initrd, software):
    cmd = vm.qemu(kernel, initrd, interactive=True, software=software)
    cmd += ["-smbios", "type=1,product=NixithAccessLab1"]
    cmd[cmd.index("-append") + 1] += " nixith.access-test=1 nixith.access-console=1"
    for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "chardev:tty"),
                          ("-chardev", "stdio,id=tty,signal=off")):
        check(cmd.count(option) == 1 and cmd[cmd.index(option) + 1] == value, "offline serial guest required")
    check(not set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-device", "-blockdev",
                                     "-netdev", "-hda", "-qmp", "-monitor"}), "unexpected QEMU device")
    return cmd


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, exit_on_error=False,
        epilog="After --review or --compare, add -- /absolute/command [ARG ...] to simulate one request.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify all four guests without launching QEMU")
    mode.add_argument("--example", action="store_true", help="print a compact Nith selection without QEMU")
    mode.add_argument("--plan", action="store_true", help="inspect the selected graph and rules")
    mode.add_argument("--source", action="store_true", help="print the selected guest's full Nith file")
    mode.add_argument("--review", type=Path, action="append", metavar="FILE.nith",
                      help="simulate system.access for one account without running any command")
    mode.add_argument("--audit", type=Path, action="append", metavar="FILE.nith",
                      help="cross-check command and argument combinations with Rust and Rattle")
    mode.add_argument("--audit-diff", type=Path, action="append", nargs=2, metavar=("BEFORE", "AFTER"),
                      help="cross-check both policies and count changed decisions for their combined requests")
    mode.add_argument("--audit-compare", type=Path, action="append", nargs=2, metavar=("BEFORE", "AFTER"),
                      help="cross-check both policies with Rust and Rattle for one command after --")
    mode.add_argument("--compare", type=Path, action="append", nargs=2, metavar=("BEFORE", "AFTER"),
                      help="compare two simulated policies without opening a login session")
    parser.add_argument("--login", action="append", metavar="NAME",
                        help="simulate this login at UID 1000 (default demo) for policy review and audit modes")
    parser.add_argument("--project", type=Path, action="append", metavar="FILE.nith",
                        help="choose the guest by compiling one Nith file in a separate offline VM")
    parser.add_argument("--provider", choices=PROVIDERS, action="append", help="choose one provider (default doas-rs)")
    parser.add_argument("--tcg", action="store_true", help="force CPU emulation")
    words = sys.argv[1:]
    sep = words.index("--") if "--" in words else len(words)
    argv = words[sep + 1:] if sep < len(words) else None
    try:
        args, extra = parser.parse_known_args(words[:sep])
    except argparse.ArgumentError:
        parser.error("invalid or conflicting options")
    if extra:
        parser.error("unexpected option or argument, use -- before a simulated request")
    paths = ()
    pairs = args.compare or args.audit_diff or args.audit_compare
    proposals = pairs or args.review or args.audit
    if proposals:
        if args.audit_compare and not argv:
            parser.error("--audit-compare needs exactly one request after --")
        if (args.audit or args.audit_diff) and argv is not None:
            parser.error("an audit checks the full matrix and takes no command")
        if (len(proposals) != 1 or args.provider or args.project
                or len(args.login or ()) > 1 or argv == []):
            parser.error("choose one policy review and at most one --login")
        paths = tuple(pairs[0]) if pairs else tuple(proposals)
    elif args.login or argv is not None:
        parser.error("--login and -- require a policy review")
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11) or not os.getuid() or not os.geteuid():
        parser.error("use Linux, Python 3.11+ and a regular account")
    if args.check and (args.provider or args.project or args.tcg):
        parser.error("--check is a separate operation")
    if args.project and (len(args.project) != 1 or args.provider or args.example):
        parser.error("use one --project without --provider or --example")
    if args.tcg and (args.example or (not args.project and (args.plan or args.source))):
        parser.error("--tcg requires a VM launch")
    if args.provider and len(args.provider) != 1:
        parser.error("choose a single provider")
    provider = (args.provider or PROVIDERS)[0]
    with ExitStack() as stack:
        with zipfile.ZipFile(sys.argv[0]) as archive:
            rows = validate(archive)
            if paths:
                try:
                    code, text = review.review(archive, rows, paths, (args.login or ["demo"])[0],
                                               argv or (), args.tcg, audit=bool(args.audit),
                                               audit_diff=bool(args.audit_diff),
                                               audit_compare=bool(args.audit_compare))
                except (OSError, RuntimeError, UnicodeError, EOFError, zipfile.BadZipFile, zlib.error):
                    parser.error("cannot run the offline review")
                except ValueError as error:
                    parser.error(str(error))
                print(text)
                return code
            if args.check:
                for name in PROVIDERS:
                    with ExitStack() as child:
                        _, _, guest = load(archive, rows, child, name)
                        access_details.inspect(guest, name)
                    print("Verified", name, "Linux 7.4.0, ninit, isolated identity probe")
                with ExitStack() as child:
                    _, selector = portable.memory(archive, choice.IMAGE, child)
                    choice.verify(selector, rows)
                print("Verified Nith selector, 4 reference exports, no authentication stack")
                with ExitStack() as child:
                    _, reviewer = portable.memory(archive, review.IMAGE, child)
                    review.verify(reviewer, rows)
                print("Verified read-only policy review and Rattle audit binary, no authentication stack")
                return
            if args.project:
                provider = choice.choose(archive, rows, args.project[0], args.tcg)
            fds, kernel, initrd = load(archive, rows, stack, provider)
        files = access_details.inspect(initrd, provider)
        if args.example:
            sys.stdout.buffer.write(choice.example(provider))
            return
        if args.plan:
            print(access_details.summary(files, provider))
            return
        if args.source:
            sys.stdout.buffer.write(files[b"etc/nixith/allow.nith"])
            return
        cmd = command(kernel, initrd, args.tcg)
        binary = shutil.which(cmd[0])
        check(binary, "set QEMU to qemu-system-x86_64")
        print("NixithOS Next  /  Access Lab r9  / ", provider, " / ", cmd[cmd.index("-accel") + 1], flush=True)
        for fd in fds:
            os.set_inheritable(fd, True)
        os.execv(binary, cmd)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error) as error:
        sys.exit(f"access-lab: {error}")
