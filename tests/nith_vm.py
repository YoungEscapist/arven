"""Compile guest.nith on the host. Boot the unmodified output under ninit in RAM."""
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile


repo = Path(__file__).resolve().parents[1]
env = os.environ
ninit = env.get("NINIT", repo / "build/ninit")
nith = env.get("NITH", repo / "build/nith")


def script(path, body):
    path.write_text("#!/bin/sh\nset -eu\n" + body)
    path.chmod(0o755)


def guest(root):
    plan = root / "run/units/.db/ninit"
    plan.parent.mkdir(parents=True)
    sp.run([nith, "compile", repo / "tests/guest.nith", plan], check=True)
    if env.get("ENGINE"):
        # verify.py writes dispatch and changes. Keep the guest image untouched.
        verified = root.parent / "verified"
        verified.mkdir()
        shutil.copyfile(plan / "plan", verified / "plan")
        sp.run([sys.executable, repo / "ninit/verify.py", env["ENGINE"],
                verified / "plan"], check=True)
        if (verified / "dispatch").read_bytes() != (plan / "dispatch").read_bytes():
            raise SystemExit("Nith dispatch differs from the Rattle table")
    sp.run([ninit, "--check", plan], check=True)

    for name in ("bin", "proc", "dev", "sys"):
        (root / name).mkdir()
    shutil.copy(env["BUSYBOX"], root / "bin/busybox")
    (root / "bin/sh").symlink_to("busybox")
    shutil.copy(ninit, root / "bin/ninit")
    for path in re.findall(r"/[^\s]+", sp.check_output(["ldd", ninit], text=True)):
        dst = root / path[1:]
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy(path, dst)

    script(root / "init", """
export PATH=/bin
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
exec /bin/ninit /final
""")
    script(root / "bin/probe", """
trap 'echo NITH-PROBE-FAILED; ninit poweroff' EXIT
test "$(busybox cat /proc/1/comm)" = ninit
test "$#" = 2
test "$1" = "one argument"
test "$2" = '$HOME'
state() {
    ninit status "$1" | busybox grep -q "State: $2$"
}
state boot started
state base started
state worker started
state dormant stopped

# Stopping a requirement stops base. Its weak dependent probe stays up.
ninit rescan
ninit stop worker
state base stopped
state worker stopped
state probe started
state boot started
ninit start base
state worker started
state base started
echo NITH-BOOT-OK
exec ninit poweroff
""")
    script(root / "final", """
test "$1" = 1
test ! -e /run/ninitctl
echo NITH-FINAL-OK
""")


def boot(tmp):
    root = tmp / "root"
    guest(root)
    initrd = tmp / "initrd"
    with initrd.open("wb") as target:
        names = "".join(f"{p.relative_to(root)}\n" for p in sorted(root.rglob("*")))
        sp.run(["cpio", "-o", "-H", "newc", "--owner=0:0"], cwd=root,
               stdout=target, input=names.encode(), check=True)

    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    print(f"Booting Nith guest with {accel}")
    cmd = [env.get("QEMU", "qemu-system-x86_64"), "-accel", accel, "-m", "512",
           "-smp", "2", "-nodefaults", "-no-reboot", "-display", "none",
           "-serial", "stdio", "-nic", "none", "-kernel", env["KERNEL"],
           "-initrd", initrd, "-append", "console=ttyS0 quiet panic=1 rdinit=/init"]
    try:
        log = sp.check_output(cmd, stdin=sp.DEVNULL, stderr=sp.STDOUT, timeout=45)
    except (sp.TimeoutExpired, sp.CalledProcessError) as error:
        print((error.output or b"").decode(errors="replace"))
        raise
    print(log.decode(errors="replace"))
    if (b"NITH-BOOT-OK" not in log or b"NITH-FINAL-OK" not in log
            or b"Kernel panic" in log or b"NITH-PROBE-FAILED" in log):
        raise SystemExit("Nith guest failed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        boot(Path(tmp))
