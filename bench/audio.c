/* VM-only silent playback benchmark. No ALSA library or actual sound output. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>
#include <sound/asound.h>

enum { RATE = 48000, CHANNELS = 2, PERIOD = 96, PERIODS = 4,
       BUFFER = PERIOD * PERIODS, FRAME_BYTES = CHANNELS * sizeof(int16_t) };

static void fail(const char *msg) {
    perror(msg);
    exit(1);
}

static void require(int ok, const char *msg) {
    if (!ok) {
        fprintf(stderr, "audio: %s\n", msg);
        exit(1);
    }
}

static uint64_t now_ns(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) fail("clock_gettime");
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

/* Refuse to open any device before checking the test VM and driver. */
static int open_dummy(void) {
    struct utsname uts;
    require(!uname(&uts) && !strncmp(uts.release, "7.4.", 4), "expected Linux 7.4");
    FILE *f = fopen("/proc/cmdline", "r");
    char word[256];
    int marker = 0;
    if (!f) fail("/proc/cmdline");
    while (fscanf(f, "%255s", word) == 1) {
        if (!strcmp(word, "nixith.test=1")) marker = 1;
    }
    fclose(f);
    require(marker, "expected a Nixith test VM");
    char link[PATH_MAX];
    require(realpath("/sys/class/sound/card0/device/driver", link) &&
            !strcmp(link, "/sys/bus/platform/drivers/snd_dummy"),
            "card 0 is not snd_dummy");
    int fd = open("/dev/snd/pcmC0D0p", O_WRONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) fail("open dummy PCM");
    struct snd_pcm_info info = {0};
    if (ioctl(fd, SNDRV_PCM_IOCTL_INFO, &info)) fail("PCM info");
    require(!info.card && !info.device && info.stream == SNDRV_PCM_STREAM_PLAYBACK &&
            !strcmp((char *)info.name, "Dummy PCM"), "expected Dummy PCM playback");
    return fd;
}

static void exact(struct snd_pcm_hw_params *hw, int key, unsigned value) {
    hw->intervals[key - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL] =
        (struct snd_interval){ .min = value, .max = value, .integer = 1 };
}

static void configure(int fd) {
    struct snd_pcm_hw_params hw = { .rmask = UINT_MAX };
    hw.masks[SNDRV_PCM_HW_PARAM_ACCESS].bits[0] = 1u << SNDRV_PCM_ACCESS_RW_INTERLEAVED;
    hw.masks[SNDRV_PCM_HW_PARAM_FORMAT].bits[0] = 1u << SNDRV_PCM_FORMAT_S16_LE;
    hw.masks[SNDRV_PCM_HW_PARAM_SUBFORMAT].bits[0] = 1u << SNDRV_PCM_SUBFORMAT_STD;
    for (int i = SNDRV_PCM_HW_PARAM_FIRST_INTERVAL; i <= SNDRV_PCM_HW_PARAM_LAST_INTERVAL; ++i)
        hw.intervals[i - SNDRV_PCM_HW_PARAM_FIRST_INTERVAL].max = UINT_MAX;
    exact(&hw, SNDRV_PCM_HW_PARAM_CHANNELS, CHANNELS);
    exact(&hw, SNDRV_PCM_HW_PARAM_RATE, RATE);
    exact(&hw, SNDRV_PCM_HW_PARAM_PERIOD_SIZE, PERIOD);
    exact(&hw, SNDRV_PCM_HW_PARAM_PERIODS, PERIODS);
    exact(&hw, SNDRV_PCM_HW_PARAM_BUFFER_SIZE, BUFFER);
    if (ioctl(fd, SNDRV_PCM_IOCTL_HW_PARAMS, &hw)) fail("PCM HW params");
    struct snd_pcm_sw_params sw = {
        .period_step = 1, .avail_min = PERIOD, .xfer_align = 1,
        .start_threshold = BUFFER, .stop_threshold = BUFFER,
    };
    if (ioctl(fd, SNDRV_PCM_IOCTL_SW_PARAMS, &sw)) fail("PCM SW params");
    if (ioctl(fd, SNDRV_PCM_IOCTL_PREPARE)) fail("PCM prepare");
}

static int state(int fd) {
    struct snd_pcm_status s;
    if (ioctl(fd, SNDRV_PCM_IOCTL_STATUS, &s)) fail("PCM status");
    return s.state;
}

int main(int argc, char **argv) {
    char *end;
    int forced = argc == 3 && !strcmp(argv[2], "--stall");
    require(argc == 2 || forced, "usage: audio SECONDS [--stall]");
    long seconds = strtol(argv[1], &end, 10);
    require(!*end && seconds >= 1 && seconds <= 600, "duration must be 1..600 seconds");
    alarm(seconds + 10);
    int fd = open_dummy();
    configure(fd);
    static const int16_t zeros[PERIOD * CHANNELS];
    unsigned long frames = 0, xruns = 0, recoveries = 0, last_underrun = 0;
    int injected = 0, recovering = 0;
    uint64_t start = now_ns(), deadline = start + seconds * 1000000000ULL;
    while (now_ns() < deadline) {
        if (forced && !injected && frames >= RATE / 10 && state(fd) == SNDRV_PCM_STATE_RUNNING) {
            /* Exceed the entire buffer duration. ALSA alone decides if an
               underrun has occurred. No artificial increment of xruns. */
            if (usleep(50000)) fail("stall");
            require(state(fd) == SNDRV_PCM_STATE_XRUN, "injected delay did not cause an XRUN");
            injected = 1;
        }
        ssize_t n = write(fd, zeros, sizeof(zeros));
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EPIPE) {
            require(state(fd) == SNDRV_PCM_STATE_XRUN, "EPIPE without ALSA XRUN");
            ++xruns;
            recovering = 1;
            last_underrun = frames;
            if (ioctl(fd, SNDRV_PCM_IOCTL_PREPARE)) fail("PCM recovery");
            continue;
        }
        if (n < 0) fail("PCM write");
        require(n > 0 && n % FRAME_BYTES == 0, "invalid PCM write");
        frames += n / FRAME_BYTES;
        if (recovering && frames - last_underrun >= BUFFER &&
            state(fd) == SNDRV_PCM_STATE_RUNNING) {
            ++recoveries;
            recovering = 0;
        }
    }
    uint64_t elapsed_us = (now_ns() - start) / 1000;
    require(!forced || (injected && xruns && recoveries == xruns &&
            frames - last_underrun >= BUFFER * 2), "did not resume after forced stall");
    if (ioctl(fd, SNDRV_PCM_IOCTL_DROP)) fail("PCM drop");
    if (close(fd)) fail("close PCM");
    printf("NIXITH-AUDIO seconds=%ld frames=%lu xruns=%lu recoveries=%lu forced=%d"
           " elapsed_us=%llu rate=%u period=%u buffer=%u\n",
           seconds, frames, xruns, recoveries, forced, (unsigned long long)elapsed_us,
           RATE, PERIOD, BUFFER);
    return 0;
}
