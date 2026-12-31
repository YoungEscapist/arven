#define _GNU_SOURCE
#include <arpa/inet.h>
#include <cairo.h>
#include <errno.h>
#include <ifaddrs.h>
#include <limits.h>
#include <net/if.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <wayland-client.h>

#include "layer.h"

enum { PANEL_HEIGHT = 56, CURSOR_SIZE = 28, BUTTON_TOP = 11, BUTTON_BOTTOM = 45 };
enum action { NONE, TERMINAL, FILES, EDITOR, CONSOLE };

struct button {
    enum action action;
    const char *label;
    const char *argument;
    int x;
    int width;
};

static const struct button buttons[] = {
    { TERMINAL, "Terminal", "terminal", 171, 107 },
    { FILES,    "Files",    "files",    286, 88 },
    { EDITOR,   "Editor",   "editor",   382, 93 },
    { CONSOLE,  "Console",  "exit",    -132, 112 },
};

struct buffer {
    struct wl_buffer *proxy;
    unsigned char *data;
    size_t size;
    int width, height, stride;
    bool busy;
};

struct app;

struct layer {
    struct app *app;
    struct wl_surface *surface;
    struct zwlr_layer_surface_v1 *role;
    struct buffer buffers[2];
    int width, height;
    bool panel, dirty;
};

struct app {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_compositor *compositor;
    struct wl_shm *shm;
    struct zwlr_layer_shell_v1 *shell;
    struct wl_seat *seat;
    struct wl_pointer *pointer;
    uint32_t seat_id;
    struct wl_surface *cursor_surface;
    struct buffer cursor_buffer;
    struct layer panel, background;
    enum action hovered, pressed;
    double pointer_x, pointer_y;
    bool panel_focus, cursor_attached, network_up, running, failed;
    char address[INET6_ADDRSTRLEN], clock[6];
    time_t next_network_poll;
};

struct point { double x, y; };

static void color(cairo_t *cr, unsigned rgb, double alpha)
{
    cairo_set_source_rgba(cr, (rgb >> 16) / 255.0, ((rgb >> 8) & 255) / 255.0,
                          (rgb & 255) / 255.0, alpha);
}

static void stop(cairo_pattern_t *pattern, double offset, unsigned rgb, double alpha)
{
    cairo_pattern_add_color_stop_rgba(pattern, offset, (rgb >> 16) / 255.0,
                                      ((rgb >> 8) & 255) / 255.0,
                                      (rgb & 255) / 255.0, alpha);
}

static void rectangle(cairo_t *cr, double x, double y, double w, double h, unsigned rgb)
{
    cairo_rectangle(cr, x, y, w, h);
    color(cr, rgb, 1);
    cairo_fill(cr);
}

static void rounded(cairo_t *cr, double x, double y, double w, double h, double r)
{
    const double half_pi = 1.5707963267948966;
    cairo_new_sub_path(cr);
    cairo_arc(cr, x + w - r, y + r, r, -half_pi, 0);
    cairo_arc(cr, x + w - r, y + h - r, r, 0, half_pi);
    cairo_arc(cr, x + r, y + h - r, r, half_pi, 2 * half_pi);
    cairo_arc(cr, x + r, y + r, r, 2 * half_pi, 3 * half_pi);
    cairo_close_path(cr);
}

static void text(cairo_t *cr, double x, double y, double size, bool bold,
                 unsigned rgb, const char *value)
{
    cairo_select_font_face(cr, "DejaVu Sans Mono", CAIRO_FONT_SLANT_NORMAL,
                           bold ? CAIRO_FONT_WEIGHT_BOLD : CAIRO_FONT_WEIGHT_NORMAL);
    cairo_set_font_size(cr, size);
    color(cr, rgb, 1);
    cairo_move_to(cr, x, y);
    cairo_show_text(cr, value);
}

static void polygon(cairo_t *cr, const struct point *points, size_t count)
{
    cairo_move_to(cr, points[0].x, points[0].y);
    for (size_t i = 1; i < count; ++i)
        cairo_line_to(cr, points[i].x, points[i].y);
    cairo_close_path(cr);
}

static void segment(cairo_t *cr, double x1, double y1, double x2, double y2)
{
    cairo_move_to(cr, x1, y1);
    cairo_line_to(cr, x2, y2);
}

static void mark(cairo_t *cr)
{
    const struct point ribbon[] = {
        { 0, 4 }, { 5, 1 }, { 16, 11 }, { 16, 4 }, { 21, 1 },
        { 21, 17 }, { 16, 20 }, { 5, 10 }, { 5, 17 }, { 0, 20 },
    };
    polygon(cr, ribbon, sizeof(ribbon) / sizeof(*ribbon));
    color(cr, 0x94efd0, 1);
    cairo_fill(cr);
    color(cr, 0xe2fb9f, 1);
    segment(cr, 23, 18, 27, 16);
    cairo_set_line_width(cr, 1.4);
    cairo_stroke(cr);
}

