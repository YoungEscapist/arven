"""Install cached ripgrep into a diskless guest, exercise offline switching and rollback."""
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile


source = Path(os.environ.get("SOURCE", Path(__file__).resolve().parents[1]))
nit = Path(os.environ.get("NIT", source / "target/release/nit"))
env = os.environ
guest_gc = env.get("NIT_GUEST_GC") == "1"
runtime = Path("lib/nit-runtime")


def add_runtime(root):
    """Only run ldd on our own trusted build. Never inspect a package that way."""
    shutil.copy(nit, root / "bin/nit")
    result = sp.run(["ldd", nit], text=True, stdout=sp.PIPE, stderr=sp.STDOUT,
                    env={**env, "LC_ALL": "C"}, timeout=15)
    if "not a dynamic executable" in result.stdout or "statically linked" in result.stdout:
        return "/bin/nit"
    if result.returncode or "not found" in result.stdout:
        raise RuntimeError(f"cannot resolve nit dependencies\n{result.stdout}")

    loader = None
    (root / runtime).mkdir(parents=True)
    for line in result.stdout.splitlines():
        # NixOS can print an absolute interpreter path on both sides of =>.
        entry = line.strip().split(" (0x", 1)[0].split(" => ")
        if entry[0].startswith("linux-vdso."):
            continue
        path = Path(entry[-1])
        name = Path(entry[0]).name
        if not path.is_absolute() or not path.is_file() or name in ("", ".", ".."):
            raise RuntimeError(f"unexpected ldd line: {line}")
        target = root / runtime / name
        if target.exists():
            raise RuntimeError(f"duplicate runtime library: {name}")
        shutil.copy(path, target)
        if name == "ld-linux-x86-64.so.2":
            loader = name
    if not loader:
        raise RuntimeError("expected the x86-64 glibc interpreter")
    return f"/{runtime}/{loader} --inhibit-cache --library-path /{runtime} /bin/nit"


INIT = r"""#!/bin/sh
set -eu
export PATH=/bin
stage=bootstrap
trap 'echo NIT-GUEST-FAIL "$stage"; busybox poweroff -f' EXIT
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
test ! -e /nix
test ! -e /staged
test ! -e /sys/class/net/eth0
for bin in nix nix-store nix-daemon rg; do
    if command -v "$bin"; then exit 1; fi
done
nit() { @NIT@ "$@"; }
stage=closure
nit closure --lock /demo/ripgrep.tsv --metadata /metadata \
    --index /demo/small.tsv --key /demo/demo.pub --signature /demo/demo.sig \
    --system x86_64-linux ripgrep > /tmp/closure
test -s /tmp/closure
echo NIT-GUEST-READY
install_rg() {
    nit install --root /staged --archives /archives --metadata /metadata \
        --index /demo/small.tsv --key /demo/demo.pub --signature /demo/demo.sig \
        --system x86_64-linux --lock /demo/ripgrep.tsv ripgrep
}
# Change only the guest's private copy, preserving the archive length.
stage=damaged-archive
archive=$(busybox awk -F '\t' '$1 ~ /-ripgrep-/ {print $5}' /tmp/closure)
test -n "$archive"
archive="/archives/$archive"
busybox cp "$archive" /tmp/original
printf '\000' | busybox dd of="$archive" bs=1 conv=notrunc 2>/dev/null
before=$(busybox ls -a / /tmp)
if install_rg; then
    echo "Damaged archive was accepted"
    exit 1
fi
test ! -e /staged
test ! -L /staged
test "$(busybox ls -a / /tmp)" = "$before"
stage=clean-install
busybox mv /tmp/original "$archive"
install_rg
echo NIT-DAMAGED-REJECTED
test ! -e /nix
while read -r path rest; do
    test -e "/staged$path"
done < /tmp/closure
stage=check-package
test -L /staged/profile/bin/rg
expected=$(busybox awk -F '\t' '$1 == "ripgrep" { print $2 }' /demo/ripgrep.tsv)
test -n "$expected"
version=$(busybox chroot /staged /profile/bin/rg --version)
echo "$version"
test "$(echo "$version" | busybox head -n 1)" = "ripgrep $expected"
printf 'hello\nnit-offline\nend\n' > /staged/sample
probe() {
    result=$(busybox chroot /staged /profile/bin/rg --no-config -n -F nit-offline /sample)
    test "$result" = '2:nit-offline'
}
probe
echo NIT-INSTALL-OK
stage=offline
busybox rm -r /archives /metadata /demo
test ! -e /archives
probe
echo NIT-OFFLINE-OK
stage=blocked-profile-switch
test "$(busybox readlink /staged/profile)" = profiles/1
echo occupied > /staged/.nit-switch
if nit remove --root /staged ripgrep; then exit 1; fi
test "$(busybox cat /staged/.nit-switch)" = occupied
test "$(busybox readlink /staged/profile)" = profiles/1
test ! -e /staged/profiles/2
probe
busybox rm /staged/.nit-switch
stage=remove
nit remove --root /staged ripgrep
test "$(busybox readlink /staged/profile)" = profiles/2
test ! -L /staged/profile/bin/rg
test ! -s /staged/profile/paths
test -L /staged/profiles/1/bin/rg
nit generations --root /staged > /tmp/gens
busybox awk -F '\t' '$1==1 && $3=="inactive" && $4=="ripgrep" {a=1}
    $1==2 && $2==1 && $3=="active" && $4=="" {b=1}
    END {exit !(a && b && NR==2)}' /tmp/gens
stage=rollback
nit rollback --root /staged
probe
nit switch --root /staged 2
test ! -L /staged/profile/bin/rg
nit rollback --root /staged
probe
echo NIT-PROFILES-OK
@GUEST_GC@
trap - EXIT
busybox poweroff -f
"""


