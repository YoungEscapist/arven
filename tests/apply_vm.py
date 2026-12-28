"""Real PID 1, an interrupted transition and a failed required job in RAM."""
from pathlib import Path
import tempfile
from nith_vm import base, boot, nith, repo, script, trusted_binary


def guest(root):
    base(root)
    trusted_binary(root, nith, "nith")
    trusted_binary(root, repo / "build/nith-interrupt", "nith-interrupt")
    a = """
    service driver { exec = ["/bin/driver"] }
    service worker { exec = ["/bin/busybox", "sleep", "180"] }
    target boot { requires = [driver, worker] }
    """
    b = a.replace('"180"]', '"181"] restart = on_failure')
    broken = a.replace("driver, worker", "driver, worker, prepare") + """
    service prepare { type = oneshot exec = ["/bin/prepare"] }
    """
    for file, text in [("a", a), ("b", b), ("bad", broken)]:
        (root / f"{file}.nith").write_text(text)
    script(root / "init", """
export PATH=/bin
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
nith init-state /a.nith /run/nith
exec /bin/ninit --sandbox-manager /run/nith /final
""")
    script(root / "bin/prepare", """
echo mark >> /run/effects
exit 7
""")
    script(root / "bin/driver", r"""
stage=boot
ctl() { /bin/ninit -p /run/nith/ctl "$@"; }
trap 'echo NITH-PROBE-FAILED "$stage"; ctl poweroff' EXIT
test "$(busybox cat /proc/1/comm)" = ninit
generation() { test "$(busybox readlink /run/nith/current)" = "generations/$1"; }
pid() { ctl snapshot | busybox awk -v s="$1" '$1==s {print $3}'; }
stable() {
    test "$(pid driver)" = "$$"
    test "$(pid worker)" -gt 1
    ctl status boot | busybox grep -q 'State: started$'
    test ! -f /run/nith/transaction
    test "$(nith plan --socket /run/nith/ctl "$1" | busybox wc -l)" -eq 1
}
stable /a.nith
generation 1
stage=crash
rv=0
NITH_INTERRUPT=after:3 nith-interrupt apply --state /run/nith /b.nith || rv=$?
test "$rv" = 86
generation 2
test -s /run/nith/transaction
nith recover --state /run/nith
generation 1
stable /a.nith
echo NITH-RECOVER-OK
stage=switch
nith apply --state /run/nith /b.nith
generation 3
stable /b.nith
previous=$(pid worker)
nith apply --state /run/nith /b.nith
test "$(pid worker)" = "$previous"
ctl stop worker
nith apply --state /run/nith /b.nith
stable /b.nith
test "$(pid worker)" != "$previous"
stage=failed-service
if nith apply --state /run/nith /bad.nith 2>/run/reason; then exit 1; fi
busybox cat /run/reason
busybox grep -q 'external effects' /run/reason
test "$(busybox cat /run/effects)" = mark
generation 3
stable /b.nith
echo NITH-RESTORE-OK
stage=rollback
nith rollback --state /run/nith
generation 1
stable /a.nith
echo NITH-ROLLBACK-OK
trap - EXIT
exec /bin/ninit -p /run/nith/ctl poweroff
""")
    script(root / "final", """
test "$1" = 1
test ! -e /run/nith/ctl
echo NITH-FINAL-OK
""")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        boot(Path(tmp), guest, (b"NITH-RECOVER-OK", b"NITH-RESTORE-OK",
                                b"NITH-ROLLBACK-OK", b"NITH-FINAL-OK"))