static void icon(cairo_t *cr, enum action action, double x, double y, unsigned rgb)
{
    cairo_save(cr);
    cairo_translate(cr, x, y);
    cairo_set_line_width(cr, 1.25);
    cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
    cairo_set_line_cap(cr, CAIRO_LINE_CAP_ROUND);
    color(cr, rgb, 1);

    switch (action) {
    case TERMINAL:
        rounded(cr, 0, 1, 15, 11, 2);
        cairo_move_to(cr, 3.5, 4);
        cairo_line_to(cr, 6, 6.5);
        cairo_line_to(cr, 3.5, 9);
        segment(cr, 8, 9, 11.5, 9);
        break;
    case FILES:
        cairo_move_to(cr, 1, 11.5);
        cairo_line_to(cr, 1, 1.5);
        cairo_line_to(cr, 6, 1.5);
        cairo_line_to(cr, 8, 3.5);
        cairo_line_to(cr, 14, 3.5);
        cairo_line_to(cr, 14, 11.5);
        cairo_close_path(cr);
        break;
    case EDITOR:
        cairo_move_to(cr, 1, 7);
        cairo_line_to(cr, 1, 12.5);
        cairo_line_to(cr, 12.5, 12.5);
        cairo_line_to(cr, 12.5, 8);
        cairo_move_to(cr, 5, 8.5);
        cairo_line_to(cr, 5.5, 5.5);
        cairo_line_to(cr, 11.2, 0.5);
        cairo_line_to(cr, 13.5, 3);
        cairo_line_to(cr, 7.8, 8);
        cairo_close_path(cr);
        break;
    case CONSOLE:
        cairo_move_to(cr, 7.5, 1);
        cairo_line_to(cr, 0.5, 1);
        cairo_line_to(cr, 0.5, 12);
        cairo_line_to(cr, 7.5, 12);
        segment(cr, 5, 6.5, 14, 6.5);
        cairo_move_to(cr, 10.5, 3);
        cairo_line_to(cr, 14, 6.5);
        cairo_line_to(cr, 10.5, 10);
        break;
    case NONE:
        break;
    }
    cairo_stroke(cr);
    cairo_restore(cr);
}

static int button_x(const struct button *button, int width)
{
    return button->x < 0 ? width + button->x : button->x;
}

static bool button_visible(const struct button *button, int width)
{
    if (button->action == CONSOLE)
        return button_x(button, width) >= 0;
    return button_x(button, width) + button->width + 12 <= width - 132;
}

static void draw_panel(cairo_t *cr, int width, int height, const struct app *app)
{
    cairo_pattern_t *gradient = cairo_pattern_create_linear(0, 0, width, height);
    stop(gradient, 0, 0x121e29, 1);
    stop(gradient, 1, 0x101a22, 1);
    cairo_set_source(cr, gradient);
    cairo_paint(cr);
    cairo_pattern_destroy(gradient);
    rectangle(cr, 0, height - 1, width, 1, 0x2d4d55);
    rectangle(cr, 20, height - 1, 122, 1, 0x6bbfa7);

    if (width >= 286) {
        cairo_save(cr);
        cairo_translate(cr, 21, 17);
        mark(cr);
        cairo_restore(cr);
        text(cr, 56, 34, 16, true, 0xe5f2ee, "NixithOS");
        rectangle(cr, 150, 16, 1, 24, 0x32444b);
    }

    for (size_t i = 0; i < sizeof(buttons) / sizeof(*buttons); ++i) {
        const struct button *button = &buttons[i];
        if (!button_visible(button, width))
            continue;

        int x = button_x(button, width);
        bool hovered = app->hovered == button->action;
        bool pressed = hovered && app->pressed == button->action;
        bool session = button->action == CONSOLE;
        unsigned fill = session ? 0x242c2c : 0x1a2832;
        unsigned border = session ? 0x49534a : 0x30414d;
        unsigned accent = session ? 0xdfedab : 0xa3d8d1;
        if (hovered) {
            fill = pressed ? 0x3a6460 : 0x284747;
            border = pressed ? 0xb8efc7 : 0x75b9ad;
            accent = 0xecfbd6;
        }
        rounded(cr, x + 0.5, BUTTON_TOP + 0.5, button->width - 1,
                BUTTON_BOTTOM - BUTTON_TOP - 1, 7);
        color(cr, fill, 1);
        cairo_fill_preserve(cr);
        color(cr, border, 1);
        cairo_set_line_width(cr, 1);
        cairo_stroke(cr);
        icon(cr, button->action, x + 11, 21.5, accent);
        text(cr, x + 34, 33, 13, false, hovered ? 0xf0fbf4 : 0xd7e6e5, button->label);
    }

    if (width >= 740) {
        int x = width - 384;
        if (width >= 820) {
            const unsigned dot = app->network_up ? 0xa5ebc3 : 0xe2af82;
            cairo_arc(cr, x + 5, 28, 6, 0, 6.283185307179586);
            color(cr, dot, 0.18);
            cairo_fill(cr);
            cairo_arc(cr, x + 5, 28, 3, 0, 6.283185307179586);
            color(cr, dot, 1);
            cairo_fill(cr);
            text(cr, x + 19, 23, 10, true, 0xa9c2c4, "Ethernet");
            char address[23];
            if (strlen(app->address) >= sizeof(address))
                snprintf(address, sizeof(address), "%.17s...", app->address);
            else
                snprintf(address, sizeof(address), "%s", app->address);
            text(cr, x + 19, 39, 12, false,
                 app->network_up ? 0xe4eeed : 0xd1b7a3, address);
            rectangle(cr, width - 208, 16, 1, 24, 0x32444b);
        }
        text(cr, width - 192, 34, 15, true, 0xe5f2ee, app->clock);
    }
}

