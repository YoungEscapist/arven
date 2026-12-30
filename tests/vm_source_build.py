#!/usr/bin/env python3
"""Build a pinned Nixpkgs script in two disposable Linux 7.4.0 VMs and verify their NARs."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

from source_case import ARGS, BUILDER, Case, FILES, LAB, ROOT, TOOL, cli, digest, dump, field, require, tsv
from vm_access_pam import sealed
import image
import personal
import vm_runtime as runtime

EXPECTED = "sha256:0l5d475x3610g4bjggwhg15v4ypapgm411fc79x3ipkh37zq7zxg"
SIZE = 1176
KEYS = {
    "index.pub": "1gin4v7qc0kaybvdi8frpasbg0fixzv932791ibd5jkf6wwsjyhr",
    "recipe.pub": "15gj6ygdhfhg17jyr0x9bl8c07k5l86s1xlx85imac3pnrz24f9g",
}
PREFIX = "NIT-SOURCE "


def prepare(work, nit):
    """Match the signed plan against this one reviewed build, with no executable interpolation."""
    meta, inputs = work / "meta", work / "inputs"
    meta.mkdir()
    for name in FILES:
        raw = (LAB / name).read_bytes()
        if name in KEYS:
            require(digest(raw) == KEYS[name], "unexpected lab public key")
        (meta / name).write_bytes(raw)
    case = Case.load()
    case.inputs(inputs)
    plan = sp.check_output(cli(nit, meta, inputs), timeout=15)
    require(plan == case.plan(EXPECTED, SIZE), "expected exactly the reviewed xxd-include source plan")
    return case, plan


def populate(work, case, args):
    root = work / "root"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run", "work", "check", "input",
                   case.out.lstrip("/")):
        (root / folder).mkdir(parents=True)
    (root / "etc/nixith/output").write_text(case.out + "\n")
    (root / "etc/nixith/tool").write_text(str(TOOL) + "\n")
    shutil.copytree(work / "meta", root / "meta")
    tool = root / TOOL.relative_to("/")
    shutil.copytree(TOOL, tool, symlinks=True)
    require(dump(tool) == case.nar, "staged tool differs from the verified local NAR")
    for name, payload in (("build", case.builder), ("xxd", case.body)):
        file = root / "input" / name
        file.write_bytes(payload)
        file.chmod(0o444)
    for origin, target in ((LAB / "init", "init"), (LAB / "inspect", "bin/inspect"),
                           (ROOT / "boot/final", "bin/final")):
        shutil.copyfile(origin, root / target)
        (root / target).chmod(0o755)
    (root / "bin/busybox").symlink_to(BUILDER)
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    for origin, target in ((args.ninit, "bin/ninit"), (args.nit, "bin/nit")):
        image.trusted_program(root, origin, target, runtime="source")
    # Transitive DSOs must resolve through the guest RPATH, not their host RUNPATH.
    for lib in sorted((root / "lib/source").iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)
    system = (LAB / "services.nith.in").read_text()
    system = system.replace("@EXEC@", json.dumps([str(BUILDER), *ARGS]))
    system = system.replace("@ENV@", json.dumps([f"{k}={v}" for k, v in sorted(case.env.items())]))
    entry = work / "source.nith"
    entry.write_text(system)
    plan = root / "etc/nixith/services"
    image.run(args.nith, "compile", entry, plan)
    image.run(args.ninit, "--check", plan)
    require(not any(p.lstat().st_mode & 0o6000 for p in root.rglob("*")), "unexpected set-ID file")
    initrd = work / "source.cpio"
    image.cpio(root, initrd)
    return initrd


def payload(serial):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [line[len(PREFIX):] for line in lines if line.startswith(PREFIX)]
    if (len(markers) != 5 or markers[:3] != ["Linux 7.4.0 ninit", "builder uid=1000 gid=1000 nnp=1",
                                            "inspector uid=1001, xxd --include passed"]
            or not re.fullmatch(r"nar [0-9a-f]{%d}" % (SIZE * 2), markers[3])
            or markers[4] != "complete" or "NIXITH-SHUTDOWN" not in lines):
        for line in lines[-22:]:
            print("".join(c for c in line if c.isprintable())[:180], file=sys.stderr)
        raise ValueError("the RAM build did not complete successfully")
    return bytes.fromhex(markers[3][4:])


def run_guest(work, kernel, initrd, tcg, *, decode=payload):
    with ExitStack() as stack:
        fds = [sealed(source, stack) for source in (kernel, initrd)]
        kernel, archive = [Path(f"/proc/self/fd/{fd}") for fd in fds]
        require(runtime.kernel_version(kernel) == "7.4.0", "Linux 7.4.0 required")
        cmd = runtime.qemu(kernel, archive, software=tcg)
        cmd[cmd.index("-append") + 1] += " nixith.source-test=1"
        cmd += ["-smbios", "type=1,product=NixithSourceLab1"]
        require(all(cmd[cmd.index(option) + 1] == value for option, value in (
                    ("-nic", "none"), ("-display", "none"), ("-serial", "stdio")))
                and not set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-blockdev", "-netdev",
                                               "-hda", "-qmp", "-monitor", "-chardev", "-device"}),
                "only a diskless, offline serial guest is permitted")
        result = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT, pass_fds=fds,
                        cwd=work, timeout=100 if tcg else 35)
        require(not result.returncode, "emulator failed")
        return decode(result.stdout)


def verify(work, nit, case, result, number):
    inputs = work / f"result-{number}"
    inputs.mkdir()
    (inputs / (EXPECTED[7:] + ".nar")).write_bytes(result)
    reply = sp.check_output([*cli(nit, work / "meta", inputs), "--verify-output"], timeout=15)
    want = tsv([("verified-output", "xxd", case.out, EXPECTED, SIZE)])
    require(reply == want and field(result) == EXPECTED, "unexpected verified NAR")
    return reply


def destination(path):
    parent = path.parent.resolve(strict=True)
    require(not any(parent.is_relative_to(name) for name in ("/dev", "/sys", "/proc", "/nix"))
            and not os.path.lexists(path) and path.suffix == ".nar",
            "choose a new .nar file in a private build directory")
    return parent / path.name


def export(path, first, second):
    require(first == second and field(first) == EXPECTED and len(first) == SIZE,
            "refusing to export an unverified build")
    with tempfile.TemporaryDirectory(prefix=".nit-result-", dir=path.parent) as tmp:
        staged = Path(tmp) / "result.nar"
        with staged.open("xb") as stream:
            stream.write(first)
            stream.flush()
            os.fchmod(stream.fileno(), 0o400)
            os.fsync(stream.fileno())
        personal.publish(staged, path)


def exercise(args):
    target = destination(args.export) if args.export else None
    with tempfile.TemporaryDirectory(prefix="nit-source-") as directory:
        work = Path(directory)
        case, plan = prepare(work, args.nit)
        if args.plan:
            sys.stdout.buffer.write(plan)
            return
        print("PASS signed xxd-include plan, pinned tool NAR and two source inputs", flush=True)
        initrd = populate(work, case, args)
        first = None
        for number in (1, 2):
            result = run_guest(work, args.kernel, initrd, args.tcg)
            reply = verify(work, args.nit, case, result, number)
            print(f"PASS VM {number}, Linux 7.4.0, ninit, build uid=1000, inspect uid=1001, xxd --include",
                  flush=True)
            if first is None:
                first = result
            else:
                require(first == result, "independent builds returned different bytes")
        print(reply.decode().strip())
        print("PASS two clean builds are byte-identical, no changes to system or user profiles")
        if target:
            export(target, first, result)
            print(f"Verified NAR saved to {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true", help="authenticate and print the plan only")
    mode.add_argument("--export", type=Path, action=personal.Once, help="write the matching NAR to a new file")
    parser.add_argument("--nit", type=Path, default=image.nit_cli)
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--kernel", type=Path, default=image.kernel)
    parser.add_argument("--tcg", action="store_true")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run this lab as an ordinary user")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"nit source lab: {exc}")
