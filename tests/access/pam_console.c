/* Test-only Linux PAM binding. No password database, set-ID bits or subprocesses. */
#define _GNU_SOURCE
#include <security/pam_modules.h>
#include <security/pam_ext.h>
#include <string.h>
#include <unistd.h>
#ifdef NX_VALIDATE_SUDO
#include <syslog.h>
#define SERVICE "sudo"
#define CALLER 1000
#else
#define SERVICE "nx-doas"
#define CALLER 0
#endif

extern void *nx_match(const unsigned char *, size_t);
extern int nx_current(const void *);
extern void nx_forget(void *);
static const char KEY[] = "nixith.console.test.version";

static int scope_user(pam_handle_t *pamh, int argc, const char *name) {
    const void *service = NULL, *user = NULL;
    return argc == 0 && getuid() == CALLER && geteuid() == 0 &&
           pam_get_item(pamh, PAM_SERVICE, &service) == PAM_SUCCESS &&
           service && strcmp(service, SERVICE) == 0 &&
           pam_get_item(pamh, PAM_USER, &user) == PAM_SUCCESS &&
           user && strcmp(user, name) == 0;
}

#ifdef NX_TEST_SESSION
#ifndef NX_VALIDATE_SUDO
#error session checks belong only to the separate sudo-rs fixture
#endif
#include <errno.h>
#include <sys/stat.h>

extern int nx_session_status(const void *);

// All state belongs to this PAM handle. These constant markers never
// contain a password or confer authority on a later invocation.
static const char PHASE[] = "nixith.console.test.phase";
static char checked, reset, opened, closed;

static int advance(pam_handle_t *pamh, const void *from, void *to) {
    const void *current = NULL;
    int rc = pam_get_data(pamh, PHASE, &current);
    if (from ? (rc != PAM_SUCCESS || current != from) : rc != PAM_NO_MODULE_DATA)
        return 0;
    return pam_set_data(pamh, PHASE, to, NULL) == PAM_SUCCESS;
}

static int target(pam_handle_t *pamh, int argc) {
    const void *caller = NULL;
    return scope_user(pamh, argc, "root") &&
           pam_get_item(pamh, PAM_RUSER, &caller) == PAM_SUCCESS &&
           caller && strcmp(caller, "demo") == 0;
}

static int unchanged(pam_handle_t *pamh) {
    const void *version = NULL;
    return pam_get_data(pamh, KEY, &version) == PAM_SUCCESS && version && nx_current(version);
}
#endif

static void forget(pam_handle_t *pamh, void *data, int status) {
    (void)pamh;
    (void)status;
    nx_forget(data);
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)flags;
    (void)argv;
    const char *token = NULL;
    const void *prior = NULL;
    if (!scope_user(pamh, argc, "demo") || pam_get_data(pamh, KEY, &prior) != PAM_NO_MODULE_DATA)
        return PAM_AUTH_ERR;
    if (pam_get_authtok(pamh, PAM_AUTHTOK, &token, NULL) != PAM_SUCCESS || !token)
        return PAM_AUTH_ERR;
    void *record = nx_match((const unsigned char *)token, strnlen(token, 129));
    if (!record) return PAM_AUTH_ERR;
    if (pam_set_data(pamh, KEY, record, forget) != PAM_SUCCESS) {
        nx_forget(record);
        return PAM_SYSTEM_ERR;
    }
#ifdef NX_VALIDATE_SUDO
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE password accepted");
#endif
    return PAM_SUCCESS;
}

PAM_EXTERN int pam_sm_acct_mgmt(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)flags;
    (void)argv;
    const void *record = NULL;
    if (!scope_user(pamh, argc, "demo") || pam_get_data(pamh, KEY, &record) != PAM_SUCCESS ||
        !record || !nx_current(record))
        return PAM_PERM_DENIED;
#ifdef NX_TEST_SESSION
    if (!advance(pamh, NULL, &checked)) return PAM_PERM_DENIED;
#endif
#ifdef NX_VALIDATE_SUDO
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE account accepted");
#endif
    return PAM_SUCCESS;
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argv;
#ifdef NX_TEST_SESSION
    // sudo-rs sets PAM_USER to the target before reinitialization. We own
    // no system credentials. Recheck only the login record on this handle.
    struct stat probe;
    if ((flags & ~PAM_SILENT) == PAM_REINITIALIZE_CRED &&
        target(pamh, argc) && unchanged(pamh) &&
        lstat("/run/nx-refuse-reinit", &probe) < 0 && errno == ENOENT &&
        advance(pamh, &checked, &reset)) {
        pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE reinitialized");
        return PAM_SUCCESS;
    }
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE setcred refused");
#else
    (void)pamh;
    (void)flags;
    (void)argc;
#endif
    return PAM_CRED_ERR;
}

#ifdef NX_TEST_SESSION
// The root controller can pause one request after the credential hook.
// This mechanism exists only in the diskless test. An unexpected error or
// timeout must never authorize the request.
static int checkpoint(pam_handle_t *pamh) {
    for (int i = 0; i < 500; ++i) {
        struct stat marker;
        if (lstat("/run/nx-wait-open", &marker) < 0) {
            if (errno != ENOENT) return 0;
            if (i) pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE checkpoint released");
            return 1;
        }
        if (!S_ISREG(marker.st_mode) || marker.st_uid || marker.st_nlink != 1)
            return 0;
        if (!i) pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE before session");
        usleep(10000);
    }
    return 0;
}

// Reinitialization alone is not a mandatory check for this sudo-rs version.
// This session hook is requisite and runs before pam_unix session logging.
PAM_EXTERN int pam_sm_open_session(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argv;
    const void *record = NULL;
    if ((flags & ~PAM_SILENT) || !target(pamh, argc) ||
        pam_get_data(pamh, KEY, &record) != PAM_SUCCESS || !record)
        return PAM_SESSION_ERR;
    if (!checkpoint(pamh)) {
        pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE checkpoint failed");
        return PAM_SESSION_ERR;
    }
    int status = nx_session_status(record);
    if (status != 1) {
        pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE %s",
                   status == -1 ? "version changed" : "record unavailable");
        return PAM_SESSION_ERR;
    }
    if (!advance(pamh, &reset, &opened)) {
        pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE guard denied");
        return PAM_SESSION_ERR;
    }
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE session ready");
    return PAM_SUCCESS;
}

PAM_EXTERN int pam_sm_close_session(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argv;
    if ((flags & ~PAM_SILENT) || !target(pamh, argc) || !advance(pamh, &opened, &closed))
        return PAM_SESSION_ERR;
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE session ended");
    return PAM_SUCCESS;
}
#endif