static struct point offset(struct point p, double dx, double dy)
{
    return (struct point){p.x + dx, p.y + dy};
}

static void draw_emblem(cairo_t *cr)
{
    const struct point silhouette[] = {
        { 0, 0 }, { 57, 0 }, { 190, 144 }, { 190, 0 }, { 247, 0 },
        { 247, 250 }, { 190, 250 }, { 57, 105 }, { 57, 250 }, { 0, 250 },
    };
    const struct point crossbar[] = { {57, 0}, {190, 144}, {190, 250}, {57, 105} };
    const int edges[] = { 0, 1, 2, 3, 4, 7 };
    const unsigned edge_colors[] = { 0x7ce0bb, 0x438886, 0x34716f,
                                     0xa1ebad, 0x2d6469, 0x245157 };

    cairo_save(cr);
    cairo_translate(cr, 789, 234);
    const cairo_matrix_t shear = { 1.12, 0.29, 0, 1, 0, 0 };
    cairo_transform(cr, &shear);

    cairo_save(cr);
    cairo_translate(cr, 50, -56);
    polygon(cr, silhouette, sizeof(silhouette) / sizeof(*silhouette));
    color(cr, 0x387671, 1);
    cairo_fill(cr);
    cairo_restore(cr);

    for (size_t face = 0; face < sizeof(edges) / sizeof(*edges); ++face) {
        int i = edges[face];
        struct point a = silhouette[i], b = silhouette[i + 1];
        const struct point quad[] = { a, b, offset(b, 50, -56), offset(a, 50, -56) };
        polygon(cr, quad, sizeof(quad) / sizeof(*quad));
        color(cr, edge_colors[face], 1);
        cairo_fill_preserve(cr);
        color(cr, 0xb3f4bf, 0.32);
        cairo_set_line_width(cr, 0.8);
        cairo_stroke(cr);
    }

    cairo_pattern_t *fill = cairo_pattern_create_linear(35, 10, 190, 250);
    stop(fill, 0, 0x64bfab, 1);
    stop(fill, 0.47, 0x377f80, 1);
    stop(fill, 1, 0x225661, 1);
    polygon(cr, silhouette, sizeof(silhouette) / sizeof(*silhouette));
    cairo_set_source(cr, fill);
    cairo_fill_preserve(cr);
    color(cr, 0x9addc0, 0.60);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);
    cairo_pattern_destroy(fill);

    polygon(cr, crossbar, sizeof(crossbar) / sizeof(*crossbar));
    fill = cairo_pattern_create_linear(72, 10, 179, 230);
    stop(fill, 0, 0x1d5260, 1);
    stop(fill, 0.48, 0x2f7376, 1);
    stop(fill, 1, 0x56aa98, 1);
    cairo_set_source(cr, fill);
    cairo_fill(cr);
    cairo_pattern_destroy(fill);

    color(cr, 0xb9f9cb, 0.46);
    segment(cr, 57, 0, 190, 144);
    segment(cr, 190, 0, 190, 250);
    segment(cr, 57, 105, 57, 250);
    segment(cr, 0, 250, 57, 250);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);

    color(cr, 0xb7ecab, 0.28);
    for (int line = 8; line <= 24; line += 8)
        segment(cr, 190 + line, 0, 240 + line, -56);
    segment(cr, 247, 28, 297, -28);
    segment(cr, 247, 39, 297, -17);
    cairo_stroke(cr);
    cairo_restore(cr);
}

static void draw_key(cairo_t *cr, double x, double y, int width, const char *label)
{
    rounded(cr, x + 0.5, y + 0.5, width - 1, 25, 4);
    color(cr, 0x16323b, 1);
    cairo_fill_preserve(cr);
    color(cr, 0x335760, 1);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);
    text(cr, x + 9, y + 18, 12, true, 0xc3ebd5, label);
}

