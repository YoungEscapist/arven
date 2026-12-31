"""Use an independent cgroup v2 hierarchy solely in a diskless guest."""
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
    source = root.parent / "isolation.nith"
    source.write_text(r'''
    target boot { requires = [driver] }
    service driver { exec = ["/bin/driver"] }
    service blocked {
        type = oneshot
        exec = ["/bin/busybox", "touch", "/run/unexpected"]
        cpu_percent = 50
    }
    service missing {
        exec = ["/bin/not-installed"]
        memory_max = 16MiB
    }
    service prepare {
        type = oneshot
        exec = ["/bin/probe", "up"]
        stop_exec = ["/bin/probe", "down"]
        uid = 45701 gid = 55112
        cwd = "/run/user" isolation = basic
        memory_max = 16MiB
    }
    service worker {
        exec = ["/bin/probe", "busy"]
        readiness = fd
        restart = on_failure restart_limit = 1 restart_delay = 20ms
        uid = 45701 gid = 55112
        cwd = "/run/user"
        isolation = private_net
        cpu_percent = 20 memory_max = 16MiB
    }
    service memory {
        type = oneshot
        exec = ["/bin/pressure"]
        uid = 45701 gid = 55112
        cwd = "/run/user"
        isolation = basic
        memory_max = 16MiB
    }
    ''')
    sp.run([nith, "compile", source, plan], check=True)
    sp.run([ninit, "--check", plan], check=True)

    # Touch enough anonymous memory to require real charging. Keep the parent
    # alive to witness a local OOM kill from the same leaf.
    code = r"""
    #include <stdlib.h>
    #include <signal.h>
    #include <sys/wait.h>
    #include <unistd.h>
    int main(void) {
        if (getuid() != 45701 || getgid() != 55112) return 1;
        pid_t child = fork();
        if (child < 0) return 2;
        if (child == 0) {
            const size_t total = 64 * 1024 * 1024;
            volatile unsigned char *p = malloc(total);
            if (!p) _exit(3);
            for (size_t i = 0; i < total; i += 4096) p[i] = 4;
            _exit(4);
        }
        int status = 0;
        if (waitpid(child, &status, 0) != child) return 5;
        return WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL ? 0 : 6;
    }
    """
    pressure = root.parent / "pressure"
    sp.run([*shlex.split(os.environ.get("CC", "cc")), "-Wall", "-Wextra", "-Werror",
            "-x", "c", "-", "-o", pressure], input=code, text=True, check=True)
    trusted_binary(root, pressure, "pressure")

    script(root / "init", r"""
export PATH=/bin
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
busybox mkdir -m 700 /run/user
busybox chown 45701:55112 /run/user
exec /bin/ninit /final
""")
    script(root / "bin/probe", r"""
test "$(pwd)" = /run/user
/bin/busybox awk '
    $1=="Uid:" {u=($2==45701)}
    $1=="Gid:" {g=($2==55112)}
    $1=="NoNewPrivs:" {p=($2==1)}
    END {exit !(u && g && p)}
' /proc/$$/status
/bin/busybox awk '$1=="Max" && $2=="core" && $3=="file" && $4=="size" && $5==0 && $6==0 {ok=1}
    END {exit !ok}' /proc/$$/limits
group=$(/bin/busybox awk -F: '$1=="0" {print $3}' /proc/$$/cgroup)
case "$group" in /ninit.*) ;; *) exit 1 ;; esac
if test "$1" != busy; then
    echo "$group" >> prepare
    exit 0
fi
test "$UNIT_SV_READY_FD" = 3
/bin/busybox sleep 60 &
child=$!
net=$(/bin/busybox readlink /proc/$$/ns/net)
echo "$$ $group $net $child" >> attempts
printf y >&3
exec 3>&-
while :; do :; done
""")
    script(root / "bin/driver", r"""
stage=mount
trap 'echo NITH-PROBE-FAILED "$stage"; ninit poweroff' EXIT
test "$(busybox cat /proc/1/comm)" = ninit
cg=/sys/fs/cgroup
if ninit start blocked; then exit 1; fi
test ! -e /run/unexpected
busybox mount -t cgroup2 none "$cg"
stage=collision
busybox mkdir "$cg/ninit.1"
if ninit start blocked; then exit 1; fi
test ! -e /run/unexpected
test -d "$cg/ninit.1"
busybox rmdir "$cg/ninit.1"
stage=exec
if ninit start missing; then exit 1; fi
test ! -d "$cg/ninit.2"
echo NITH-LIMIT-REFUSAL-OK
stage=oneshot
ninit start prepare
first=$(busybox cat /run/user/prepare)
test "$(busybox cat "$cg$first/memory.max")" = 16777216
ninit stop prepare
test "$(busybox cat /run/user/prepare)" = "$first
$first"
test ! -d "$cg$first"
stage=cpu
ninit start worker
read -r pid group net child < /run/user/attempts
check_worker() {
    test "$net" != "$(busybox readlink /proc/1/ns/net)"
    test "$(busybox cat "$cg$group/cpu.max")" = '20000 100000'
    test "$(busybox cat "$cg$group/memory.max")" = '16777216'
    busybox grep -qx "$pid" "$cg$group/cgroup.procs"
    busybox grep -qx "$child" "$cg$group/cgroup.procs"
}
check_worker
busybox sleep 1
busybox cat "$cg$group/cpu.stat"
busybox awk '$1=="nr_throttled" && $2>=2 {ok=1} END {exit !ok}' "$cg$group/cpu.stat"
echo NITH-CPU-THROTTLED-OK
stage=restart
old_group=$group
old_pid=$pid
old_child=$child
kill -KILL "$pid"
attempts=0
while test "$(busybox wc -l < /run/user/attempts)" -lt 2; do
    test "$attempts" -lt 150
    attempts=$((attempts + 1))
    busybox sleep 0.02
done
busybox tail -n 1 /run/user/attempts > /run/restarted
read -r pid group net child < /run/restarted
test "$old_pid" != "$pid"
test "$old_group" != "$group"
test ! -e "/proc/$old_child"
test ! -d "$cg$old_group"
check_worker
ninit stop worker
test ! -d "$cg$group"
test ! -e "/proc/$child"
echo NITH-GROUP-RESTART-OK
stage=memory
ninit start memory
set -- "$cg"/ninit.*
test "$#" = 1
test "$(busybox cat "$1/memory.max")" = 16777216
busybox cat "$1/memory.events"
busybox awk '$1=="oom_kill" && $2>=1 {ok=1} END {exit !ok}' "$1/memory.events"
ninit stop memory
test ! -d "$1"
echo NITH-MEMORY-OOM-OK
stage=shutdown
ninit start worker
exec ninit poweroff
""")
    script(root / "final", r"""
test "$1" = 1
test ! -e /run/ninitctl
for group in /sys/fs/cgroup/ninit.*; do test ! -d "$group"; done
echo NITH-FINAL-OK
""")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        boot(Path(tmp), guest, (b"NITH-LIMIT-REFUSAL-OK", b"NITH-CPU-THROTTLED-OK",
                                b"NITH-GROUP-RESTART-OK", b"NITH-MEMORY-OOM-OK",
                                b"NITH-FINAL-OK"))
