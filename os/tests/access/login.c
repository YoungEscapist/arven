/* PAM lifecycle probe for the disposable guest. No shell, no user-supplied service name. */
#define _GNU_SOURCE
#include <security/pam_appl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int reply(int count, const struct pam_message **messages,
                 struct pam_response **responses, void *data) {
    if (!data || count != 1 || !messages || !*messages ||
        messages[0]->msg_style != PAM_PROMPT_ECHO_OFF)
        return PAM_CONV_ERR;
    struct pam_response *out = calloc(1, sizeof(*out));
    if (!out) return PAM_BUF_ERR;
    out->resp = strdup(data);
    if (!out->resp) {
        free(out);
        return PAM_BUF_ERR;
    }
    *responses = out;
    return PAM_SUCCESS;
}

int main(int argc, char **argv) {
    if (getuid() != 0 || geteuid() != 0 || argc != 2 || access("/run/nx-auth-test", R_OK))
        return 2;
    char token[128] = {0};
    if (!fgets(token, sizeof(token), stdin) || !strchr(token, '\n')) return 2;
    token[strcspn(token, "\n")] = 0;
    const struct pam_conv conv = { reply, token };
    pam_handle_t *handle = NULL;
    int status = pam_start("nx-test", "demo", &conv, &handle);
    if (status != PAM_SUCCESS) return 3;
    int expected = 0;
    status = pam_authenticate(handle, PAM_DISALLOW_NULL_AUTHTOK);
    explicit_bzero(token, sizeof(token));
    if (strcmp(argv[1], "rejected") == 0) {
        expected = status == PAM_AUTH_ERR;
    } else if (status == PAM_SUCCESS) {
        const void *name = NULL;
        status = pam_get_item(handle, PAM_USER, &name);
        if (status == PAM_SUCCESS && name && strcmp(name, "demo") == 0) {
            status = pam_acct_mgmt(handle, PAM_DISALLOW_NULL_AUTHTOK);
            if (strcmp(argv[1], "expired") == 0) {
                expected = status == PAM_ACCT_EXPIRED;
            } else if (strcmp(argv[1], "valid") == 0 && status == PAM_SUCCESS) {
                status = pam_setcred(handle, PAM_ESTABLISH_CRED);
                if (status == PAM_SUCCESS) {
                    status = pam_open_session(handle, 0);
                    if (status == PAM_SUCCESS)
                        status = pam_close_session(handle, 0);
                    int deleted = pam_setcred(handle, PAM_DELETE_CRED);
                    expected = status == PAM_SUCCESS && deleted == PAM_SUCCESS;
                }
            }
        }
    }
    int ended = pam_end(handle, status);
    if (!expected || ended != PAM_SUCCESS) {
        fprintf(stderr, "PAM test failed, status=%d end=%d\n", status, ended);
        return 1;
    }
    return 0;
}