static void draw_background(cairo_t *cr, int width, int height)
{
    cairo_pattern_t *gradient = cairo_pattern_create_linear(0, 0, width, height);
    stop(gradient, 0, 0x122432, 1);
    stop(gradient, 1, 0x102e35, 1);
    cairo_set_source(cr, gradient);
    cairo_paint(cr);
    cairo_pattern_destroy(gradient);

    double sx = width / 1280.0, sy = height / 720.0;
    double scale = sx < sy ? sx : sy;
    cairo_translate(cr, (width - 1280 * scale) / 2, (height - 720 * scale) / 2);
    cairo_scale(cr, scale, scale);
    gradient = cairo_pattern_create_radial(969, 379, 17, 969, 379, 545);
    stop(gradient, 0, 0x3d8f81, 0.66);
    stop(gradient, 0.56, 0x225d60, 0.29);
    stop(gradient, 1, 0x1b3d48, 0);
    cairo_set_source(cr, gradient);
    cairo_paint(cr);
    cairo_pattern_destroy(gradient);

    const struct point lower[] = { {-400, 602}, {534, 695}, {990, 510},
                                  {1570, 557}, {1570, 1100}, {-400, 1100} };
    polygon(cr, lower, sizeof(lower) / sizeof(*lower));
    color(cr, 0x0b1c29, 0.46);
    cairo_fill_preserve(cr);
    color(cr, 0x649b94, 0.17);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);
    const struct point upper[] = { {523, -200}, {1700, -200}, {1700, 192},
                                  {1141, 129}, {729, 185} };
    polygon(cr, upper, sizeof(upper) / sizeof(*upper));
    color(cr, 0x294959, 0.20);
    cairo_fill_preserve(cr);
    color(cr, 0x649b94, 0.14);
    cairo_stroke(cr);

    for (int y = 124; y <= 628; y += 24) {
        for (int x = 592; x <= 1240; x += 24) {
            double dx = (x - 930) / 410.0, dy = (y - 370) / 350.0;
            double alpha = 0.29 - 0.13 * (dx * dx + dy * dy);
            color(cr, 0x8bc4b9, alpha > 0 ? alpha : 0);
            cairo_rectangle(cr, x, y, 1.15, 1.15);
            cairo_fill(cr);
        }
    }

    const struct point orbit[] = { {642, 472}, {912, 308}, {1195, 459}, {924, 624} };
    const struct point orbit_outer[] = { {613, 475}, {908, 295}, {1224, 463}, {930, 643} };
    polygon(cr, orbit_outer, sizeof(orbit_outer) / sizeof(*orbit_outer));
    color(cr, 0x7eaa9b, 0.24);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);
    polygon(cr, orbit, sizeof(orbit) / sizeof(*orbit));
    color(cr, 0x112f37, 0.57);
    cairo_fill_preserve(cr);
    color(cr, 0x83c3b0, 0.45);
    cairo_stroke(cr);
    color(cr, 0x62a19a, 0.25);
    segment(cr, 697, 439, 982, 590);
    segment(cr, 750, 407, 1035, 558);
    segment(cr, 804, 374, 1089, 526);
    segment(cr, 858, 342, 1143, 493);
    segment(cr, 700, 503, 970, 339);
    segment(cr, 755, 534, 1026, 370);
    segment(cr, 812, 564, 1083, 400);
    segment(cr, 868, 594, 1138, 430);
    cairo_stroke(cr);

    draw_emblem(cr);

    color(cr, 0xd3efa3, 0.80);
    segment(cr, 642, 472, 663, 459);
    segment(cr, 642, 472, 664, 484);
    segment(cr, 1195, 459, 1174, 448);
    segment(cr, 1195, 459, 1174, 472);
    cairo_stroke(cr);
    rectangle(cr, 1184, 203, 5, 5, 0xd3efa3);
    color(cr, 0x9bdbbe, 0.5);
    segment(cr, 1172, 205.5, 1152, 205.5);
    segment(cr, 1186.5, 219, 1186.5, 238);
    cairo_stroke(cr);

    rectangle(cr, 83, 230, 34, 2, 0xd5efa4);
    rectangle(cr, 123, 230, 116, 2, 0x365660);
    text(cr, 77, 322, 74, true, 0xe5f3ed, "NixithOS");
    text(cr, 78, 397, 74, false, 0x9ef0ce, "Next");

    draw_key(cr, 83, 482, 54, "Super");
    text(cr, 144, 500, 12, false, 0x79a6a8, "+");
    draw_key(cr, 158, 482, 56, "Enter");
    text(cr, 235, 500, 13, false, 0xb4ccd0, "Open terminal");

    draw_key(cr, 83, 521, 54, "Super");
    text(cr, 144, 539, 12, false, 0x79a6a8, "+");
    draw_key(cr, 158, 521, 28, "Q");
    text(cr, 235, 539, 13, false, 0xb4ccd0, "Close window");

    draw_key(cr, 83, 560, 40, "F12");
    text(cr, 235, 578, 13, false, 0xb4ccd0, "Return to console");
}


static void release_buffer(void *data, struct wl_buffer *proxy)
{
    (void)proxy;
    ((struct buffer *)data)->busy = false;
}

static const struct wl_buffer_listener buffer_listener = { .release = release_buffer };

static void free_buffer(struct buffer *buffer)
{
    if (buffer->proxy)
        wl_buffer_destroy(buffer->proxy);
    if (buffer->data)
        munmap(buffer->data, buffer->size);
    *buffer = (struct buffer){0};
}

