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

static int scope(pam_handle_t *pamh, int argc) {
    const void *service = NULL, *user = NULL;
    return argc == 0 && getuid() == CALLER && geteuid() == 0 &&
           pam_get_item(pamh, PAM_SERVICE, &service) == PAM_SUCCESS &&
           service && strcmp(service, SERVICE) == 0 &&
           pam_get_item(pamh, PAM_USER, &user) == PAM_SUCCESS &&
           user && strcmp(user, "demo") == 0;
}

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
    if (!scope(pamh, argc) || pam_get_data(pamh, KEY, &prior) != PAM_NO_MODULE_DATA)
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
    if (!scope(pamh, argc) || pam_get_data(pamh, KEY, &record) != PAM_SUCCESS ||
        !record || !nx_current(record))
        return PAM_PERM_DENIED;
#ifdef NX_VALIDATE_SUDO
    pam_syslog(pamh, LOG_NOTICE, "NX-VALIDATE account accepted");
#endif
    return PAM_SUCCESS;
}

/* This decision lab never establishes credentials or opens a user session. */
PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_CRED_ERR;
}
