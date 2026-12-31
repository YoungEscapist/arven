#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int fail(const char *action)
{
    perror(action);
    return 1;
}

int main(int argc, char **argv)
{
    if (argc < 4) {
        fputs("usage: elapsed BINARY APPLET ARG [ARG ...]\n", stderr);
        return 2;
    }

    int sink = open("/dev/null", O_WRONLY);
    if (sink < 0)
        return fail("open /dev/null");

    struct timespec start, end;
    if (clock_gettime(CLOCK_MONOTONIC, &start) != 0)
        return fail("clock_gettime start");
    pid_t child = fork();
    if (child < 0)
        return fail("fork");
    if (child == 0) {
        if (dup2(sink, STDOUT_FILENO) < 0)
            _exit(fail("dup2"));
        close(sink);
        execv(argv[1], argv + 1);
        _exit(fail("execv"));
    }
    close(sink);

    struct rusage usage;
    int status;
    pid_t waited;
    do {
        waited = wait4(child, &status, 0, &usage);
    } while (waited < 0 && errno == EINTR);
    if (waited < 0)
        return fail("wait4");
    if (clock_gettime(CLOCK_MONOTONIC, &end) != 0)
        return fail("clock_gettime end");
    if (!WIFEXITED(status) || WEXITSTATUS(status) != 0) {
        fprintf(stderr, "%s %s failed (wait status %d)\n", argv[1], argv[2], status);
        return 1;
    }

    int64_t ns = ((int64_t)end.tv_sec - start.tv_sec) * 1000000000 + end.tv_nsec - start.tv_nsec;
    printf("%" PRId64 " %ld\n", ns, usage.ru_maxrss);
    return 0;
}