static bool allocate_buffer(struct app *app, struct buffer *buffer, int w, int h,
                            uint32_t format)
{
    cairo_format_t cairo_format = format == WL_SHM_FORMAT_XRGB8888
                                 ? CAIRO_FORMAT_RGB24 : CAIRO_FORMAT_ARGB32;
    int stride = cairo_format_stride_for_width(cairo_format, w);
    if (stride <= 0 || h <= 0 || h > INT32_MAX / stride) {
        errno = EOVERFLOW;
        return false;
    }

    int size = h * stride;
    int fd = memfd_create("nixith-desktop", MFD_CLOEXEC);
    if (fd < 0)
        return false;
    if (ftruncate(fd, size) < 0) {
        close(fd);
        return false;
    }
    void *data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (data == MAP_FAILED) {
        close(fd);
        return false;
    }

    struct wl_shm_pool *pool = wl_shm_create_pool(app->shm, fd, size);
    close(fd);
    if (!pool) {
        munmap(data, size);
        return false;
    }
    struct wl_buffer *proxy = wl_shm_pool_create_buffer(pool, 0, w, h, stride, format);
    wl_shm_pool_destroy(pool);
    if (!proxy) {
        munmap(data, size);
        return false;
    }
    *buffer = (struct buffer){
        .proxy = proxy, .data = data, .size = (size_t)size, .width = w,
        .height = h, .stride = stride,
    };
    wl_buffer_add_listener(proxy, &buffer_listener, buffer);
    return true;
}

static void commit_buffer(struct wl_surface *surface, struct buffer *buffer)
{
    buffer->busy = true;
    wl_surface_attach(surface, buffer->proxy, 0, 0);
    wl_surface_damage(surface, 0, 0, buffer->width, buffer->height);
    wl_surface_commit(surface);
}

static bool paint_layer(struct layer *layer)
{
    if (!layer->surface || !layer->dirty || !layer->width || !layer->height)
        return true;

    struct buffer *buffer = NULL;
    for (size_t i = 0; i < sizeof(layer->buffers) / sizeof(*layer->buffers); ++i) {
        if (!layer->buffers[i].busy) {
            buffer = &layer->buffers[i];
            break;
        }
    }
    if (!buffer)
        return true;

    if (buffer->width != layer->width || buffer->height != layer->height) {
        free_buffer(buffer);
        if (!allocate_buffer(layer->app, buffer, layer->width, layer->height,
                             WL_SHM_FORMAT_XRGB8888))
            return false;
    }

    cairo_surface_t *image = cairo_image_surface_create_for_data(
        buffer->data, CAIRO_FORMAT_RGB24, buffer->width, buffer->height, buffer->stride);
    cairo_t *cr = cairo_create(image);
    if (layer->panel)
        draw_panel(cr, layer->width, layer->height, layer->app);
    else
        draw_background(cr, layer->width, layer->height);
    cairo_status_t status = cairo_status(cr);
    cairo_destroy(cr);
    cairo_surface_flush(image);
    cairo_surface_destroy(image);
    if (status != CAIRO_STATUS_SUCCESS) {
        fprintf(stderr, "desk-panel: %s\n", cairo_status_to_string(status));
        errno = EIO;
        return false;
    }

    commit_buffer(layer->surface, buffer);
    layer->dirty = false;
    return true;
}

static bool create_cursor(struct app *app)
{
    app->cursor_surface = wl_compositor_create_surface(app->compositor);
    if (!app->cursor_surface || !allocate_buffer(app, &app->cursor_buffer,
                                                CURSOR_SIZE, CURSOR_SIZE,
                                                WL_SHM_FORMAT_ARGB8888))
        return false;

    cairo_surface_t *image = cairo_image_surface_create_for_data(
        app->cursor_buffer.data, CAIRO_FORMAT_ARGB32, CURSOR_SIZE, CURSOR_SIZE,
        app->cursor_buffer.stride);
    cairo_t *cr = cairo_create(image);
    const struct point arrow[] = {
        {3, 2}, {3, 20}, {8, 15}, {12, 23}, {15.5, 21}, {11.6, 13}, {18, 13},
    };
    polygon(cr, arrow, sizeof(arrow) / sizeof(*arrow));
    color(cr, 0xf3fbf9, 1);
    cairo_fill_preserve(cr);
    color(cr, 0x142229, 1);
    cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
    cairo_set_line_width(cr, 1.5);
    cairo_stroke(cr);
    cairo_status_t status = cairo_status(cr);
    cairo_destroy(cr);
    cairo_surface_flush(image);
    cairo_surface_destroy(image);
    if (status != CAIRO_STATUS_SUCCESS) {
        errno = EIO;
        return false;
    }
    return true;
}

static enum action action_at(const struct app *app)
{
    if (!app->panel_focus || app->pointer_y < BUTTON_TOP || app->pointer_y >= BUTTON_BOTTOM)
        return NONE;

    int width = app->panel.width;
    for (size_t i = 0; i < sizeof(buttons) / sizeof(*buttons); ++i) {
        const struct button *button = &buttons[i];
        int x = button_x(button, width);
        if (button_visible(button, width) && app->pointer_x >= x &&
            app->pointer_x < x + button->width)
            return button->action;
    }
    return NONE;
}

