#!/usr/bin/env python3
"""Compare a standalone Source Builder with the reference output of the host tool."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

from source_builder_inputs import EXAMPLES, SYSTEMS, require, snapshot

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from arm64_runtime import local_qemu  # noqa: E402


def environment(directory, system):
    # Even inside a Nix checkout, expose no nix, host nit, compiler or source tree in PATH.
    tools = directory / "bin"
    tools.mkdir()
    dirname = shutil.which("dirname")
    if dirname:
        (tools / "dirname").symlink_to(dirname)  # local ARM emulator wrapper
    if system == SYSTEMS[0]:
        key, executable = "QEMU", os.environ.get("QEMU", "qemu-system-x86_64")
    else:
        key, executable = "QEMU_AARCH64", local_qemu(ROOT)
    path = shutil.which(executable)
    if path is None:
        raise ValueError(f"set {key} to the path of a system emulator")
    return {"HOME": str(directory), "TMPDIR": str(directory), "PATH": str(tools),
            key: str(Path(path).absolute())}


def exercise(args, folder, example, env):
    system = args.system
    name = example.removesuffix("-reuse")
    family = args.examples / system
    kit = family / (example + ".zip")
    lock = family / (name + ".lock")
    reference = args.results / system / name
    output = folder / ("result " + example)
    reuse = name != example
    via_file = reuse or name == "header"
    source = ["--kit", kit] if via_file else ["--example", example, "--system", system]
    verify = ["--example", example, "--system", system] if via_file else ["--kit", kit]
    guests = 2 * (int(name in ("array", "header")) + int(not reuse))
    prefix = [sys.executable, "-I", args.archive]
    cmd = [*prefix, "build", *source, "--require-build-lock", lock, output]
    if args.tcg:
        cmd.append("--tcg")
    proc = sp.run(cmd, env=env, stdin=sp.DEVNULL, capture_output=True, cwd=folder,
                  timeout=30 + 190 * guests)
    require(proc.returncode == 0, proc.stderr[-2500:].decode("ascii", "replace"))
    lines = proc.stderr.decode("ascii").splitlines()
    require(len(lines) == guests + int(reuse)
            and lines.count("Reusing verified xxd-include.nar") == int(reuse),
            f"unexpected guest count for {system}/{example}")
    attempts = [line for line in lines if line.startswith(system + "  ")]
    require(len(attempts) == guests, "unexpected builder progress")
    for first, last in zip(attempts[::2], attempts[1::2], strict=True):
        require(first.endswith("  guest 1/2") and last == first[:-3] + "2/2",
                "unpaired output")
    require(snapshot(output, permissions=False) == snapshot(reference, permissions=False),
            "produced bytes differ from host Source Kit")
    require(output.stat().st_mode & 0o777 == 0o700 and
            all(path.stat().st_mode & 0o777 == 0o400 for path in output.iterdir()),
            "unexpected publication modes")
    sp.run([*prefix, "check", *verify, "--results", output, "--require-build-lock", lock],
           env=env, cwd=folder, stdin=sp.DEVNULL, stdout=sp.DEVNULL, check=True, timeout=30)
    print(f"PASS {system}/{example}  {guests} guests  identical to host results", flush=True)
    return guests


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("archive", "examples", "results"):
        parser.add_argument(name, type=lambda s: Path(s).resolve(strict=True))
    parser.add_argument("--system", choices=SYSTEMS, default=SYSTEMS[0])
    parser.add_argument("--example", action="append", choices=EXAMPLES)
    parser.add_argument("--tcg", action="store_true")
    args = parser.parse_args()
    if not os.getuid() or not os.geteuid():
        parser.error("run as a normal user")
    names = args.example or EXAMPLES
    if len(set(names)) != len(names):
        parser.error("duplicate selection")
    with tempfile.TemporaryDirectory(prefix="nx-standalone-", dir="/tmp") as work:
        folder = Path(work)
        env = environment(folder, args.system)
        count = sum(exercise(args, folder, name, env) for name in names)
        require(set(os.listdir(work)) == {"bin", *("result " + name for name in names)},
                "unexpected temporary files")
        print(f"PASS {len(names)} kits, {count} disposable guest boots")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"vm-source-builder: {error}")
