"""Verify UID, GID, groups, environment, cwd and failure handling under PID 1."""
import os
from pathlib import Path
import shlex
import subprocess as sp
import tempfile
from nith_vm import base, boot, ninit, nith, script, trusted_binary


def guest(root):
    base(root)
    plan = root / "run/units/.db/ninit"
    plan.parent.mkdir(parents=True)
    source = root.parent / "credentials.nith"
    source.write_text(r'''
    target boot { requires = [driver] }
    service driver {
        exec = ["/bin/driver"]
        wants = [prepare, worker, denied]
    }
    service prepare {
        type = oneshot
        exec = ["/bin/probe", "started"]
        stop_exec = ["/bin/probe", "stopped"]
        uid = 45701 gid = 55112 groups = [43211, 43121]
        env = ["NAME=two words", "EMPTY=", "OTHER=one=two"]
        cwd = "/run/service-home"
    }
    service worker {
        exec = ["/bin/probe", "worker"]
        readiness = fd
        uid = 45701 gid = 55112
        cwd = "/run/service-home"
        restart = on_failure
        restart_delay = 10ms
    }
    service denied {
        type = oneshot
        exec = ["/bin/busybox", "touch", "/run/service-home/unexpected"]
        uid = 45701 gid = 55112
        cwd = "/private"
    }
    ''')
    sp.run([nith, "compile", source, plan], check=True)
    sp.run([ninit, "--check", plan], check=True)

    # Deliberately give PID 1 a supplementary group. It must not be inherited
    # by any job that requests an identity, even with no 'groups' setting.
    starter = root.parent / "starter"
    code = """
    #include <grp.h>
    #include <unistd.h>
    int main(void) {
        gid_t groups[] = {31234};
        if (setgroups(1, groups) < 0) return 1;
        execl("/bin/ninit", "ninit", "/final", (char *)0);
        return 2;
    }
    """
    sp.run([*shlex.split(os.environ.get("CC", "cc")), "-x", "c", "-", "-o", starter],
           input=code, text=True, check=True)
    trusted_binary(root, starter, "starter")
    script(root / "init", r"""
export PATH=/bin MANAGER_ONLY=must-not-be-inherited
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
busybox mkdir -m 700 /private /run/service-home
busybox chown 45701:55112 /run/service-home
exec /bin/starter
""")
    script(root / "bin/probe", r"""
test "$(pwd)" = /run/service-home
/bin/busybox awk -v mode="$1" '
    $1=="Uid:" {u=($2==45701 && $3==45701 && $4==45701 && $5==45701)}
    $1=="Gid:" {g=($2==55112 && $3==55112 && $4==55112 && $5==55112)}
    $1=="Groups:" {s=(mode=="worker" ? NF==1 : (NF==3 && $2==43121 && $3==43211))}
    $1=="CapEff:" {c=($2=="0000000000000000")}
    $1=="NoNewPrivs:" {p=($2==1)}
    END {exit !(u && g && s && c && p)}
' /proc/$$/status
# /proc exposes the initial environment before the shell added any defaults.
initial=$(/bin/busybox tr '\0' '\n' < /proc/$$/environ)
if test "$1" = worker; then
    test "$initial" = UNIT_SV_READY_FD=3
    echo "$$" > worker
    printf y >&3
    exec 3>&-
    exec /bin/busybox sleep 60
fi
test "$initial" = 'EMPTY=
NAME=two words
OTHER=one=two'
echo "$1" >> history
""")
    script(root / "bin/driver", r"""
trap 'echo NITH-PROBE-FAILED; ninit poweroff' EXIT
test "$(busybox cat /proc/1/comm)" = ninit
test "$MANAGER_ONLY" = must-not-be-inherited
busybox awk '$1=="Groups:" && $2==31234 {ok=1} END {exit !ok}' /proc/1/status
state() { ninit status "$1" | busybox grep -q "State: $2$"; }
state prepare started
state worker started
state denied stopped
ninit status denied | busybox grep -q 'Stopped because: failed'
test ! -e /run/service-home/unexpected
test "$(busybox cat /run/service-home/history)" = started
pid=$(busybox cat /run/service-home/worker)
busybox awk '$1=="Uid:" && $2==45701 {ok=1} END {exit !ok}' /proc/"$pid"/status
echo NITH-CREDENTIALS-OK
ninit stop prepare
test "$(busybox cat /run/service-home/history)" = 'started
stopped'
echo NITH-STOP-CREDENTIALS-OK
exec ninit poweroff
""")
    script(root / "final", r"""
test "$1" = 1
test ! -e /run/ninitctl
echo NITH-FINAL-OK
""")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        boot(Path(tmp), guest, (b"NITH-CREDENTIALS-OK", b"NITH-STOP-CREDENTIALS-OK",
                                b"NITH-FINAL-OK"))