static void update_hover(struct app *app)
{
    enum action hovered = action_at(app);
    if (hovered != app->hovered) {
        app->hovered = hovered;
        app->panel.dirty = true;
    }
}

static void launch(enum action action)
{
    extern char **environ;
    const char *path = "/bin/desk-action";
    for (size_t i = 0; i < sizeof(buttons) / sizeof(*buttons); ++i) {
        if (buttons[i].action != action)
            continue;
        char *const argv[] = { (char *)path, (char *)buttons[i].argument, NULL };
        pid_t child;
        int result = posix_spawn(&child, path, NULL, NULL, argv, environ);
        if (result != 0)
            fprintf(stderr, "desk-panel: %s %s: %s\n",
                    path, buttons[i].argument, strerror(result));
        break;
    }
}

static void pointer_enter(void *data, struct wl_pointer *pointer, uint32_t serial,
                          struct wl_surface *surface, wl_fixed_t x, wl_fixed_t y)
{
    struct app *app = data;
    app->panel_focus = surface == app->panel.surface;
    app->pointer_x = wl_fixed_to_double(x);
    app->pointer_y = wl_fixed_to_double(y);
    if (app->panel_focus && app->cursor_surface) {
        wl_pointer_set_cursor(pointer, serial, app->cursor_surface, 3, 2);
        // Attach once. Later enters can use the same immutable cursor image.
        if (!app->cursor_attached) {
            commit_buffer(app->cursor_surface, &app->cursor_buffer);
            app->cursor_attached = true;
        }
    }
    update_hover(app);
}

static void pointer_leave(void *data, struct wl_pointer *pointer, uint32_t serial,
                          struct wl_surface *surface)
{
    (void)pointer;
    (void)serial;
    (void)surface;
    struct app *app = data;
    app->panel_focus = false;
    app->pressed = NONE;
    update_hover(app);
}

static void pointer_motion(void *data, struct wl_pointer *pointer, uint32_t stamp,
                           wl_fixed_t x, wl_fixed_t y)
{
    (void)pointer;
    (void)stamp;
    struct app *app = data;
    app->pointer_x = wl_fixed_to_double(x);
    app->pointer_y = wl_fixed_to_double(y);
    update_hover(app);
}

static void pointer_button(void *data, struct wl_pointer *pointer, uint32_t serial,
                           uint32_t stamp, uint32_t button, uint32_t state)
{
    (void)pointer;
    (void)serial;
    (void)stamp;
    struct app *app = data;
    const uint32_t left_button = 0x110;  // BTN_LEFT from the Linux input ABI.
    if (button != left_button)
        return;

    if (state == WL_POINTER_BUTTON_STATE_PRESSED) {
        app->pressed = app->hovered;
        if (app->pressed != NONE)
            app->panel.dirty = true;
    } else if (app->pressed != NONE) {
        if (app->pressed == app->hovered)
            launch(app->pressed);
        app->pressed = NONE;
        app->panel.dirty = true;
    }
}

static void pointer_axis(void *data, struct wl_pointer *pointer, uint32_t stamp,
                         uint32_t axis, wl_fixed_t value)
{
    (void)data;
    (void)pointer;
    (void)stamp;
    (void)axis;
    (void)value;
}

static const struct wl_pointer_listener pointer_listener = {
    .enter = pointer_enter, .leave = pointer_leave, .motion = pointer_motion,
    .button = pointer_button, .axis = pointer_axis,
};

static void drop_pointer(struct app *app)
{
    if (!app->pointer)
        return;
    if (wl_pointer_get_version(app->pointer) >= WL_POINTER_RELEASE_SINCE_VERSION)
        wl_pointer_release(app->pointer);
    else
        wl_pointer_destroy(app->pointer);
    app->pointer = NULL;
    app->panel_focus = false;
    app->pressed = NONE;
    update_hover(app);
}

static void seat_capabilities(void *data, struct wl_seat *seat, uint32_t capabilities)
{
    struct app *app = data;
    if (capabilities & WL_SEAT_CAPABILITY_POINTER) {
        if (!app->pointer) {
            app->pointer = wl_seat_get_pointer(seat);
            if (app->pointer)
                wl_pointer_add_listener(app->pointer, &pointer_listener, app);
        }
    } else {
        drop_pointer(app);
    }
}

static void seat_name(void *data, struct wl_seat *seat, const char *name)
{
    (void)data;
    (void)seat;
    (void)name;
}

static const struct wl_seat_listener seat_listener = {
    .capabilities = seat_capabilities, .name = seat_name,
};

