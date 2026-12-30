/* Linux-PAM fixture for the isolated doas decision test. No session or command. */
#define _GNU_SOURCE
#include <security/pam_appl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#ifdef NX_TEST_SERVICE
#include <poll.h>
#include <time.h>

// A managed verifier serves one client at a time. Bound the total wait
// including the end-of-input indication, even for a fragmented answer.
static ssize_t read_answer(int fd, void *data, size_t count, struct timespec until) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return -1;
    struct timespec left = {until.tv_sec - now.tv_sec, until.tv_nsec - now.tv_nsec};
    if (left.tv_nsec < 0) {
        left.tv_sec--;
        left.tv_nsec += 1000000000;
    }
    struct pollfd p = {.fd = fd, .events = POLLIN};
    int ready = left.tv_sec < 0 ? 0 : ppoll(&p, 1, &left, NULL);
    if (!ready) fputs("NX-SERVICE password expired\n", stderr);
    if (ready != 1 || !(p.revents & POLLIN)) return -1;
    if (clock_gettime(CLOCK_MONOTONIC, &now) || now.tv_sec > until.tv_sec ||
        (now.tv_sec == until.tv_sec && now.tv_nsec >= until.tv_nsec)) return -1;
    return recv(fd, data, count, MSG_DONTWAIT);
}
#endif

int nx_peer_uid(int fd);

struct prompt {
    int fd;
    int prompted;
};

static int reply(int count, const struct pam_message **messages,
                 struct pam_response **responses, void *data) {
    struct prompt *request = data;
    if (!request || request->prompted || count != 1 || !messages || !*messages ||
        !responses || messages[0]->msg_style != PAM_PROMPT_ECHO_OFF)
        return PAM_CONV_ERR;
    request->prompted = 1;
    if (send(request->fd, "?", 1, MSG_NOSIGNAL) != 1)
        return PAM_CONV_ERR;
    // The test client half-closes after sending a single bounded answer.
    char token[129] = {0};
    size_t used = 0;
    int result = PAM_CONV_ERR;
#ifdef NX_TEST_SERVICE
    struct timespec until;
    if (clock_gettime(CLOCK_MONOTONIC, &until)) goto done;
#ifdef NX_TEST_MENU
    until.tv_sec += 120;
#else
    until.tv_sec += 8;
#endif
#endif
    while (used < sizeof(token)) {
#ifdef NX_TEST_SERVICE
        ssize_t got = read_answer(request->fd, token + used, sizeof(token) - used, until);
#else
        ssize_t got = read(request->fd, token + used, sizeof(token) - used);
#endif
        if (got < 0) goto done;
        if (got == 0) break;
        used += (size_t)got;
    }
    if (!used || used == sizeof(token) || memchr(token, '\0', used)) goto done;
    struct pam_response *out = calloc(1, sizeof(*out));
    if (!out) goto done;
    out->resp = strdup(token);
    if (!out->resp) {
        free(out);
        goto done;
    }
    *responses = out;
    result = PAM_SUCCESS;
done:
    explicit_bzero(token, sizeof(token));
    return result;
}

static int is_demo(pam_handle_t *handle) {
    const void *name = NULL;
    return pam_get_item(handle, PAM_USER, &name) == PAM_SUCCESS &&
           name && strcmp(name, "demo") == 0;
}

int nx_doas_verify(int fd) {
    if (getuid() || geteuid() || nx_peer_uid(fd) != 1000)
        return 0;
    struct prompt request = {fd, 0};
    const struct pam_conv conv = {reply, &request};
    pam_handle_t *handle = NULL;
    fputs("NX-PAM begin\n", stderr);
    int status = pam_start("nx-doas", "demo", &conv, &handle);
    if (status != PAM_SUCCESS) return 0;
    status = pam_authenticate(handle, PAM_DISALLOW_NULL_AUTHTOK);
    if (status == PAM_SUCCESS) {
        if (!request.prompted || !is_demo(handle))
            status = PAM_AUTH_ERR;
        else {
            fputs("NX-PAM authenticated\n", stderr);
#if defined(NX_TEST_LOCAL) && !defined(NX_TEST_MENU)
            /* The root-only test controller can atomically replace the
             * account between authentication and the account check. */
            if (access("/run/nx-wait", F_OK) == 0) {
                fputs("NX-PAM checkpoint\n", stderr);
                int attempt = 0;
                while (access("/run/nx-wait", F_OK) == 0 && attempt++ < 500)
                    usleep(10000);
                if (access("/run/nx-wait", F_OK) == 0) {
                    pam_end(handle, PAM_ABORT);
                    return 0;
                }
            }
#endif
            status = pam_acct_mgmt(handle, PAM_DISALLOW_NULL_AUTHTOK);
            if (status == PAM_PERM_DENIED) fputs("NX-PAM account-refused\n", stderr);
            if (status == PAM_ACCT_EXPIRED)
                fputs("NX-PAM expired\n", stderr);
            else if (status == PAM_AUTH_ERR) /* pam_deny 1.7.2 account hook */
                fputs("NX-PAM denied\n", stderr);
            else if (status == PAM_SUCCESS)
                fputs("NX-PAM account\n", stderr);
        }
    }
    fprintf(stderr, "NX-STATUS %d\n", status);
    int accepted = status == PAM_SUCCESS && is_demo(handle);
    int end = pam_end(handle, status);
    if (end == PAM_SUCCESS) fputs("NX-PAM ended\n", stderr);
    return accepted && end == PAM_SUCCESS;
}
