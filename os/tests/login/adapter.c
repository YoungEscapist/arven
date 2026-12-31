/* ABI boundary for a single Linux-PAM service in a test guest.
 * No prompts from the module are printed. The one secret is already owned
 * by the hidden Rust console reader and is never placed in argv or environ.
 */
#define _GNU_SOURCE
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <security/pam_appl.h>

#ifdef NX_SESSION_VERIFY
#define SERVICE "nx-verify"
#define TTY "nixith-session-test"
#define PROMPT "Nixith verification only"
#define CONF "/etc/nixith/pam-verify"
#else
#define SERVICE "nx-login"
#define TTY "/dev/tty1"
#define PROMPT "Nixith local login"
#define CONF "/etc/nixith/pam-login"
#endif

static int item_is(pam_handle_t *pamh, int tag, const char *expected) {
    const void *value = NULL;
    return pam_get_item(pamh, tag, &value) == PAM_SUCCESS && value &&
           !strcmp((const char *)value, expected);
}

#ifdef NX_LOGIN_PROVIDER
#include <security/pam_modules.h>
#include <security/pam_ext.h>

#ifdef NX_SESSION_VERIFY
static const char KEY[] = "nixith.test.verify.account";
#else
static const char KEY[] = "nixith.test.login.account";
#endif
extern void *nx_login_match(const char *, size_t, const unsigned char *, size_t);
extern int nx_login_current(const void *, const char *, size_t);
extern void nx_login_release(void *);

static const char *caller(pam_handle_t *pamh, int argc) {
    const void *user = NULL;
    if (argc != 0 || getuid() != 0 || geteuid() != 0 ||
        !item_is(pamh, PAM_SERVICE, SERVICE) || !item_is(pamh, PAM_TTY, TTY) ||
        pam_get_item(pamh, PAM_USER, &user) != PAM_SUCCESS || !user)
        return NULL;
    return user;
}

static void release(pam_handle_t *pamh, void *saved, int status) {
    (void)pamh;
    (void)status;
    nx_login_release(saved);
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argv;
    const char *name = caller(pamh, argc);
    const char *token = NULL;
    const void *prior = NULL;
    if (!name || !(flags & PAM_DISALLOW_NULL_AUTHTOK) ||
        pam_get_data(pamh, KEY, &prior) != PAM_NO_MODULE_DATA ||
        pam_get_authtok(pamh, PAM_AUTHTOK, &token, PROMPT) != PAM_SUCCESS || !token)
        return PAM_AUTH_ERR;
    void *state = nx_login_match(name, strnlen(name, 33),
                                 (const unsigned char *)token, strnlen(token, 129));
    if (!state)
        return PAM_AUTH_ERR;
    if (pam_set_data(pamh, KEY, state, release) != PAM_SUCCESS) {
        nx_login_release(state);
        return PAM_SYSTEM_ERR;
    }
    return PAM_SUCCESS;
}

PAM_EXTERN int pam_sm_acct_mgmt(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)argv;
    (void)flags;
    const char *name = caller(pamh, argc);
    const void *state = NULL;
    if (!name || pam_get_data(pamh, KEY, &state) != PAM_SUCCESS ||
        !state || !nx_login_current(state, name, strnlen(name, 33)))
        return PAM_PERM_DENIED;
    return PAM_SUCCESS;
}

// The verifier supplies no credentials and never creates a shell.
PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_CRED_UNAVAIL;
}

#else
struct input {
    const unsigned char *password;
    size_t length;
    unsigned int prompts;
};

static int answer(int count, const struct pam_message **messages, struct pam_response **out, void *ptr) {
    struct input *in = ptr;
    if (out)
        *out = NULL;
    if (!in)
        return PAM_CONV_ERR;
    const unsigned int previous = in->prompts;
    in->prompts = 2;  // A malformed or repeated conversation fails permanently.
    if (!out || previous || count != 1 || !messages || !messages[0] ||
        messages[0]->msg_style != PAM_PROMPT_ECHO_OFF || !messages[0]->msg ||
        strcmp(messages[0]->msg, PROMPT) || !in->password || in->length < 10 || in->length > 128 ||
        memchr(in->password, 0, in->length))
        return PAM_CONV_ERR;
    struct pam_response *response = calloc(1, sizeof(*response));
    if (!response)
        return PAM_BUF_ERR;
    response->resp = malloc(in->length + 1);
    if (!response->resp) {
        free(response);
        return PAM_BUF_ERR;
    }
    memcpy(response->resp, in->password, in->length);
    response->resp[in->length] = 0;
    in->prompts = 1;
    *out = response;  // PAM owns both allocations from here on.
    return PAM_SUCCESS;
}

int nx_console_login(const char *user, const unsigned char *password, size_t length) {
    if (!user || !password || getuid() != 0 || geteuid() != 0 ||
        length < 10 || length > 128 || memchr(password, 0, length))
        return 0;
    struct input in = {password, length, 0};
    struct pam_conv conv = {answer, &in};
    pam_handle_t *pamh = NULL;
    int status = pam_start_confdir(SERVICE, user, &conv, CONF, &pamh);
    if (status != PAM_SUCCESS)
        return 0;
    status = pam_set_item(pamh, PAM_TTY, TTY);
    if (status == PAM_SUCCESS)
        status = pam_authenticate(pamh, PAM_SILENT | PAM_DISALLOW_NULL_AUTHTOK);
    int account = 0;
    if (status == PAM_SUCCESS && in.prompts == 1) {
        status = pam_acct_mgmt(pamh, PAM_SILENT);
        account = (status == PAM_SUCCESS) ? 1 : -1;
    }
    if (in.prompts != 1 || !item_is(pamh, PAM_USER, user) ||
        !item_is(pamh, PAM_SERVICE, SERVICE) || !item_is(pamh, PAM_TTY, TTY))
        status = PAM_SYSTEM_ERR;
    if (pam_end(pamh, status) != PAM_SUCCESS || status == PAM_SYSTEM_ERR)
        return 0;
    return account;
}
#endif