def build(root):
    for name in ("bin", "dev", "proc", "sys", "tmp", "demo", "metadata", "archives/nar"):
        (root / name).mkdir(parents=True)
    shutil.copy(env["BUSYBOX"], root / "bin/busybox")
    (root / "bin/sh").symlink_to("busybox")
    launch = add_runtime(root)
    fixtures = source / "tests/fixtures"
    shutil.copyfile(source / "catalog/small.tsv", root / "demo/small.tsv")
    for name in ("demo.pub", "demo.sig"):
        shutil.copyfile(fixtures / name, root / "demo" / name)
    shutil.copyfile(env["LOCK"], root / "demo/ripgrep.tsv")
    infos = sorted((fixtures / "ripgrep").glob("*.narinfo"))
    if not infos:
        raise RuntimeError("missing ripgrep narinfo fixtures")
    for info in infos:
        if not re.fullmatch(r"[a-z0-9]{32}\.narinfo", info.name):
            raise RuntimeError(f"invalid metadata filename: {info}")
        shutil.copyfile(info, root / "metadata" / info.name)
        urls = re.findall(r"^URL: (nar/[a-z0-9]{52}\.nar\.zst)$", info.read_text(), re.M)
        if len(urls) != 1:
            raise RuntimeError(f"expected one local zstd archive for {info}")
        archive = Path(env["ARCHIVES"]) / urls[0]
        if not archive.is_file() or archive.is_symlink():
            raise RuntimeError(f"missing regular archive: {archive}")
        shutil.copyfile(archive, root / "archives" / urls[0])
    init = root / "init"
    checks = (source / "tests/guest-gc.sh").read_text() if guest_gc else ""
    init.write_text(INIT.replace("@NIT@", launch).replace("@GUEST_GC@", checks))
    init.chmod(0o755)


def boot(tmp):
    root, initrd = tmp / "root", tmp / "initrd"
    build(root)
    with initrd.open("wb") as target:
        names = b"".join(os.fsencode(p.relative_to(root)) + b"\0"
                         for p in sorted(root.rglob("*")))
        sp.run(["cpio", "--null", "-o", "-H", "newc", "--owner=0:0"], cwd=root,
               input=names, stdout=target, check=True, timeout=30)
    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    print(f"Booting nit on {accel} without disks or network")
    cmd = [env.get("QEMU", "qemu-system-x86_64"), "-accel", accel, "-m", "768",
           "-smp", "2", "-nodefaults", "-no-user-config", "-no-reboot", "-display",
           "none", "-serial", "stdio", "-nic", "none", "-kernel", env["KERNEL"],
           "-initrd", initrd, "-append", "console=ttyS0 quiet panic=1 rdinit=/init"]
    if guest_gc:
        cmd[-1] += " nit.guest_gc=1"
        cmd.extend(["-smbios", "type=1,product=Nit-GC-Guest"])
    try:
        log = sp.check_output(cmd, stdin=sp.DEVNULL, stderr=sp.STDOUT, timeout=120)
    except (sp.TimeoutExpired, sp.CalledProcessError) as error:
        print((error.output or b"").decode(errors="replace"))
        raise
    print(log.decode(errors="replace"))
    markers = (b"NIT-GUEST-READY", b"NIT-DAMAGED-REJECTED",
               b"NIT-INSTALL-OK", b"NIT-OFFLINE-OK", b"NIT-PROFILES-OK")
    if guest_gc:
        markers += (b"NIT-GC-GENERATION-OK", b"NIT-GC-BOUNDARIES-OK", b"NIT-GC-LIVE-OK",
                    b"NIT-GC-FD-OK", b"NIT-GC-FINAL-OK")
    if (any(m not in log.splitlines() for m in markers)
            or b"Kernel panic" in log or b"NIT-GUEST-FAIL" in log):
        raise SystemExit("nit guest failed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        boot(Path(work))
