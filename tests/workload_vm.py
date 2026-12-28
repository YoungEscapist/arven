"""Check CPU weights, cgroup permissions and graph changes in a diskless guest."""
import os
from pathlib import Path
import shlex
import subprocess as sp
import tempfile
from nith_vm import base, boot, ninit, nith, script, trusted_binary


probe = r"""
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <stdio.h>
#include <string.h>
#include <sys/resource.h>
#include <unistd.h>

static int weight(const char *path) {
    FILE *f = fopen(path, "r");
    int n = 0;
    assert(f && fscanf(f, "%d", &n) == 1);
    fclose(f);
    return n;
}

// A missing file, an invalid value or an unsupported operation must not
// masquerade as an authorization failure.
static void denied(const char *path, const char *value) {
    int fd = open(path, O_WRONLY);
    if (fd >= 0) {
        assert(write(fd, value, strlen(value)) < 0);
        int error = errno;
        close(fd);
        errno = error;
    }
    assert(errno == EACCES || errno == EPERM);
}

int main(void) {
    assert(getuid() == 45701 && geteuid() == 45701 && getgid() == 55112);
    assert(getgroups(0, NULL) == 0 && getppid() == 1);
    FILE *f = fopen("/proc/self/cgroup", "r");
    unsigned int id;
    assert(f && fscanf(f, "0::/ninit.%u", &id) == 1);
    fclose(f);
    char path[128];
    snprintf(path, sizeof path, "/sys/fs/cgroup/ninit.%u", id);
    assert(chdir(path) == 0);
    int own = weight("cpu.weight");
    assert(own == 25 || own == 100);
    denied("cpu.weight", "10000");
    denied("cpu.weight.nice", "-20");
    denied("../cgroup.procs", "0");
    assert(setpriority(PRIO_PROCESS, 0, -10) < 0 && (errno == EACCES || errno == EPERM));

    glob_t groups = {0};
    assert(glob("../ninit.*", 0, NULL, &groups) == 0);
    int high = 0;
    for (size_t i = 0; i < groups.gl_pathc; i++) {
        snprintf(path, sizeof path, "%s/cpu.weight", groups.gl_pathv[i]);
        if (weight(path) != 400) continue;
        snprintf(path, sizeof path, "%s/cgroup.procs", groups.gl_pathv[i]);
        denied(path, "0");
        ++high;
    }
    globfree(&groups);
    assert(high == 1 && weight("cpu.weight") == own);
    assert(write(3, "r", 1) == 1);
    close(3);
    pause();
    return 1;
}
"""


def guest(root):
    base(root)
    trusted_binary(root, nith, "nith")
    plan = root / "run/units/.db/ninit"
    plan.parent.mkdir(parents=True)
    entry = root / "first.nith"
    entry.write_text("""
    target boot { requires = [driver] }
    service driver {
        exec = ["/bin/driver"]
        wants = [high, medium, low, plain]
    }
    service plain { exec = ["/bin/busybox", "sleep", "60"] }
    service high {
        exec = ["/bin/busybox", "sleep", "60"]
        uid = 45701 gid = 55112
        workload = interactive
    }
    service medium {
        exec = ["/bin/busybox", "sleep", "60"]
        uid = 45701 gid = 55112
        workload = normal
        cpu_percent = 50 memory_max = 16MiB
    }
    service low {
        requires = [high]
        exec = ["/bin/probe"]
        uid = 45701 gid = 55112
        workload = background
        readiness = fd
    }
    """)
    new = root / "next.nith"
    new.write_text(entry.read_text().replace("background", "normal"))
    for source, output in ((entry, plan), (new, root / "next")):
        sp.run([nith, "compile", source, output], check=True)
        sp.run([ninit, "--check", output], check=True)
    executable = root.parent / "probe"
    sp.run([*shlex.split(os.environ.get("CC", "cc")), "-Wall", "-Wextra", "-Werror",
            "-x", "c", "-", "-o", executable], input=probe, text=True, check=True)
    trusted_binary(root, executable, "probe")
    script(root / "init", """
export PATH=/bin
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
busybox mount -t cgroup2 none /sys/fs/cgroup
exec /bin/ninit /final
""")
    script(root / "bin/driver", r"""
stage=boot
trap 'echo NITH-PROBE-FAILED "$stage"; ninit poweroff' EXIT
test "$(busybox cat /proc/1/comm)" = ninit
echo "Linux $(busybox uname -r)"
pid() { ninit snapshot | busybox awk -v unit="$1" '$1==unit && $2=="up" {print $3}'; }
group() { busybox cut -d: -f3 "/proc/$1/cgroup"; }
check() {
    current=$(pid "$1")
    test "$current" -gt 1
    busybox awk '
        $1=="Uid:" {u=($2==45701 && $3==45701 && $4==45701 && $5==45701)}
        $1=="CapEff:" {c=($2=="0000000000000000")}
        END {exit !(u && c)}
    ' "/proc/$current/status"
    leaf=/sys/fs/cgroup$(group "$current")
    test "$(busybox cat "$leaf/cpu.weight")" = "$2"
    test "$(busybox cat "$leaf/cgroup.procs")" = "$current"
    echo "$1 pid=$current leaf=$leaf weight=$2"
}
preview() {
    nith plan --socket /run/ninitctl "$1" > /run/preview
    busybox grep -q '^revision .* system$' /run/preview
}
stage=weights
plain=$(pid plain)
test "$plain" -gt 1
test "$(group "$plain")" = /
check high 400
high=$current
check medium 100
medium=$current
test "$(busybox cat "$leaf/cpu.max")" = "50000 100000"
test "$(busybox cat "$leaf/memory.max")" = 16777216
check low 25
old=$current
previous=$leaf
echo NITH-WEIGHT-DENIAL-OK
stage=change
preview /first.nith
test "$(busybox wc -l < /run/preview)" -eq 1
preview /next.nith
test "$(busybox tail -n +2 /run/preview)" = "stop low
rescan
start low"
busybox mv /run/units/.db/ninit /old
busybox mv /next /run/units/.db/ninit
if ninit rescan >/run/refusal 2>&1; then exit 1; fi
busybox grep -q 'stop low before changing its execution context' /run/refusal
check low 25
test "$current" = "$old"
ninit stop low
test ! -d "$previous"
ninit rescan
ninit start low
check low 100
test "$current" != "$old"
test "$leaf" != "$previous"
check high 400
test "$current" = "$high"
check medium 100
test "$current" = "$medium"
preview /next.nith
test "$(busybox wc -l < /run/preview)" -eq 1
echo NITH-WEIGHT-CHANGE-OK
exec ninit poweroff
""")
    script(root / "final", """
test "$1" = 1
for group in /sys/fs/cgroup/ninit.*; do test ! -d "$group"; done
echo NITH-WEIGHT-FINAL-OK
""")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        boot(Path(work), guest, (b"NITH-WEIGHT-DENIAL-OK", b"NITH-WEIGHT-CHANGE-OK",
                                b"NITH-WEIGHT-FINAL-OK"))
