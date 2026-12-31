"""PID 1 owns fd 4 while an unprivileged process is being restarted."""
import os
from pathlib import Path
import shlex
import subprocess as sp
import tempfile

from nith_vm import base, boot, ninit, nith, script, trusted_binary


probe = r"""
#include <assert.h>
#include <fcntl.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int client(void) {
    alarm(12);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    assert(fd >= 0);
    struct sockaddr_un path = {.sun_family=AF_UNIX, .sun_path="/run/web.sock"};
    assert(connect(fd, (struct sockaddr *)&path, sizeof path) == 0);
    assert(write(fd, "q", 1) == 1);
    // Keep the connection open and unaccepted throughout the restart.
    assert(system("/bin/ninit rescan && /bin/ninit restart web") == 0);
    assert(close(open("/run/accept", O_CREAT | O_EXCL | O_WRONLY, 0600)) == 0);
    pid_t pid;
    assert(recv(fd, &pid, sizeof pid, MSG_WAITALL) == sizeof pid);
    printf("%d\n", (int)pid);
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "client")) return client();
    assert(getuid() == 45701 && getgid() == 55112 && getgroups(0, NULL) == 0);
    assert(!getenv("MANAGER_ONLY") && !strcmp(getenv("EXPLICIT"), "yes"));
    assert(!strcmp(getenv("UNIT_SV_LISTEN_FD"), "4"));
    assert(!strcmp(getenv("UNIT_SV_READY_FD"), "3"));
    int listening = 0;
    socklen_t len = sizeof listening;
    assert(getsockopt(4, SOL_SOCKET, SO_ACCEPTCONN, &listening, &len) == 0 && listening);
    assert(access("/run/web.log", W_OK) < 0);
    FILE *cg = fopen("/proc/self/cgroup", "r");
    char line[128];
    assert(cg && fgets(line, sizeof line, cg) && !strncmp(line, "0::/ninit.", 10));
    fclose(cg);
    FILE *status = fopen("/proc/self/status", "r");
    int nnp = 0;
    while (fgets(line, sizeof line, status)) {
        if (sscanf(line, "NoNewPrivs: %d", &nnp) == 1) break;
    }
    assert(nnp == 1);
    fclose(status);
    pid_t pid = getpid();
    dprintf(1, "started %d\n", (int)pid);
    dprintf(2, "ready %d\n", (int)pid);
    assert(write(3, "r", 1) == 1);
    close(3);
    while (access("/run/accept", F_OK) < 0) usleep(1000);
    int fd = accept(4, NULL, NULL);
    char c = 0;
    assert(fd >= 0 && read(fd, &c, 1) == 1 && c == 'q');
    assert(write(fd, &pid, sizeof pid) == sizeof pid);
    close(fd);
    pause();
    return 1;
}
"""


def guest(root):
    base(root)
    plan = root / "run/units/.db/ninit"
    plan.parent.mkdir(parents=True)
    entry = root.parent / "sockets.nith"
    entry.write_text("""
    target boot { requires = [driver] }
    service driver { exec = ["/bin/driver"] wants = [web] }
    service web {
        exec = ["/bin/probe"]
        uid = 45701 gid = 55112 env = ["EXPLICIT=yes"]
        isolation = private_net cpu_percent = 50 memory_max = 32MiB
        readiness = fd listen = "/run/web.sock" log = "/run/web.log"
    }
    """)
    sp.run([nith, "compile", entry, plan], check=True)
    sp.run([ninit, "--check", plan], check=True)
    executable = root.parent / "probe"
    sp.run([*shlex.split(os.environ.get("CC", "cc")), "-Wall", "-Wextra", "-Werror",
            "-x", "c", "-", "-o", executable], input=probe, text=True, check=True)
    trusted_binary(root, executable, "probe")
    script(root / "init", """
export PATH=/bin MANAGER_ONLY=private
busybox mount -t devtmpfs devtmpfs /dev
busybox mount -t proc proc /proc
busybox mount -t sysfs sysfs /sys
busybox mount -t cgroup2 none /sys/fs/cgroup
exec /bin/ninit /final
""")
    script(root / "bin/driver", r"""
trap 'echo NITH-PROBE-FAILED; ninit poweroff' EXIT
pid() { ninit snapshot | busybox awk '$1=="web" && $2=="up" {print $3}'; }
first=$(pid)
test "$first" -gt 1
group=$(busybox cut -d: -f3 /proc/$first/cgroup)
test "$(busybox cat /sys/fs/cgroup$group/memory.max)" = 33554432
test "$(busybox cat /sys/fs/cgroup$group/cpu.max)" = "50000 100000"
test "$(busybox readlink /proc/1/ns/net)" != "$(busybox readlink /proc/$first/ns/net)"
test "$(busybox stat -c '%u:%a' /run/web.sock)" = '0:600'
test "$(busybox stat -c '%u:%a' /run/web.log)" = '0:600'
ino=$(busybox stat -c '%i' /run/web.sock)
answer=$(/bin/probe client)
test "$answer" != "$first"
test "$answer" = "$(pid)"
test ! -d "/sys/fs/cgroup$group"
current=$(busybox cut -d: -f3 /proc/$answer/cgroup)
test "$(busybox cat /sys/fs/cgroup$current/memory.max)" = 33554432
test "$ino" = "$(busybox stat -c '%i' /run/web.sock)"
test "$(busybox cat /run/web.log)" = "started $first
ready $first
started $answer
ready $answer"
echo NITH-SOCKET-OK
exec ninit poweroff
""")
    script(root / "final", """
test "$1" = 1
test ! -e /run/web.sock
test -s /run/web.log
echo NITH-SOCKET-FINAL-OK
""")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        boot(Path(work), guest, (b"NITH-SOCKET-OK", b"NITH-SOCKET-FINAL-OK"))
