/* Negative fixture for a disposable installed guest. This PAM account hook
 * can touch only metadata on one predetermined RAM-backed file. It gets no
 * credential. A second account module or the unmodified service must notice
 * a stale snapshot even when contents, permissions and owner are unchanged.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <security/pam_modules.h>

#if defined(NX_STAMP_ACCOUNT) == defined(NX_STAMP_PLAN)
#error "select exactly one negative fixture"
#elif defined(NX_STAMP_ACCOUNT)
#define RECORD "/run/nixith-settings/user"
#else
#define RECORD "/etc/nixith/access.plan"
#endif

static int exactly(const char *path, const char *expected) {
    char text[64];
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return 0;
    ssize_t n = read(fd, text, sizeof(text));
    return !close(fd) && n > 0 && (size_t)n == strlen(expected) &&
           !memcmp(text, expected, (size_t)n);
}

static int item(pam_handle_t *pamh, int tag, const char *expected) {
    const void *value = NULL;
    return pam_get_item(pamh, tag, &value) == PAM_SUCCESS && value &&
           !strcmp((const char *)value, expected);
}

PAM_EXTERN int pam_sm_acct_mgmt(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)flags;
    (void)argv;
    if (argc || getuid() || geteuid() || getgid() || getegid() || getppid() != 1 ||
        !item(pamh, PAM_SERVICE, "nx-verify") || !item(pamh, PAM_USER, "demo") ||
        !item(pamh, PAM_TTY, "nixith-session-test") ||
        !exactly("/sys/class/dmi/id/product_name", "NixithVerifyTest1\n") ||
        !exactly("/proc/sys/kernel/osrelease", "7.4.0\n") ||
        !exactly("/proc/1/comm", "ninit\n") ||
        !exactly("/etc/nixith/role", "system\n") ||
        !exactly("/etc/nixith/volume", "NX-LUKS2-1\n") ||
        !exactly("/run/nixith-settings/user", "demo\n"))
        return PAM_SYSTEM_ERR;

    int fd = open(RECORD, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return PAM_SYSTEM_ERR;
    struct stat before, after;
    int changed = !fstat(fd, &before) && S_ISREG(before.st_mode) &&
        before.st_nlink == 1 && !before.st_uid && !before.st_gid &&
        ((before.st_mode & 07777) == 0644 || (before.st_mode & 07777) == 0444) &&
        before.st_size > 0 && before.st_size <= 65536 &&
        !fchmod(fd, before.st_mode & 0777) && !fstat(fd, &after) &&
        before.st_mode == after.st_mode && before.st_ino == after.st_ino &&
        before.st_size == after.st_size &&
        (before.st_ctim.tv_sec != after.st_ctim.tv_sec ||
         before.st_ctim.tv_nsec != after.st_ctim.tv_nsec);
    return !close(fd) && changed ? PAM_SUCCESS : PAM_SYSTEM_ERR;
}
