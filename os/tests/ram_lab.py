"""In-memory Linux 7.4.0 QEMU labs. Seal the exact inputs checked by the launcher."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp

import image
import vm_runtime as runtime

BUSYBOX = {
    "x86_64-linux": "f8155068994d1fd504e8bbdaa7fd4ad5eacc2b69fb52dd5ba5b2a3d8100214eb",
    "aarch64-linux": "5f44d4e681ea8c8a8c412ae26f881f5bfbcf96fa005ee02aa00c9e4870224357",
}
PRODUCTS = {"source": "NixithSourceLab1", "inspect": "NixithInspectLab1", "access": "NixithAccessLab1"}


def sealed(path, stack):
    fd = os.memfd_create("nixith-ram-lab", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    with path.open("rb") as src, os.fdopen(fd, "wb", closefd=False) as dst:
        info = os.fstat(src.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < 128 << 20:
            raise ValueError("invalid input to RAM guest")
        shutil.copyfileobj(src, dst)
    fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
    return fd


def arm_programs(root: Path, executables: dict[str, Path], tools: Path) -> None:
    import arm64
    import arm64_programs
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


def native_programs(root, programs):
    for name, origin in programs.items():
        image.trusted_program(root, origin, "bin/" + name, runtime="lab")
    # Transitive DSOs must resolve through the guest RPATH, not their host RUNPATH.
    for lib in sorted((root / "lib/lab").iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)


def launch(work, kernel, initrd, *, lab, arm=False, tcg=False, reboot=None, encrypted=False):
    if not os.getuid() or not os.geteuid():
        raise ValueError("use an ordinary build account")
    if encrypted and (lab != "access" or reboot is None):
        raise ValueError("only the access reboot fixture opens a test volume")
    if lab not in PRODUCTS or (arm and lab == "access"):
        raise ValueError("unsupported machine or lab")
    with ExitStack() as stack:
        fds = [sealed(source, stack) for source in (kernel, initrd)]
        kernel, archive = [Path(f"/proc/self/fd/{fd}") for fd in fds]
        if arm:
            import arm64_runtime as aarch64
            aarch64.kernel_check(kernel)
            aarch64.initrd_check(archive)
            cmd = aarch64.qemu(kernel, archive, executable=aarch64.local_qemu(image.source), software=True)
        else:
            if runtime.kernel_version(kernel) != "7.4.0":
                raise ValueError("expected Linux 7.4.0")
            cmd = runtime.qemu(kernel, archive, software=tcg)
            cmd += ["-smbios", "type=1,product=" + PRODUCTS[lab]]
        cmd[cmd.index("-append") + 1] += f" nixith.{lab}-test=1"
        for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "stdio")):
            if cmd.count(option) != 1 or cmd[cmd.index(option) + 1] != value:
                raise ValueError("expected an offline serial-only guest")
        if set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-blockdev", "-netdev",
                                  "-hda", "-qmp", "-monitor", "-chardev", "-device"}):
            raise ValueError("unexpected device in RAM guest")
        if reboot is not None:
            # Only the two disk labs can attach their own anonymous medium.
            # The label, filesystem, serial and allowed phases are disjoint.
            if arm or lab not in ("source", "access"):
                raise ValueError("unexpected storage request")
            import mixed_disk
            medium = mixed_disk.SOURCE if lab == "source" else mixed_disk.ACCESS
            if encrypted:
                medium = mixed_disk.ENCRYPTED
            mixed_disk.attach(cmd, fds, kernel, reboot, medium)
            if reboot[1] in medium.cuts:
                return mixed_disk.power_cut(cmd, work, fds, reboot[1], medium)
        return sp.run(cmd, cwd=work, pass_fds=fds, stdin=sp.DEVNULL, stdout=sp.PIPE,
                      stderr=sp.STDOUT, timeout=180 if "tcg" in cmd else 90, check=True).stdout
