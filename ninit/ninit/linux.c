// Linux signal and descriptor ABI for the single-threaded PID 1.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/epoll.h>
#include <linux/magic.h>
#include <sched.h>
#include <sys/resource.h>
#include <sys/vfs.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <sys/reboot.h>
#include <sys/signalfd.h>
#include <sys/wait.h>
#include <unistd.h>

static void caught(int sig) { (void)sig; }
static const int signals[] = { SIGCHLD, SIGTERM, SIGINT, SIGUSR1, SIGUSR2, SIGHUP, 0 };

int ni_signals(void) {
    sigset_t mask;
    sigemptyset(&mask);
    for (int i = 0; signals[i]; i++) {
        sigaddset(&mask, signals[i]);
        if (signal(signals[i], caught) == SIG_ERR) return -1;
    }
    if (sigprocmask(SIG_SETMASK, &mask, NULL)) return -1;
    if (getpid() == 1) reboot(RB_DISABLE_CAD);
    return signalfd(-1, &mask, SFD_NONBLOCK | SFD_CLOEXEC);
}

int ni_signal(int fd) {
    struct signalfd_siginfo info;
    return read(fd, &info, sizeof info) == sizeof info ? (int)info.ssi_signo : 0;
}

int ni_open_log(const char *path) {
    return open(path, O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0600);
}

// A service must not accidentally inherit a stale socket from ninit's
// original environment. Handle swapped descriptors before remapping either.
static int pass_fd(int source, int target) {
    if (source < 0) {
        if (fcntl(target, F_SETFD, FD_CLOEXEC) < 0 && errno != EBADF) return -1;
        return 0;
    }
    if (dup2(source, target) < 0) return -1;
    return fcntl(target, F_SETFD, 0);
}

int ni_child(int notify, int listener) {
    sigset_t empty;
    sigemptyset(&empty);
    if (sigprocmask(SIG_SETMASK, &empty, NULL) || setsid() < 0) return -1;
    if (listener == 3 && notify >= 0) {
        listener = fcntl(listener, F_DUPFD_CLOEXEC, 5);
        if (listener < 0) return -1;
    }
    if (pass_fd(notify, 3) < 0 || pass_fd(listener, 4) < 0) return -1;
    return 0;
}

int ni_cgroup2(void) {
    struct statfs mount;
    if (getpid() != 1) { errno = EPERM; return -1; }
    if (statfs("/sys/fs/cgroup", &mount) < 0) return -1;
    if (mount.f_type != CGROUP2_SUPER_MAGIC) { errno = ENODEV; return -1; }
    return 0;
}

// Pre-exec in the child. Writing 0 migrates the calling process itself,
// before any credentials are dropped or user commands get to run.
int ni_isolate(int fd, int basic, int private_net) {
    if (fd >= 0) {
        ssize_t n;
        do n = write(fd, "0", 1); while (n < 0 && errno == EINTR);
        if (n != 1) { if (n == 0) errno = EIO; return -1; }
    }
    if (basic) {
        const struct rlimit64 core = {0, 0};
        if (syscall(SYS_prctl, PR_SET_NO_NEW_PRIVS, 1UL, 0UL, 0UL, 0UL) < 0 ||
            syscall(SYS_prlimit64, 0, RLIMIT_CORE, &core, NULL) < 0) return -1;
    }
    if (private_net && syscall(SYS_unshare, CLONE_NEWNET) < 0) return -1;
    return 0;
}

// Only in the forked child. Do not invoke NSS or glibc's thread-group
// synchronization hooks. Clear inherited supplementary groups even when no
// groups were requested and use the full-width Linux uid/gid ABI.
int ni_identity(uid_t uid, gid_t gid, size_t count, const gid_t *groups, const char *cwd) {
    if (uid != 0 && syscall(SYS_prctl, PR_SET_NO_NEW_PRIVS, 1UL, 0UL, 0UL, 0UL) < 0)
        return -1;
#ifdef SYS_setgroups32
    if (syscall(SYS_setgroups32, count, groups) < 0 ||
        syscall(SYS_setresgid32, gid, gid, gid) < 0 ||
        syscall(SYS_setresuid32, uid, uid, uid) < 0) return -1;
#else
    if (syscall(SYS_setgroups, count, groups) < 0 ||
        syscall(SYS_setresgid, gid, gid, gid) < 0 ||
        syscall(SYS_setresuid, uid, uid, uid) < 0) return -1;
#endif
    return chdir(cwd);
}

int ni_reap(int *ok) {
    int status;
    pid_t pid;
    do pid = waitpid(-1, &status, WNOHANG); while (pid < 0 && errno == EINTR);
    if (pid > 0) *ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;
    return pid;
}

int ni_ready(void) {
    if (write(3, "\n", 1) != 1) return -1;
    return close(3);
}
int ni_epoll(void) { return epoll_create1(EPOLL_CLOEXEC); }
int ni_add(int ep, int fd) {
    struct epoll_event ev = {.events=EPOLLIN, .data.fd=fd};
    return epoll_ctl(ep, EPOLL_CTL_ADD, fd, &ev);
}
int ni_writable(int ep, int fd) {
    struct epoll_event ev = {.events=EPOLLOUT, .data.fd=fd};
    return epoll_ctl(ep, EPOLL_CTL_MOD, fd, &ev);
}
int ni_next(int ep, int timeout) {
    struct epoll_event ev;
    int n = epoll_wait(ep, &ev, 1, timeout);
    if (n == 1) return ev.data.fd;
    return n == 0 || errno == EINTR ? -1 : -2;
}

// No global signal or power operation outside the initial process.
int ni_power(int mode) {
    if (getpid() != 1) return -1;
    sync();
    return reboot(mode == 2 ? RB_AUTOBOOT : mode == 3 ? RB_HALT_SYSTEM : RB_POWER_OFF);
}

#include <time.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <string.h>

// Never block the scheduler on the journal's accept queue.
int ni_connect(const char *path) {
    struct sockaddr_un addr = {.sun_family=AF_UNIX};
    if (strlen(path) >= sizeof addr.sun_path) return -1;
    strcpy(addr.sun_path, path);
    int fd = socket(AF_UNIX, SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    if (connect(fd, (struct sockaddr *)&addr, sizeof addr) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int ni_stamp(char *buf, long sec) {
    struct tm tm;
    if (!gmtime_r(&sec, &tm)) return -1;
    return strftime(buf, 20, "%F %T", &tm) == 19 ? 0 : -1;
}
