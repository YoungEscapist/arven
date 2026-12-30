/* Timing-only link wrappers in the RAM guest's shared PAM module.
 * No token, record, PID or user string is logged. */
#define _POSIX_C_SOURCE 200809L
#include <inttypes.h>
#include <stdio.h>
#include <time.h>

extern void *__real_nx_match(const unsigned char *, size_t);
extern int __real_nx_current(const void *);

static uint64_t ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000000000U + t.tv_nsec;
}

static void span(const char *phase, uint64_t start) {
    uint64_t end = ns();
    if (end > start && start)
        dprintf(2, "NX-COST %s %" PRIu64 "\n", phase, end - start);
}

void *__wrap_nx_match(const unsigned char *token, size_t length) {
    uint64_t start = ns();
    void *result = __real_nx_match(token, length);
    if (result) span("match", start);
    return result;
}

int __wrap_nx_current(const void *record) {
    uint64_t start = ns();
    int result = __real_nx_current(record);
    if (result) span("account", start);
    return result;
}