static void registry_add(void *data, struct wl_registry *registry, uint32_t id,
                         const char *name, uint32_t version)
{
    struct app *app = data;
    if (!strcmp(name, wl_compositor_interface.name))
        app->compositor = wl_registry_bind(registry, id, &wl_compositor_interface, 1);
    else if (!strcmp(name, wl_shm_interface.name))
        app->shm = wl_registry_bind(registry, id, &wl_shm_interface, 1);
    else if (!strcmp(name, zwlr_layer_shell_v1_interface.name))
        app->shell = wl_registry_bind(registry, id, &zwlr_layer_shell_v1_interface,
                                      version < 3 ? version : 3);
    else if (!strcmp(name, wl_seat_interface.name) && !app->seat) {
        app->seat = wl_registry_bind(registry, id, &wl_seat_interface,
                                     version < 3 ? version : 3);
        if (app->seat) {
            app->seat_id = id;
            wl_seat_add_listener(app->seat, &seat_listener, app);
        }
    }
}

static void registry_remove(void *data, struct wl_registry *registry, uint32_t id)
{
    (void)registry;
    struct app *app = data;
    if (app->seat && app->seat_id == id) {
        drop_pointer(app);
        wl_seat_destroy(app->seat);
        app->seat = NULL;
    }
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_add, .global_remove = registry_remove,
};

static void layer_configure(void *data, struct zwlr_layer_surface_v1 *role,
                            uint32_t serial, uint32_t w, uint32_t h)
{
    struct layer *layer = data;
    zwlr_layer_surface_v1_ack_configure(role, serial);
    if (w > INT_MAX || h > INT_MAX) {
        layer->app->failed = true;
        layer->app->running = false;
        return;
    }

    int width = w ? (int)w : (layer->width ? layer->width : 1280);
    int height = h ? (int)h : (layer->height ? layer->height : layer->panel ? PANEL_HEIGHT : 720);
    if (width != layer->width || height != layer->height) {
        layer->width = width;
        layer->height = height;
        layer->dirty = true;
        if (layer->panel)
            update_hover(layer->app);
    }
}

static void close_layer(struct layer *layer)
{
    if (layer->role)
        zwlr_layer_surface_v1_destroy(layer->role);
    if (layer->surface)
        wl_surface_destroy(layer->surface);
    for (size_t i = 0; i < sizeof(layer->buffers) / sizeof(*layer->buffers); ++i)
        free_buffer(&layer->buffers[i]);
    layer->role = NULL;
    layer->surface = NULL;
}

static void layer_closed(void *data, struct zwlr_layer_surface_v1 *role)
{
    (void)role;
    struct layer *layer = data;
    close_layer(layer);
    if (layer->panel)
        layer->app->running = false;
}

static const struct zwlr_layer_surface_v1_listener layer_listener = {
    .configure = layer_configure, .closed = layer_closed,
};

static bool open_layer(struct app *app, struct layer *layer, bool panel)
{
    *layer = (struct layer){ .app = app, .panel = panel };
    layer->surface = wl_compositor_create_surface(app->compositor);
    if (!layer->surface)
        return false;

    uint32_t level = panel ? ZWLR_LAYER_SHELL_V1_LAYER_TOP : ZWLR_LAYER_SHELL_V1_LAYER_BACKGROUND;
    const char *name = panel ? "nixith-panel" : "nixith-wallpaper";
    layer->role = zwlr_layer_shell_v1_get_layer_surface(app->shell, layer->surface,
                                                       NULL, level, name);
    if (!layer->role)
        return false;
    zwlr_layer_surface_v1_add_listener(layer->role, &layer_listener, layer);

    uint32_t edges = ZWLR_LAYER_SURFACE_V1_ANCHOR_TOP | ZWLR_LAYER_SURFACE_V1_ANCHOR_LEFT |
                     ZWLR_LAYER_SURFACE_V1_ANCHOR_RIGHT;
    if (!panel) {
        edges |= ZWLR_LAYER_SURFACE_V1_ANCHOR_BOTTOM;
        struct wl_region *empty = wl_compositor_create_region(app->compositor);
        if (!empty)
            return false;
        wl_surface_set_input_region(layer->surface, empty);
        wl_region_destroy(empty);
    }
    zwlr_layer_surface_v1_set_anchor(layer->role, edges);
    zwlr_layer_surface_v1_set_size(layer->role, 0, panel ? PANEL_HEIGHT : 0);
    zwlr_layer_surface_v1_set_exclusive_zone(layer->role, panel ? PANEL_HEIGHT : -1);
    zwlr_layer_surface_v1_set_keyboard_interactivity(
        layer->role, ZWLR_LAYER_SURFACE_V1_KEYBOARD_INTERACTIVITY_NONE);
    wl_surface_commit(layer->surface);
    return true;
}

