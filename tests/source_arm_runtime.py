"""Stage and run the offline ARM64 source-build guest."""

from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess as sp

from vm_access_pam import ROOT, sealed
import arm64
import arm64_programs
import arm64_runtime as runtime
import image


def setup(root: Path, executables: dict[str, Path], tools: Path) -> None:
    libraries = {Path(arm64_programs.INTERPRETER).name: tools / "lib" / Path(arm64_programs.INTERPRETER).name}
    pending = list(executables.values()) + list(libraries.values())
    for source in executables.values():
        arm64.arm_elf(source)
        if not source.stat().st_mode & 0o111:
            raise ValueError(f"expected executable ARM64 program: {source}")
        arm64_programs.check_binary(source, os.environ)

    while pending:
        source = pending.pop()
        arm64.arm_elf(source)
        for name in image.run("patchelf", "--print-needed", source).splitlines():
            if name not in arm64.libraries:
                raise ValueError(f"unexpected ARM64 guest dependency {name} in {source.name}")
            if name not in libraries:
                libraries[name] = tools / "lib" / name
                pending.append(libraries[name])

    libdir = root / "lib/nixith"
    libdir.mkdir(parents=True)
    for name, source in libraries.items():
        dest = libdir / name
        shutil.copy(source, dest)
        if image.run("patchelf", "--print-rpath", dest).strip():
            image.run("patchelf", "--remove-rpath", dest)
    for name, source in executables.items():
        shutil.copy(source, root / "bin" / name)


def run(work: Path, kernel: Path, initrd: Path) -> bytes:
    if not os.getuid() or not os.geteuid():
        raise ValueError("run the ARM64 source guest as a normal user")
    with ExitStack() as stack:
        fds = [sealed(source, stack) for source in (kernel, initrd)]
        kernel, archive = [Path(f"/proc/self/fd/{fd}") for fd in fds]
        runtime.kernel_check(kernel)
        runtime.initrd_check(archive)
        cmd = runtime.qemu(kernel, archive, executable=runtime.local_qemu(ROOT), software=True)
        cmd[cmd.index("-append") + 1] += " nixith.source-test=1"
        for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "stdio")):
            if cmd[cmd.index(option) + 1] != value:
                raise ValueError("expected an offline serial-only ARM64 guest")
        if set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-blockdev", "-netdev",
                                  "-hda", "-qmp", "-monitor", "-chardev", "-device"}):
            raise ValueError("unexpected device in ARM64 source guest")
        return sp.run(cmd, cwd=work, pass_fds=fds, stdin=sp.DEVNULL, stdout=sp.PIPE,
                      stderr=sp.STDOUT, timeout=100, check=True).stdout
