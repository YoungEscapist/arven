#!/usr/bin/env python3
"""Exercise the same unprivileged inspector on two real guest identities."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "tests/access"
sys.path.insert(0, str(ROOT / "tools"))
import access_policy  # noqa: E402
import build_inputs  # noqa: E402
import image  # noqa: E402
import ram_lab  # noqa: E402

BUSYBOX = ram_lab.BUSYBOX
EXPECTED = [
    "root declined",
    "O_NOFOLLOW returned ELOOP",
    "uid=1000 exact argv and explicit deny",
    "uid=1000 diff-self own proposals, unchanged system plan",
    "uid=1000 preview-self list and exact argv, no other UID",
    "uid=1000 direct Nith matches compiled rules, ignores project files",
    "uid=1000 two Nith proposals and single-request comparison",
    "uid=1000 compiled doas-rs, sudo-rs and disabled examples",
    "uid=1000 generated and compiled the current account example",
    "uid=1001 simulated name cannot select uid=1000",
    "uid=1001 diff-self own proposals, unchanged system plan",
    "uid=1001 preview-self list and exact argv, no other UID",
    "uid=1001 direct Nith matches compiled rules, ignores project files",
    "uid=1001 two Nith proposals and single-request comparison",
    "uid=1001 compiled doas-rs, sudo-rs and disabled examples",
    "uid=1001 generated and compiled the current account example",
]


def prepare(work, args, arm, *, audit=False):
    if audit and arm:
        raise ValueError("the installed audit client uses the x86-64 Workstation runtime")
    root = work / "root"
    for folder in ("bin", "etc/nixith", "dev", "proc", "sys", "run"):
        (root / folder).mkdir(parents=True)
    for name in ("passwd", "group"):
        shutil.copyfile(ROOT / "configs/console/etc" / name, root / "etc" / name)
    passwd = root / "etc/passwd"
    with passwd.open("a") as out:
        out.write("alice:x:1001:1001:Alice:/home/alice:/bin/sh\n")
    with (root / "etc/group").open("a") as out:
        out.write("alice:x:1001:\n")
    policy = access_policy.compile_policy(ROOT / "configs/console/access.nith",
                                          args.nith, args.engine, passwd=passwd)
    if policy.provider != "doas-rs":
        raise ValueError("the identity lab requires a simulation policy")
    plan = root / "etc/nixith/access.plan"
    plan.write_bytes(policy.data)
    plan.chmod(0o444)
    (root / "etc/nixith/platform").write_text(args.system + "\n")
    folder = args.arm_access if arm else ROOT / "build"
    programs = {name: folder / name for name in ("doas-rs", "doas-rs-tests")}
    if arm:
        pin = json.loads((ROOT / "kernel/arm64-inputs.json").read_text())["arm-busybox"]
        tree = build_inputs.unpack("arm-busybox", pin, args.cache_nit, args.arm_inputs, False, work)
        busybox = build_inputs.component(tree, "bin/busybox")
        programs["ninit"] = args.arm_programs / "ninit"
        programs["nith"] = args.arm_programs / "nith"
        ram_lab.arm_programs(root, programs, args.arm_tools)
    else:
        busybox = args.busybox
        if audit:
            # Put the exact installed client and checker under their release paths.
            programs = {}
            from workstation_desktop import include
            image.trusted_program(root, args.engine, "libexec/nixith/access-rattle", runtime="access")
            include(root, folder / "doas-rs-system", "bin/doas-rs", "access")
        programs["ninit"] = args.ninit
        programs["nith"] = args.nith
        ram_lab.native_programs(root, programs)
    if not busybox or image.sha(busybox) != BUSYBOX[args.system]:
        raise ValueError("expected the pinned static BusyBox for this platform")
    script = "check-changes" if audit else "check-inspector"
    for source, dest in ((busybox, "bin/busybox"), (LAB / "inspect-init", "init"),
                         (LAB / script, "bin/check-inspector"), (ROOT / "boot/final", "bin/final")):
        shutil.copyfile(source, root / dest)
        (root / dest).chmod(0o755)
    (root / "bin/sh").symlink_to("busybox")
    (root / "bin/ninitctl").symlink_to("ninit")
    services = root / "etc/nixith/services"
    image.run(args.nith, "compile", LAB / "inspect.nith", services)
    image.run(args.ninit, "--check", services)
    if any(entry.lstat().st_mode & 0o6000 for entry in root.rglob("*")):
        raise ValueError("unexpected set-ID file")
    return root


def stage(work, args, arm):
    root = prepare(work, args, arm)
    initrd = work / "inspect.cpio"
    image.cpio(root, initrd)
    return initrd


def exercise(args):
    with tempfile.TemporaryDirectory(prefix="access-uid-") as directory:
        work = Path(directory)
        arm = args.system == "aarch64-linux"
        kernel = args.kernel or (args.arm_tools / "kernel/Image" if arm else image.kernel)
        output = ram_lab.launch(work, kernel, stage(work, args, arm), lab="inspect", arm=arm, tcg=args.tcg)
        lines = output.decode("utf-8", "replace").splitlines()
        markers = [line.removeprefix("NX-INSPECT ") for line in lines if line.startswith("NX-INSPECT ")]
        if markers != EXPECTED or "NIXITH-SHUTDOWN" not in lines or any(
                line.startswith("ninit: ") and line.endswith(" failed") for line in lines):
            for line in lines[-22:]:
                print("".join(c for c in line if c.isprintable())[:180], file=sys.stderr)
            raise ValueError("incomplete inspector test")
        for marker in markers:
            print("PASS", args.system, marker)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--system", choices=BUSYBOX, default="x86_64-linux")
    parser.add_argument("--ninit", type=Path, default=ROOT / "build/user-bin/ninit")
    parser.add_argument("--nith", type=Path, default=ROOT / "build/nith-host")
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    parser.add_argument("--busybox", type=Path, default=os.environ.get("BUSYBOX"))
    parser.add_argument("--arm-access", type=Path, default=ROOT / "build/arm-access")
    parser.add_argument("--arm-programs", type=Path, default=ROOT / "build/arm-source-nit")
    parser.add_argument("--arm-inputs", type=Path, default=ROOT / "build/arm-inputs")
    parser.add_argument("--arm-tools", type=Path, default=ROOT / "build/arm-toolchain")
    parser.add_argument("--cache-nit", type=Path, default=image.nit / "target/native-cache/release/nit")
    parser.add_argument("--kernel", type=Path)
    parser.add_argument("--tcg", action="store_true")
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    os.umask(0o022)
    try:
        exercise(options)
    except (OSError, ValueError, sp.SubprocessError) as exc:
        sys.exit(f"inspector: {exc}")
