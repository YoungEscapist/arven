// Minimal xdg-shell client. A successful frame callback requires a mapped
// window and the compositor's event loop, not just a socket in the directory.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>
#include "xdg.h"

static struct wl_compositor *compositor;
static struct wl_shm *shm;
static struct xdg_wm_base *wm;
static int outputs, configured, painted;
static const int width = 400, height = 220;

static void ping(void *unused, struct xdg_wm_base *base, uint32_t serial) {
    (void)unused;
    xdg_wm_base_pong(base, serial);
}
static const struct xdg_wm_base_listener wm_listener = { .ping = ping };

static void registry_add(void *unused, struct wl_registry *registry, uint32_t id,
                         const char *name, uint32_t version) {
    (void)unused;
    assert(version >= 1);
    if (!strcmp(name, "wl_compositor"))
        compositor = wl_registry_bind(registry, id, &wl_compositor_interface, 1);
    if (!strcmp(name, "wl_shm"))
        shm = wl_registry_bind(registry, id, &wl_shm_interface, 1);
    if (!strcmp(name, "xdg_wm_base")) {
        wm = wl_registry_bind(registry, id, &xdg_wm_base_interface, 1);
        xdg_wm_base_add_listener(wm, &wm_listener, NULL);
    }
    if (!strcmp(name, "wl_output")) outputs++;
}
static void registry_remove(void *unused, struct wl_registry *registry, uint32_t id) {
    (void)unused; (void)registry; (void)id;
}
static const struct wl_registry_listener reg_listener = { registry_add, registry_remove };

static void configure(void *unused, struct xdg_surface *surface, uint32_t serial) {
    (void)unused;
    xdg_surface_ack_configure(surface, serial);
    configured = 1;
}
static const struct xdg_surface_listener surface_listener = { .configure = configure };

static void frame_done(void *unused, struct wl_callback *callback, uint32_t time) {
    (void)unused; (void)time;
    wl_callback_destroy(callback);
    painted++;
}
static const struct wl_callback_listener frame_listener = { .done = frame_done };

static void top_size(void *unused, struct xdg_toplevel *top, int32_t w, int32_t h,
                     struct wl_array *states) {
    (void)unused; (void)top; (void)w; (void)h; (void)states;
}
static void close_top(void *unused, struct xdg_toplevel *top) {
    (void)unused; (void)top;
    exit(1);
}
static const struct xdg_toplevel_listener top_listener = {
    .configure = top_size, .close = close_top
};

static uint64_t monotonic_ns(void) {
    struct timespec ts;
    assert(clock_gettime(CLOCK_MONOTONIC, &ts) == 0);
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static void released(void *available, struct wl_buffer *buffer) {
    (void)buffer;
    *(int *)available = 1;
}
static const struct wl_buffer_listener listener = { .release = released };

int main(int argc, char **argv) {
    int sample = argc == 2 && !strcmp(argv[1], "--pacing");
    if (argc != 1 && !sample) return 2;
    assert(getuid() == 1000 && geteuid() == 1000);
    alarm(9);
    struct wl_display *display = NULL;
    for (int i = 0; i < 100 && !display; i++) {
        display = wl_display_connect(NULL);
        if (!display) usleep(30000);
    }
    if (!display) { perror("Wayland connection"); return 1; }
    struct wl_registry *registry = wl_display_get_registry(display);
    wl_registry_add_listener(registry, &reg_listener, NULL);
    assert(wl_display_roundtrip(display) >= 0);
    assert(wm && shm && compositor && outputs > 0);
    struct wl_surface *surface = wl_compositor_create_surface(compositor);
    struct xdg_surface *xdg = xdg_wm_base_get_xdg_surface(wm, surface);
    xdg_surface_add_listener(xdg, &surface_listener, NULL);
    struct xdg_toplevel *top = xdg_surface_get_toplevel(xdg);
    xdg_toplevel_add_listener(top, &top_listener, NULL);
    xdg_toplevel_set_title(top, "NixithOS Next");
    xdg_toplevel_set_app_id(top, "org.nixith.session-probe");
    wl_surface_commit(surface);
    while (!configured) assert(wl_display_dispatch(display) >= 0);

    const int size = width * height * 4;
    int fd = memfd_create("nixith-frame", MFD_CLOEXEC);
    const int bytes = sample ? 2 * size : size;
    assert(fd >= 0 && ftruncate(fd, bytes) == 0);
    uint32_t *data = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    assert(data != MAP_FAILED);
    for (int y = 0; y < height; y++) {
        for (int x = 0; x < width; x++) {
            int u = x - 128, v = y - 50;
            int mark = u >= 0 && u < 144 && v >= 0 && v < 120 &&
                    (u < 24 || u >= 120 || abs(u - v - 12) < 14);
            data[y * width + x] = mark ? 0x00ef9a4f : 0x001b1a1f;
            if (sample)
                data[width * height + y * width + x] = mark ? 0x00a9b78f : 0x001b1a1f;
        }
    }
    struct wl_shm_pool *pool = wl_shm_create_pool(shm, fd, bytes);
    struct wl_buffer *buffers[2] = {NULL, NULL};
    int available[] = {1, 1};
    for (int i = 0; i <= sample; ++i) {
        buffers[i] = wl_shm_pool_create_buffer(pool, i * size, width, height,
                                              width * 4, WL_SHM_FORMAT_XRGB8888);
        wl_buffer_add_listener(buffers[i], &listener, &available[i]);
    }
    wl_shm_pool_destroy(pool);
    close(fd);
    enum { SAMPLES = 240 };
    uint64_t intervals[SAMPLES], previous = 0;
    for (int i = 0; i <= sample * SAMPLES; ++i) {
        int index = i & 1;
        while (!available[index]) assert(wl_display_dispatch(display) >= 0);
        available[index] = 0;
        struct wl_callback *frame = wl_surface_frame(surface);
        wl_callback_add_listener(frame, &frame_listener, NULL);
        wl_surface_attach(surface, buffers[index], 0, 0);
        wl_surface_damage(surface, 0, 0, width, height);
        wl_surface_commit(surface);
        while (painted <= i) assert(wl_display_dispatch(display) >= 0);
        uint64_t stamp = monotonic_ns();
        if (i) intervals[i - 1] = stamp - previous;
        previous = stamp;
    }
    if (sample) {
        printf("NIXITH-INTERVALS");
        for (int i = 0; i < SAMPLES; ++i)
            printf(" %llu", (unsigned long long)intervals[i]);
        putchar('\n');
    }
    struct timespec now;
    assert(clock_gettime(CLOCK_BOOTTIME, &now) == 0);
    printf("NIXITH-FRAME uid=%d outputs=%d frames=%d boot=%lld.%09ld\n",
           (int)getuid(), outputs, painted, (long long)now.tv_sec, now.tv_nsec);
    xdg_toplevel_destroy(top);
    xdg_surface_destroy(xdg);
    wl_surface_destroy(surface);
    for (int i = 0; i <= sample; ++i) wl_buffer_destroy(buffers[i]);
    xdg_wm_base_destroy(wm);
    wl_shm_destroy(shm);
    wl_compositor_destroy(compositor);
    wl_registry_destroy(registry);
    assert(wl_display_roundtrip(display) >= 0);
    wl_display_disconnect(display);
    munmap(data, bytes);
    return 0;
}
