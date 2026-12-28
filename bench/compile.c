// Fixed compiler workload, one fresh cc1 and assembler per object.
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum { WORKERS = 4, OBJECTS = 20 };

static void check(int ok, const char *what) {
    if (!ok) {
        perror(what);
        exit(1);
    }
}

static long long stamp(void) {
    struct timespec ts;
    check(!clock_gettime(CLOCK_MONOTONIC, &ts), "clock");
    return (long long)ts.tv_sec * 1000000 + ts.tv_nsec / 1000;
}

static pid_t spawn(void) {
    pid_t pid = fork();
    check(pid >= 0, "fork");
    return pid;
}

static void finish(pid_t child) {
    int status;
    pid_t result;
    do { result = waitpid(child, &status, 0); } while (result == -1 && errno == EINTR);
    check(result == child, "waitpid");
    if (!WIFEXITED(status) || WEXITSTATUS(status)) {
        fprintf(stderr, "worker %ld status %d\n", (long)child, status);
        exit(1);
    }
}

static void run(int index) {
    char assembly[64], object[64];
    snprintf(assembly, sizeof(assembly), "/tmp/bench-%d.s", index);
    snprintf(object, sizeof(object), "/tmp/bench-%d.o", index);
    for (int i = 0; i < OBJECTS; ++i) {
        pid_t child = spawn();
        if (!child) {
            execl("/bench/cc1", "cc1", "-quiet", "-O2", "-frandom-seed=nixith",
                  "-fpreprocessed", "linux.i", "-o", assembly, (char *)NULL);
            check(0, "cc1");
        }
        finish(child);
        child = spawn();
        if (!child) {
            execl("/bench/as", "as", "-o", object, assembly, (char *)NULL);
            check(0, "as");
        }
        finish(child);
    }
}

int main(void) {
    if (getuid() != 45701 || geteuid() != 45701) return 2;
    pid_t workers[WORKERS];
    long long start = stamp();
    for (int i = 0; i < WORKERS; ++i) {
        workers[i] = spawn();
        if (!workers[i]) {
            run(i);
            _exit(0);
        }
    }
    for (int i = 0; i < WORKERS; ++i) finish(workers[i]);
    long long end = stamp();
    struct rusage usage;
    check(!getrusage(RUSAGE_CHILDREN, &usage), "getrusage");
    long long cpu = ((long long)usage.ru_utime.tv_sec + usage.ru_stime.tv_sec) * 1000000 +
                    usage.ru_utime.tv_usec + usage.ru_stime.tv_usec;
    printf("NIXITH-COMPILE workers=%d objects=%d wall_us=%lld cpu_us=%lld\n",
           WORKERS, WORKERS * OBJECTS, end - start, cpu);
    return 0;
}
