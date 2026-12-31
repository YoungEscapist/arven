/* Manage the active Linux VT for a single already authenticated session.
 * The compositor and all of its children run as the login user. */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/kd.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <termios.h>
#include <unistd.h>

static volatile sig_atomic_t child;

static void stop(int sig) {
    (void)sig;
    if (child > 0) kill(child, SIGTERM);
}

int main(void) {
    const char *path = ttyname(STDIN_FILENO);
    int keyboard, video, status = 0;
    if (getuid() != 1000 || geteuid() != 1000 || access("/etc/nixith/workstation", R_OK) ||
            !path || strcmp(path, "/dev/tty1") || tcgetpgrp(0) != getpgrp()) {
        fputs("Desktop needs the foreground login console.\n", stderr);
        return 1;
    }
    if (ioctl(0, KDGKBMODE, &keyboard) || ioctl(0, KDGETMODE, &video) ||
            video != KD_TEXT || keyboard == K_OFF) {
        perror("checking tty1");
        return 1;
    }
    struct sigaction action = {.sa_handler = stop};
    const int signals[] = {SIGHUP, SIGINT, SIGTERM, SIGQUIT};
    for (size_t n = 0; n < sizeof(signals)/sizeof(*signals); ++n)
        sigaction(signals[n], &action, NULL);
    signal(SIGTSTP, SIG_IGN);
    if (ioctl(0, KDSKBMODE, K_OFF)) {
        perror("suspending tty keyboard");
        return 1;
    }
    if (ioctl(0, KDSETMODE, KD_GRAPHICS)) {
        perror("suspending tty video");
        ioctl(0, KDSKBMODE, keyboard);
        return 1;
    }
    pid_t pid = fork();
    if (pid == 0) {
        execl("/bin/iwc", "iwc", "-s", "exec /bin/desk-panel", (char *)NULL);
        perror("starting IWC");
        _exit(127);
    }
    child = pid;
    if (pid > 0) {
        while (waitpid(pid, &status, 0) == -1) {
            if (errno == EINTR) continue;
            perror("waiting for IWC");
            status = -1;
            break;
        }
    } else {
        perror("starting desktop");
        status = -1;
    }
    child = 0;
    int failed = ioctl(0, KDSETMODE, video);
    tcflush(0, TCIFLUSH);
    failed |= ioctl(0, KDSKBMODE, keyboard);
    return failed || !WIFEXITED(status) || WEXITSTATUS(status);
}
