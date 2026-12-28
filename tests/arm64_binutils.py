#!/usr/bin/env python3
"""Exercise the cross binutils with only the SDK and a static host shell mounted."""
import argparse
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools"))
import arm64_programs as programs  # noqa: E402

# The cross tools run on the host. The generated AArch64 code is only inspected.
probe = r"""
test ! -e /nix
test ! -e /usr
test ! -e /lib
prefix=$1
shift
for binary in "$@"; do
    version=$("$binary" --version)
    test -n "$version"
    printf '%s %s\n' "$binary" "$version"
done
printf '%s\n' '.text' '.global answer' '.type answer, %function' \
    'answer:' 'mov w0, #42' 'ret' '.size answer, .-answer' > answer.s
"$prefix"as -o answer.o answer.s
"$prefix"ld -static -e answer -o answer.elf answer.o
"$prefix"readelf -h answer.elf
"$prefix"objdump -d answer.elf
"""


def check(tools):
    tools = tools.resolve(strict=True)
    busybox = Path(os.environ["BUSYBOX"]).resolve(strict=True)
    kind = sp.check_output(["file", "-b", busybox], text=True, env={"PATH": os.environ["PATH"], "LC_ALL": "C"})
    if "x86-64" not in kind or "statically linked" not in kind:
        raise ValueError("BUSYBOX must be a static x86-64 host shell")
    prefix = programs.TARGET + "-"
    binutils = tools / "binutils"
    libraries = tools / "host-lib"
    if not libraries.is_dir() or not binutils.is_dir():
        raise ValueError("expected binutils and host-lib in the standalone toolchain")
    with tempfile.TemporaryDirectory(prefix="arm64-wrappers-") as tmp:
        scripts = Path(tmp).resolve()
        commands = []
        for binary in sorted((binutils / "bin").glob(prefix + "*")):
            output = scripts / binary.name
            programs.cross_wrapper(tools, binary, output)
            commands.append(output)
        if not all(scripts / (prefix + name) in commands for name in ("as", "ld", "readelf", "objdump")):
            raise ValueError("missing cross binutils")
        cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv", "--new-session",
               "--setenv", "LC_ALL", "C", "--setenv", "PATH", "/bin", "--setenv", "TMPDIR", "/work",
               "--ro-bind", binutils, binutils, "--ro-bind", libraries, libraries,
               "--ro-bind", scripts, scripts, "--ro-bind", busybox, "/bin/sh",
               "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/work", "--chdir", "/work",
               "--", "/bin/sh", "-eu", "-c", probe, "arm64-binutils", scripts / prefix, *commands]
        result = sp.run(cmd, text=True, stdout=sp.PIPE, timeout=60)
        if result.returncode:
            sys.stderr.write(result.stdout)
            result.check_returncode()
        for path in commands:
            version = next((line for line in result.stdout.splitlines() if line.startswith(str(path) + " ")), "")
            if not version:
                raise ValueError(f"missing version for {path.name}")
            print(version.removeprefix(str(scripts) + "/"))
        for expected in (r"Type:\s+EXEC\b", r"Machine:\s+AArch64\b", r"<answer>:",
                         r"\b52800540\s+mov\s+w0,", r"\bd65f03c0\s+ret\b"):
            if not re.search(expected, result.stdout):
                raise ValueError(f"expected {expected!r} in {result.stdout[-1400:]}")
        print(f"{len(commands)} tools isolated without /nix. Assembled and linked an AArch64 function.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain", type=Path, required=True)
    options = parser.parse_args()
    if not os.getuid() or not os.geteuid() or not os.environ.get("BUSYBOX"):
        parser.error("run as a regular user with BUSYBOX set to a static x86-64 executable")
    try:
        check(options.toolchain)
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"arm64-binutils: {error}")