static void update_network(struct app *app)
{
    struct ifaddrs *links;
    if (getifaddrs(&links) < 0)
        return;

    char address[INET6_ADDRSTRLEN] = "Offline";
    int best_score = 0;
    for (const struct ifaddrs *link = links; link; link = link->ifa_next) {
        if (!link->ifa_addr || !(link->ifa_flags & IFF_UP) || (link->ifa_flags & IFF_LOOPBACK))
            continue;

        int family = link->ifa_addr->sa_family;
        const void *raw;
        int score;
        if (family == AF_INET) {
            raw = &((const struct sockaddr_in *)link->ifa_addr)->sin_addr;
            score = 4;
        } else if (family == AF_INET6) {
            const struct in6_addr *ip = &((const struct sockaddr_in6 *)link->ifa_addr)->sin6_addr;
            raw = ip;
            score = IN6_IS_ADDR_LINKLOCAL(ip) ? 1 : 3;
        } else {
            continue;
        }
        if (!strncmp(link->ifa_name, "eth", 3) || !strncmp(link->ifa_name, "en", 2))
            score += 1;
        if (score > best_score && inet_ntop(family, raw, address, sizeof(address)))
            best_score = score;
    }
    freeifaddrs(links);

    if (strcmp(address, app->address) || app->network_up != (best_score > 0)) {
        strcpy(app->address, address);
        app->network_up = best_score > 0;
        app->panel.dirty = true;
    }
}

static int refresh_status(struct app *app)
{
    time_t wall = time(NULL);
    struct tm local;
    char clock[sizeof(app->clock)] = "--:--";
    if (localtime_r(&wall, &local))
        strftime(clock, sizeof(clock), "%H:%M", &local);
    if (strcmp(clock, app->clock)) {
        strcpy(app->clock, clock);
        app->panel.dirty = true;
    }

    struct timespec mono;
    if (clock_gettime(CLOCK_MONOTONIC, &mono) < 0)
        return 1000;
    if (mono.tv_sec >= app->next_network_poll) {
        update_network(app);
        app->next_network_poll = mono.tv_sec + 5;
    }
    time_t next_wake = app->next_network_poll - mono.tv_sec;
    if (wall >= 0) {
        time_t until_minute = 60 - wall % 60;
        if (until_minute < next_wake)
            next_wake = until_minute;
    }
    return (int)(1000 * next_wake);
}

static bool run(struct app *app)
{
    struct pollfd fd = { .fd = wl_display_get_fd(app->display) };
    while (app->running) {
        if (wl_display_dispatch_pending(app->display) < 0)
            return false;
        if (!app->running) {
            if (app->failed)
                errno = EOVERFLOW;
            return !app->failed;
        }
        int timeout = refresh_status(app);
        if (!paint_layer(&app->background) || !paint_layer(&app->panel))
            return false;

        if (wl_display_prepare_read(app->display) < 0)
            continue;
        fd.events = POLLIN;
        if (wl_display_flush(app->display) < 0) {
            if (errno != EAGAIN) {
                wl_display_cancel_read(app->display);
                return false;
            }
            fd.events |= POLLOUT;
        }
        int ready = poll(&fd, 1, timeout);
        if (ready > 0 && (fd.revents & POLLIN)) {
            if (wl_display_read_events(app->display) < 0)
                return false;
        } else {
            wl_display_cancel_read(app->display);
            if (ready < 0 && errno != EINTR)
                return false;
        }
        if (ready > 0 && (fd.revents & (POLLERR | POLLHUP | POLLNVAL))) {
            errno = EPIPE;
            return false;
        }
    }
    return true;
}

int main(void)
{
    struct sigaction action = { .sa_handler = SIG_IGN };
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGCHLD, &action, NULL) < 0) {
        perror("desk-panel: SIGCHLD");
        return 1;
    }

    struct app app = { .running = true };
    for (int attempt = 0; attempt < 80 && !app.display; ++attempt) {
        app.display = wl_display_connect(NULL);
        if (!app.display)
            usleep(25000);
    }
    if (!app.display) {
        perror("desk-panel: Wayland connection");
        return 1;
    }

    int result = 1;
    app.registry = wl_display_get_registry(app.display);
    if (!app.registry)
        goto cleanup;
    wl_registry_add_listener(app.registry, &registry_listener, &app);
    if (wl_display_roundtrip(app.display) < 0)
        goto cleanup;
    if (!app.compositor || !app.shm || !app.shell) {
        errno = ENOTSUP;
        goto cleanup;
    }

    if (!create_cursor(&app) || !open_layer(&app, &app.background, false) ||
        !open_layer(&app, &app.panel, true))
        goto cleanup;

    if (run(&app))
        result = 0;

cleanup:
    if (result)
        perror("desk-panel");

    drop_pointer(&app);
    if (app.seat)
        wl_seat_destroy(app.seat);
    close_layer(&app.panel);
    close_layer(&app.background);
    if (app.cursor_surface)
        wl_surface_destroy(app.cursor_surface);
    free_buffer(&app.cursor_buffer);
    if (app.shell) {
        if (zwlr_layer_shell_v1_get_version(app.shell) >= ZWLR_LAYER_SHELL_V1_DESTROY_SINCE_VERSION)
            zwlr_layer_shell_v1_destroy(app.shell);
        else
            wl_proxy_destroy((struct wl_proxy *)app.shell);
    }
    if (app.shm)
        wl_shm_destroy(app.shm);
    if (app.compositor)
        wl_compositor_destroy(app.compositor);
    if (app.registry)
        wl_registry_destroy(app.registry);
    wl_display_flush(app.display);
    wl_display_disconnect(app.display);
    return result;
}
