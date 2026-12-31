#!/usr/bin/env python3
"""Exercise Source Lab's Nith compiler, immutable project choices and plan failures."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile

from boot import Serial  # noqa: F401
import source_console as app
from vm_universal import require

PRIVATE = b"private-example-2511"


def exercise(archive, fixtures, work, tcg):
    cmd = [sys.executable, "-I", archive]
    env = {"HOME": str(work), "TMPDIR": str(work), "PATH": str(work), "LC_ALL": "C"}
    emulator = shutil.which(os.environ.get("QEMU", "qemu-system-x86_64"))
    require(emulator, "set QEMU to the local emulator")

    def cli(*args, fail=None, vm=False):
        extra = ["--tcg"] if vm and tcg else []
        local = {**env, "QEMU": str(Path(emulator).absolute())} if vm else env
        run = sp.run([*cmd, *args, *extra], cwd=work, env=local, timeout=120,
                     stdin=sp.DEVNULL, capture_output=True)
        require(PRIVATE not in run.stdout + run.stderr and b"Traceback" not in run.stderr, "data leak or traceback")
        if fail is None:
            require(run.returncode == 0 and not run.stderr, (args, run.stderr[:200]))
        else:
            require(run.returncode > 0 and not run.stdout and fail in run.stderr,
                    (args, run.returncode, run.stderr[:200]))
        return run.stdout

    with zipfile.ZipFile(archive) as source:
        rows, choices, locks = app.validate(source)
        for key, project in choices.items():
            system, kind, flag = key
            name = app.trial.NAMES[kind, flag]
            original = fixtures / system / name
            request = cli("--print-options", flag, "--example", kind, "--system", system)
            require(request == (original / "options.nith").read_bytes(), "wrong template")
            path = work / (system + "-" + name + ".nxsrc")
            path.write_bytes(project)
            require(cli("--try", path, "--print-build-lock") == locks[key], "wrong saved-project lock")
            plan = cli("--try", path, "--plan", "--require-build-lock", original / "build.lock")
            steps = app.results.NODES[kind, flag]
            require(f"{len(steps)*2} disposable build VMs".encode() in plan
                    and all(app.results.NAMES[n].encode() in plan for n in steps), "wrong plan")
            cached = cli("--try", path, "--plan", "--reuse-from", original)
            require(b"0 disposable build VMs" in cached and cached.count(b"\nreuse ") == len(steps),
                    "wrong full reuse plan")
            for sample in ("include", "header", "array"):
                if sample == name or name == "hex":
                    continue
                other = fixtures / system / sample
                partial = cli("--try", path, "--plan", "--reuse-from", other)
                count = 2 * (len(steps) - 1)
                require(f"{count} disposable build VMs".encode() in partial
                        and b"reuse   xxd-include.nar" in partial, "wrong partial reuse plan")
        print("PASS eight templates, lock identities, eight complete and twelve shared dependency plans")

    base = fixtures / app.X86
    array = work / "x86_64-linux-array.nxsrc"
    default = cli("--print-options", "on")
    require(default == (fixtures / ("aarch64-linux" if os.uname().machine == "aarch64" else app.X86)
                        / "array/options.nith").read_bytes(), "wrong native default")
    example = (base / "array/options.nith").read_bytes()
    options = work / "choice.nith"
    options.write_bytes(b"# " + PRIVATE + b"\n" + example)
    require(cli("--try", options, "--print-build-lock", vm=True) == (base / "array/build.lock").read_bytes(),
            "Nith selection did not match saved lock")
    cli("--try", options, "--require-build-lock", base / "header/build.lock",
        "--save-results", "never", vm=True, fail=b"build lock mismatch")
    cli("--try", options, "--system", app.arm.TARGET, "--plan", vm=True, fail=b"different architecture")
    for data in (b"not Nith", example + b'\nimport "extra.nith"\n', example.replace(b"c_array", b"unknown"),
                 example.replace(b"xxd-render", b"other"), example.replace(b"x86_64-linux", b"invalid-linux"),
                 example.replace(b"true", b"off"), example + example):
        options.write_bytes(b"# " + PRIVATE + b"\n" + data)
        cli("--try", options, "--plan", vm=True, fail=b"unsupported Nith choice")
    print("PASS Nith comments, invalid options, cross-platform mismatch and required lock before building")

    for bad in (b"", b"\0", b"x" * 65537):
        options.write_bytes(bad)
        cli("--try", options, "--plan", fail=b"nixith-source:")
    options.unlink()
    os.mkfifo(work / "pipe")
    (work / "link").symlink_to(array)
    for name in ("pipe", "link", "missing", "."):
        cli("--try", name, "--plan", fail=b"expected a single regular")
    (work / "wrong.nxsrc").write_bytes(array.read_bytes() + b"#" + PRIVATE)
    cli("--try", "wrong.nxsrc", "--plan", fail=b"exact Source Lab project")
    cli("--try", array, "--require-build-lock", base / "hex/build.lock", fail=b"build lock mismatch")
    cli("--try", array, "--reuse-from", fixtures / app.arm.TARGET / "array", fail=b"different architecture")
    cli("--try", array, "--reuse-from", base / "hex", fail=b"no verified output")
    cli("--try", array, "--save-results", "link", fail=b"new results directory")
    cli("--try", array, "--save", "never", "--save-results", "never", fail=b"separate paths")
    edited = work / "damaged"
    shutil.copytree(base / "header", edited)
    nar = edited / "xxd-include.nar"
    nar.chmod(0o600)
    raw = nar.read_bytes()
    nar.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
    cli("--try", array, "--reuse-from", edited, "--save-results", "never", fail=b"checksum mismatch")
    require(not (work / "never").exists(), "failure left an output")
    for args in (("--plan",), ("--try", array, "--check"), ("--try", array, "--load", array),
                 ("--try", array, "--results", "unused"), ("--save-results", "unused"),
                 ("--try", array, "--plan", "--save", "unused"), ("--try", array, "--try", array),
                 ("--try", array, "--print-options", "off"), ("--print-options", "off", "--tcg"),
                 ("--try", array, "--print-build-lock", "--save-results", "unused")):
        cli(*args, fail=b"usage:")
    require(not (work / "unused").exists(), "conflicting flags created an output")
    print("PASS untrusted files, wrong locks, changed dependency, incompatible reuse, no partial output")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("archive", type=Path)
    parser.add_argument("results", type=Path)
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    with tempfile.TemporaryDirectory(prefix="try-cases-") as directory:
        exercise(args.archive.resolve(strict=True), args.results.resolve(strict=True), Path(directory), args.tcg)
