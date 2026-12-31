#define _GNU_SOURCE
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

enum allocation_mode {ALLOCATE, FAIL_CALLOC, FAIL_MALLOC};
static enum allocation_mode allocation;

static void *test_calloc(size_t count, size_t size) {
    return allocation == FAIL_CALLOC ? NULL : calloc(count, size);
}

static void *test_malloc(size_t size) {
    return allocation == FAIL_MALLOC ? NULL : malloc(size);
}

#define calloc test_calloc
#define malloc test_malloc
#include "adapter.c"
#undef malloc
#undef calloc

static const struct pam_message prompt = {PAM_PROMPT_ECHO_OFF, PROMPT};
static const struct pam_message *valid[] = {&prompt};

static void check(int condition, const char *test, const char *expectation) {
    if (!condition) {
        fprintf(stderr, "%s: %s\n", test, expectation);
        exit(EXIT_FAILURE);
    }
}

static void reject(const char *test, int count, const struct pam_message **messages,
                   struct input *in) {
    struct pam_response sentinel = {0};
    struct pam_response *out = &sentinel;
    check(answer(count, messages, &out, in) == PAM_CONV_ERR, test, "expected PAM_CONV_ERR");
    check(out == NULL, test, "expected no response");
    if (in)
        check(in->prompts == 2, test, "expected terminal prompt count");
}

static void accept(const char *test, const unsigned char *password, size_t length) {
    struct input in = {password, length, 0};
    struct pam_response *out = NULL;
    check(answer(1, valid, &out, &in) == PAM_SUCCESS, test, "expected PAM_SUCCESS");
    check(in.prompts == 1, test, "expected one prompt");
    check(out && out->resp && out->resp_retcode == 0, test, "expected a response");
    check(memcmp(out->resp, password, length) == 0 && out->resp[length] == '\0',
          test, "expected an intact, NUL-terminated response");
    free(out->resp);
    free(out);
    reject("repeat after success", 1, valid, &in);
    reject("repeat after denial", 1, valid, &in);
}

int main(void) {
    unsigned char password[129];
    memset(password, 'x', sizeof(password));
    accept("minimum length", password, 10);
    accept("maximum length", password, 128);

    const struct pam_message echo_on = {PAM_PROMPT_ECHO_ON, PROMPT};
    const struct pam_message error = {PAM_ERROR_MSG, PROMPT};
    const struct pam_message info = {PAM_TEXT_INFO, PROMPT};
    const struct pam_message radio = {PAM_RADIO_TYPE, PROMPT};
    const struct pam_message binary = {PAM_BINARY_PROMPT, PROMPT};
    const struct pam_message unknown = {INT_MAX, PROMPT};
    const struct pam_message null_text = {PAM_PROMPT_ECHO_OFF, NULL};
    const struct pam_message empty_text = {PAM_PROMPT_ECHO_OFF, ""};
    const struct pam_message wrong_text = {PAM_PROMPT_ECHO_OFF, PROMPT ":"};
    const struct pam_message *pair[] = {&prompt, &prompt};
    const struct {
        const char *test;
        int count;
        const struct pam_message *message;
    } requests[] = {
        {"negative count", -1, &prompt},
        {"empty batch", 0, &prompt},
        {"multiple messages", 2, &prompt},
        {"missing message", 1, NULL},
        {"visible prompt", 1, &echo_on},
        {"error message", 1, &error},
        {"informational message", 1, &info},
        {"radio prompt", 1, &radio},
        {"binary prompt", 1, &binary},
        {"unknown message style", 1, &unknown},
        {"missing prompt text", 1, &null_text},
        {"empty prompt text", 1, &empty_text},
        {"wrong prompt text", 1, &wrong_text},
    };
    for (size_t i = 0; i < sizeof(requests) / sizeof(requests[0]); ++i) {
        struct input in = {password, 10, 0};
        pair[0] = requests[i].message;
        reject(requests[i].test, requests[i].count, pair, &in);
        reject("valid request after invalid request", 1, valid, &in);
    }

    unsigned char embedded_nul[10];
    memcpy(embedded_nul, password, sizeof(embedded_nul));
    embedded_nul[5] = '\0';
    const struct {
        const char *test;
        const unsigned char *password;
        size_t length;
    } invalid[] = {
        {"missing password", NULL, 10},
        {"empty password", password, 0},
        {"short password", password, 9},
        {"long password", password, sizeof(password)},
        {"embedded NUL", embedded_nul, sizeof(embedded_nul)},
    };
    for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i) {
        struct input in = {invalid[i].password, invalid[i].length, 0};
        reject(invalid[i].test, 1, valid, &in);
        in.password = password;
        in.length = 10;
        reject("valid request after invalid password", 1, valid, &in);
    }

    for (enum allocation_mode mode = FAIL_CALLOC; mode <= FAIL_MALLOC; ++mode) {
        const char *test = mode == FAIL_CALLOC ? "response allocation" : "password allocation";
        struct input in = {password, 10, 0};
        struct pam_response sentinel = {0};
        struct pam_response *out = &sentinel;
        allocation = mode;
        int status = answer(1, valid, &out, &in);
        allocation = ALLOCATE;
        check(status == PAM_BUF_ERR, test, "expected PAM_BUF_ERR");
        check(out == NULL, test, "expected no response");
        check(in.prompts == 2, test, "expected terminal prompt count");
        reject("valid request after allocation failure", 1, valid, &in);
    }

    struct input in = {password, 10, 0};
    reject("missing message array", 1, NULL, &in);
    reject("valid request after missing message array", 1, valid, &in);
    reject("missing input state", 1, valid, NULL);

    in.prompts = 0;
    check(answer(1, valid, NULL, &in) == PAM_CONV_ERR, "missing output", "expected PAM_CONV_ERR");
    check(in.prompts == 2, "missing output", "expected terminal prompt count");
    reject("valid request after missing output", 1, valid, &in);

    in.prompts = UINT_MAX;
    reject("saturated initial prompt count", 1, valid, &in);
    reject("valid request after saturated count", 1, valid, &in);
    return EXIT_SUCCESS;
}
