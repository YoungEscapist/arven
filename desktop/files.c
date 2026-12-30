#define _GNU_SOURCE
#include <cairo.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <spawn.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
#include <wayland-client.h>
#include <xkbcommon/xkbcommon.h>

#include "xdg.h"

#define ROOT "/home/demo"
enum { START_W = 764, START_H = 520, BODY_Y = 116, ROW_H = 35, FOOTER_H = 48,
       MAX_TEXT = 1024 * 1024, HIT_NONE = -1, HIT_UP = -2, HIT_REFRESH = -3 };

struct item {
    char *name;
    off_t size;
    bool directory;
};

struct listing {
    struct item *items;
    size_t count, capacity;
};

struct frame {
    struct wl_buffer *buffer;
    unsigned char *data;
    size_t bytes;
    int width, height, stride;
    bool busy;
};

struct app {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_compositor *compositor;
    struct wl_shm *shm;
    struct wl_seat *seat;
    struct wl_keyboard *keyboard;
    struct wl_pointer *pointer;
    struct wl_surface *surface;
    struct xdg_wm_base *wm;
    struct xdg_surface *xdg;
    struct xdg_toplevel *top;
    struct xkb_context *xkb;
    struct xkb_state *keys;

    struct frame frames[2];
    int width, height, next_width, next_height;
    bool configured, dirty, running, has_pointer;
    double mouse_x, mouse_y, wheel;
    int mouse_down, last_click;
    uint32_t last_stamp;

    int home;
    char path[PATH_MAX];
    const char *status;
    struct listing list;
    int selected, first;
};

static size_t utf8_sequence(const unsigned char *s, size_t remaining)
{
    if (!remaining)
        return 0;
    if (*s < 0x80)
        return 1;
    size_t length;
    if (*s >= 0xc2 && *s <= 0xdf)
        length = 2;
    else if (*s >= 0xe0 && *s <= 0xef)
        length = 3;
    else if (*s >= 0xf0 && *s <= 0xf4)
        length = 4;
    else
        return 0;
    if (remaining < length)
        return 0;
    if ((*s == 0xe0 && s[1] < 0xa0) || (*s == 0xed && s[1] >= 0xa0) ||
        (*s == 0xf0 && s[1] < 0x90) || (*s == 0xf4 && s[1] >= 0x90))
        return 0;
    for (size_t i = 1; i < length; ++i) {
        if ((s[i] & 0xc0) != 0x80)
            return 0;
    }
    return length;
}

static void display_name(char *out, size_t capacity, const char *name)
{
    const unsigned char *s = (const unsigned char *)name;
    size_t remaining = strlen(name), used = 0;
    while (remaining && capacity - used >= 5) {
        size_t length = utf8_sequence(s, remaining);
        if (!length || *s < 32 || *s == 127) {
            snprintf(out + used, capacity - used, "\\x%02X", (unsigned)*s);
            length = 1;
            used += 4;
        } else {
            memcpy(out + used, s, length);
            used += length;
        }
        remaining -= length;
        s += length;
    }
    if (remaining && capacity - used >= 4) {
        memcpy(out + used, "…", 3);
        used += 3;
    }
    out[used] = '\0';
}

static bool is_text(const unsigned char *data, size_t size)
{
    for (size_t at = 0; at < size;) {
        unsigned char c = data[at];
        if ((c < 32 && c != '\t' && c != '\n' && c != '\r' && c != '\f') || c == 127)
            return false;
        size_t length = utf8_sequence(data + at, size - at);
        if (!length)
            return false;
        at += length;
    }
    return true;
}

static int open_directory(const struct app *app, const char *path)
{
    int fd = fcntl(app->home, F_DUPFD_CLOEXEC, 3);
    const char *part = path + sizeof(ROOT) - 1;
    while (fd >= 0 && *part) {
        ++part;
        size_t length = strcspn(part, "/");
        char name[NAME_MAX + 1];
        if (!length || length > NAME_MAX) {
            close(fd);
            errno = ENAMETOOLONG;
            return -1;
        }
        memcpy(name, part, length);
        name[length] = '\0';
        int next = openat(fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(fd);
        fd = next;
        part += length;
    }
    if (fd < 0 || path[sizeof(ROOT) - 1])
        return fd;

    // fdopendir() needs a fresh open description on each refresh of the root.
    int fresh = openat(fd, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    close(fd);
    return fresh;
}

static void free_listing(struct listing *list)
{
    for (size_t i = 0; i < list->count; ++i)
        free(list->items[i].name);
    free(list->items);
    *list = (struct listing){0};
}

static int compare_items(const void *first, const void *second)
{
    const struct item *a = first, *b = second;
    if (a->directory != b->directory)
        return a->directory ? -1 : 1;
    return strcmp(a->name, b->name);
}

static bool append_item(struct listing *list, const char *name, const struct stat *info)
{
    if (list->count == list->capacity) {
        size_t capacity = list->capacity ? 2 * list->capacity : 32;
        if (capacity > INT_MAX)
            return false;
        struct item *items = reallocarray(list->items, capacity, sizeof(*items));
        if (!items)
            return false;
        list->items = items;
        list->capacity = capacity;
    }
    char *copy = strdup(name);
    if (!copy)
        return false;
    list->items[list->count++] = (struct item){copy, info->st_size, S_ISDIR(info->st_mode)};
    return true;
}

static bool scan_directory(const struct app *app, const char *path, struct listing *list)
{
    int fd = open_directory(app, path);
    if (fd < 0)
        return false;
    DIR *dir = fdopendir(fd);
    if (!dir) {
        close(fd);
        return false;
    }

    bool success;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            success = errno == 0;
            break;
        }
        const char *name = entry->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..") || !strcmp(name, ".cache"))
            continue;
        struct stat info;
        if (fstatat(fd, name, &info, AT_SYMLINK_NOFOLLOW) < 0 ||
            (!S_ISDIR(info.st_mode) && !S_ISREG(info.st_mode)))
            continue;
        if (!append_item(list, name, &info)) {
            success = false;
            break;
        }
    }

    closedir(dir);
    if (success && list->count > 1)
        qsort(list->items, list->count, sizeof(*list->items), compare_items);
    return success;
}

static int visible_rows(const struct app *app)
{
    int rows = (app->height - BODY_Y - FOOTER_H) / ROW_H;
    return rows > 0 ? rows : 1;
}

static void set_selection(struct app *app, int index)
{
    if (!app->list.count) {
        app->selected = HIT_NONE;
        app->first = 0;
    } else {
        int count = (int)app->list.count, rows = visible_rows(app);
        app->selected = index < 0 ? 0 : (index >= count ? count - 1 : index);
        if (app->selected < app->first)
            app->first = app->selected;
        else if (app->selected >= app->first + rows)
            app->first = app->selected - rows + 1;
        if (app->first + rows > count)
            app->first = count > rows ? count - rows : 0;
    }
    app->dirty = true;
}

static void visit(struct app *app, const char *path, bool refresh)
{
    struct listing list = {0};
    app->mouse_down = HIT_NONE;
    app->last_click = HIT_NONE;
    if (!scan_directory(app, path, &list)) {
        free_listing(&list);
        app->status = "Unable to read this folder";
        app->dirty = true;
        return;
    }
    int selected = 0;
    if (refresh && app->selected >= 0) {
        const char *name = app->list.items[app->selected].name;
        selected = app->selected;
        for (size_t i = 0; i < list.count; ++i) {
            if (!strcmp(name, list.items[i].name)) {
                selected = (int)i;
                break;
            }
        }
    } else {
        app->first = 0;
    }
    if (path != app->path)
        strcpy(app->path, path);
    free_listing(&app->list);
    app->list = list;
    app->status = NULL;
    set_selection(app, selected);
}

static void parent(struct app *app)
{
    if (!strcmp(app->path, ROOT))
        return;
    char path[PATH_MAX];
    strcpy(path, app->path);
    *strrchr(path, '/') = '\0';
    visit(app, path, false);
}

static unsigned char *read_text(int fd, size_t *length)
{
    unsigned char *data = malloc(MAX_TEXT + 1);
    if (!data)
        return NULL;
    size_t used = 0;
    while (used <= MAX_TEXT) {
        ssize_t bytes = read(fd, data + used, MAX_TEXT + 1 - used);
        if (bytes < 0 && errno == EINTR)
            continue;
        if (bytes <= 0) {
            if (bytes == 0 && is_text(data, used)) {
                *length = used;
                return data;
            }
            break;
        }
        used += (size_t)bytes;
    }
    free(data);
    return NULL;
}

static const char *edit_file(const struct app *app, const struct item *item, const char *path)
{
    int directory = open_directory(app, app->path);
    if (directory < 0)
        return "Unable to open this folder";

    // Inspect the inode through O_PATH before opening it for reading.
    int target = openat(directory, item->name, O_PATH | O_NOFOLLOW | O_CLOEXEC);
    if (target < 0) {
        close(directory);
        return "File is unavailable";
    }
    struct stat info;
    const char *status = "Only UTF-8 text files up to 1 MiB can be opened";
    if (fstat(target, &info) == 0 && S_ISREG(info.st_mode) && info.st_size <= MAX_TEXT) {
        char proc_path[64];
        snprintf(proc_path, sizeof(proc_path), "/proc/self/fd/%d", target);
        int fd = open(proc_path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
        if (fd >= 0) {
            size_t length;
            unsigned char *data = read_text(fd, &length);
            close(fd);
            if (data) {
                free(data);
                struct stat current;
                if (fstatat(directory, item->name, &current, AT_SYMLINK_NOFOLLOW) < 0 ||
                    info.st_dev != current.st_dev || info.st_ino != current.st_ino) {
                    status = "File changed. Refresh and try again.";
                } else {
                    extern char **environ;
                    char *const argv[] = { "/bin/desk-action", "edit-file", (char *)path, NULL };
                    pid_t child;
                    int result = posix_spawn(&child, argv[0], NULL, NULL, argv, environ);
                    status = result ? "Unable to start the editor" : "Opened in editor";
                }
            }
        } else {
            status = "Unable to read this file";
        }
    }
    close(target);
    close(directory);
    return status;
}

static void open_selected(struct app *app)
{
    if (app->selected < 0)
        return;
    const struct item *item = &app->list.items[app->selected];
    char path[PATH_MAX];
    int length = snprintf(path, sizeof(path), "%s/%s", app->path, item->name);
    if (length < 0 || (size_t)length >= sizeof(path)) {
        app->status = "This path is too long to open";
    } else if (item->directory) {
        visit(app, path, false);
    } else {
        app->status = edit_file(app, item, path);
    }
    app->dirty = true;
}


static void color(cairo_t *cr, unsigned rgb)
{
    cairo_set_source_rgb(cr, (rgb >> 16) / 255.0, ((rgb >> 8) & 255) / 255.0,
                         (rgb & 255) / 255.0);
}

static void box(cairo_t *cr, double x, double y, double w, double h, unsigned rgb)
{
    cairo_rectangle(cr, x, y, w, h);
    color(cr, rgb);
    cairo_fill(cr);
}

static void rounded(cairo_t *cr, double x, double y, double w, double h, double r,
                    unsigned fill, unsigned border)
{
    const double half_pi = 1.5707963267948966;
    cairo_new_sub_path(cr);
    cairo_arc(cr, x + w - r, y + r, r, -half_pi, 0);
    cairo_arc(cr, x + w - r, y + h - r, r, 0, half_pi);
    cairo_arc(cr, x + r, y + h - r, r, half_pi, 2 * half_pi);
    cairo_arc(cr, x + r, y + r, r, 2 * half_pi, 3 * half_pi);
    cairo_close_path(cr);
    color(cr, fill);
    cairo_fill_preserve(cr);
    color(cr, border);
    cairo_set_line_width(cr, 1);
    cairo_stroke(cr);
}

static void font(cairo_t *cr, int size, bool bold)
{
    cairo_select_font_face(cr, "DejaVu Sans Mono", CAIRO_FONT_SLANT_NORMAL,
                           bold ? CAIRO_FONT_WEIGHT_BOLD : CAIRO_FONT_WEIGHT_NORMAL);
    cairo_set_font_size(cr, size);
}

static void text(cairo_t *cr, double x, double y, unsigned rgb, const char *value)
{
    color(cr, rgb);
    cairo_move_to(cr, x, y);
    cairo_show_text(cr, value);
}

static void name_text(cairo_t *cr, int x, int y, int width, unsigned rgb, const char *name)
{
    char display[NAME_MAX * 4 + 8];
    display_name(display, sizeof(display), name);
    cairo_text_extents_t extents;
    cairo_text_extents(cr, display, &extents);
    if (extents.x_advance > width) {
        size_t length = strlen(display);
        do {
            // Back up over UTF-8 continuation bytes before inserting an ellipsis.
            do {
                --length;
            } while (length && ((unsigned char)display[length] & 0xc0) == 0x80);
            memcpy(display + length, "…", 4);
            cairo_text_extents(cr, display, &extents);
        } while (length && extents.x_advance > width);
    }
    text(cr, x, y, rgb, display);
}

static void item_icon(cairo_t *cr, int x, int y, bool folder, unsigned rgb)
{
    cairo_save(cr);
    cairo_translate(cr, x, y);
    cairo_set_line_width(cr, 1.3);
    cairo_set_line_join(cr, CAIRO_LINE_JOIN_ROUND);
    color(cr, rgb);
    if (folder) {
        cairo_move_to(cr, 0.5, 14.5);
        cairo_line_to(cr, 0.5, 2.5);
        cairo_line_to(cr, 7.5, 2.5);
        cairo_line_to(cr, 10.5, 5.5);
        cairo_line_to(cr, 17.5, 5.5);
        cairo_line_to(cr, 17.5, 14.5);
        cairo_close_path(cr);
    } else {
        cairo_move_to(cr, 3.5, 1.5);
        cairo_line_to(cr, 10.5, 1.5);
        cairo_line_to(cr, 14.5, 5.5);
        cairo_line_to(cr, 14.5, 15.5);
        cairo_line_to(cr, 3.5, 15.5);
        cairo_close_path(cr);
        cairo_move_to(cr, 10.5, 1.5);
        cairo_line_to(cr, 10.5, 5.5);
        cairo_line_to(cr, 14.5, 5.5);
    }
    cairo_stroke(cr);
    cairo_restore(cr);
}

static int hit(const struct app *app)
{
    if (!app->has_pointer || app->mouse_x < 18 || app->mouse_x >= app->width - 18)
        return HIT_NONE;
    if (app->mouse_y >= 54 && app->mouse_y < 89) {
        if (app->mouse_x < 82 && strcmp(app->path, ROOT))
            return HIT_UP;
        if (app->mouse_x >= app->width - 105)
            return HIT_REFRESH;
    }
    if (app->mouse_y >= BODY_Y && app->mouse_y < BODY_Y + visible_rows(app) * ROW_H) {
        int row = ((int)app->mouse_y - BODY_Y) / ROW_H + app->first;
        if (row < (int)app->list.count)
            return row;
    }
    return HIT_NONE;
}

static void size_text(char *result, size_t length, const struct item *item)
{
    static const char *const units[] = {"B", "KiB", "MiB", "GiB", "TiB"};
    double bytes = (double)item->size;
    size_t i = 0;
    while (bytes >= 1024 && i + 1 < sizeof(units) / sizeof(*units)) {
        bytes /= 1024;
        ++i;
    }
    if (item->directory)
        snprintf(result, length, "Folder");
    else if (i == 0)
        snprintf(result, length, "%lld B", (long long)item->size);
    else
        snprintf(result, length, "%.1f %s", bytes, units[i]);
}

static void draw(cairo_t *cr, const struct app *app)
{
    int w = app->width, h = app->height, hovered = hit(app);
    box(cr, 0, 0, w, h, 0x101c25);
    box(cr, 0, 0, w, 49, 0x162831);
    box(cr, 0, 48, w, 1, 0x35565d);
    box(cr, 18, 48, 85, 1, 0x73cdb5);
    item_icon(cr, 20, 15, true, 0x9fe5c7);
    font(cr, 18, true);
    text(cr, 49, 32, 0xe7f4ee, "Files");
    font(cr, 11, false);
    char count[40];
    snprintf(count, sizeof(count), "%zu %s", app->list.count,
             app->list.count == 1 ? "item" : "items");
    cairo_text_extents_t extents;
    cairo_text_extents(cr, count, &extents);
    text(cr, w - 19 - extents.x_advance, 30, 0xa2c2c2, count);

    bool can_go_up = strcmp(app->path, ROOT) != 0;
    rounded(cr, 18.5, 55.5, 63, 32, 6, hovered == HIT_UP ? 0x294646 : 0x1b2b35, 0x344c55);
    rounded(cr, 89.5, 55.5, w - 201, 32, 6, 0x12212a, 0x344c55);
    rounded(cr, w - 105.5, 55.5, 87, 32, 6,
            hovered == HIT_REFRESH ? 0x294646 : 0x1b2b35, 0x344c55);
    font(cr, 12, true);
    text(cr, 33, 75.5, can_go_up ? 0xd5ece4 : 0x71898d, "Up");
    text(cr, w - 93, 75.5, 0xd5ece4, "Refresh");
    font(cr, 13, false);
    name_text(cr, 101, 75.5, w - 222, 0xa6e6ce, app->path);

    font(cr, 11, true);
    text(cr, 24, 108, 0x9cb8bc, "Name");
    text(cr, w - 112, 108, 0x9cb8bc, "Size");
    box(cr, 18, BODY_Y - 1, w - 36, 1, 0x344c55);

    if (app->list.count == 0) {
        font(cr, 14, false);
        text(cr, 25, BODY_Y + 38, 0x9ab8bc, "This folder is empty");
    }

    int rows = visible_rows(app);
    for (int row = 0; row < rows && app->first + row < (int)app->list.count; ++row) {
        int index = app->first + row, y = BODY_Y + ROW_H * row;
        const struct item *item = &app->list.items[index];
        bool selected = index == app->selected;
        if (selected || index == hovered) {
            unsigned fill = selected ? 0x2a4c4a : 0x1c343d;
            unsigned border = selected ? 0x487d71 : fill;
            if (index == app->mouse_down)
                fill = 0x366460;
            rounded(cr, 19.5, y + 2.5, w - 39, ROW_H - 5, 5, fill, border);
            if (selected)
                box(cr, 20, y + 7, 2, ROW_H - 14, 0xabebc4);
        } else {
            box(cr, 22, y + ROW_H - 1, w - 44, 1, 0x20323c);
        }
        item_icon(cr, 28, y + 9, item->directory, item->directory ? 0xa5ebc3 : 0x91b6bf);
        font(cr, 14, selected);
        name_text(cr, 57, y + 23, w - 182, 0xe1eeeb, item->name);
        char size[32];
        size_text(size, sizeof(size), item);
        font(cr, 11, false);
        text(cr, w - 112, y + 23, 0xb0cbcd, size);
    }

    if ((int)app->list.count > rows) {
        double track = rows * ROW_H - 4;
        double thumb = track * rows / (double)app->list.count;
        if (thumb < 12)
            thumb = 12;
        double y = BODY_Y + 2 + (track - thumb) * app->first / (app->list.count - rows);
        box(cr, w - 13, y, 3, thumb, 0x508078);
    }

    box(cr, 0, h - FOOTER_H, w, FOOTER_H, 0x152630);
    box(cr, 0, h - FOOTER_H, w, 1, 0x344c55);
    font(cr, 11, true);
    text(cr, 20, h - 29, app->status ? 0xe3edac : 0x97b8bd,
         app->status ? app->status : "Enter  Open     Backspace  Up     F5  Refresh     Esc  Close");
    font(cr, 10, false);
    text(cr, 20, h - 12, 0x82a1a7, "Double-click to open");
}

static void release_frame(void *data, struct wl_buffer *buffer)
{
    (void)buffer;
    ((struct frame *)data)->busy = false;
}

static const struct wl_buffer_listener buffer_listener = { .release = release_frame };

static void free_frame(struct frame *frame)
{
    if (frame->buffer)
        wl_buffer_destroy(frame->buffer);
    if (frame->data)
        munmap(frame->data, frame->bytes);
    *frame = (struct frame){0};
}

static bool allocate_frame(struct app *app, struct frame *frame)
{
    int stride = cairo_format_stride_for_width(CAIRO_FORMAT_RGB24, app->width);
    if (stride <= 0 || app->height > INT32_MAX / stride)
        return false;
    int size = stride * app->height;
    int fd = memfd_create("nixith-files", MFD_CLOEXEC);
    if (fd < 0)
        return false;
    unsigned char *data = MAP_FAILED;
    if (ftruncate(fd, size) == 0)
        data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    struct wl_shm_pool *pool = data == MAP_FAILED ? NULL : wl_shm_create_pool(app->shm, fd, size);
    close(fd);
    if (!pool) {
        if (data != MAP_FAILED)
            munmap(data, size);
        return false;
    }
    struct wl_buffer *buffer = wl_shm_pool_create_buffer(pool, 0, app->width, app->height,
                                                        stride, WL_SHM_FORMAT_XRGB8888);
    wl_shm_pool_destroy(pool);
    if (!buffer) {
        munmap(data, size);
        return false;
    }
    *frame = (struct frame){buffer, data, (size_t)size, app->width, app->height, stride, false};
    wl_buffer_add_listener(buffer, &buffer_listener, frame);
    return true;
}

static bool redraw(struct app *app)
{
    if (!app->configured || !app->dirty)
        return true;
    struct frame *frame = &app->frames[0];
    if (frame->busy)
        frame = &app->frames[1];
    if (frame->busy)
        return true;

    if (frame->width != app->width || frame->height != app->height) {
        free_frame(frame);
        if (!allocate_frame(app, frame))
            return false;
    }

    cairo_surface_t *image = cairo_image_surface_create_for_data(
        frame->data, CAIRO_FORMAT_RGB24, frame->width, frame->height, frame->stride);
    cairo_t *cr = cairo_create(image);
    draw(cr, app);
    cairo_status_t status = cairo_status(cr);
    cairo_destroy(cr);
    cairo_surface_flush(image);
    cairo_surface_destroy(image);
    if (status != CAIRO_STATUS_SUCCESS)
        return false;

    frame->busy = true;
    wl_surface_attach(app->surface, frame->buffer, 0, 0);
    wl_surface_damage(app->surface, 0, 0, frame->width, frame->height);
    wl_surface_commit(app->surface);
    app->dirty = false;
    return true;
}


static void keyboard_keymap(void *data, struct wl_keyboard *keyboard, uint32_t format,
                            int fd, uint32_t size)
{
    (void)keyboard;
    struct app *app = data;
    if (format != WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1 || !size) {
        close(fd);
        return;
    }
    const char *map = mmap(NULL, size, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (map == MAP_FAILED)
        return;

    struct xkb_keymap *keymap = xkb_keymap_new_from_buffer(
        app->xkb, map, size, XKB_KEYMAP_FORMAT_TEXT_V1, XKB_KEYMAP_COMPILE_NO_FLAGS);
    munmap((void *)map, size);
    if (keymap) {
        struct xkb_state *keys = xkb_state_new(keymap);
        xkb_keymap_unref(keymap);
        if (keys) {
            xkb_state_unref(app->keys);
            app->keys = keys;
        }
    }
}

static void keyboard_enter(void *data, struct wl_keyboard *keyboard, uint32_t serial,
                           struct wl_surface *surface, struct wl_array *keys)
{
    (void)data; (void)keyboard; (void)serial; (void)surface; (void)keys;
}

static void keyboard_leave(void *data, struct wl_keyboard *keyboard, uint32_t serial,
                           struct wl_surface *surface)
{
    (void)data; (void)keyboard; (void)serial; (void)surface;
}

static void keyboard_key(void *data, struct wl_keyboard *keyboard, uint32_t serial,
                         uint32_t stamp, uint32_t key, uint32_t state)
{
    (void)keyboard; (void)serial; (void)stamp;
    struct app *app = data;
    if (state != WL_KEYBOARD_KEY_STATE_PRESSED || !app->keys)
        return;

    app->last_click = HIT_NONE;
    switch (xkb_state_key_get_one_sym(app->keys, key + 8)) {
    case XKB_KEY_Up:
        set_selection(app, app->selected - 1);
        break;
    case XKB_KEY_Down:
        set_selection(app, app->selected + 1);
        break;
    case XKB_KEY_Return:
    case XKB_KEY_KP_Enter:
        open_selected(app);
        break;
    case XKB_KEY_BackSpace:
        parent(app);
        break;
    case XKB_KEY_F5:
        visit(app, app->path, true);
        break;
    case XKB_KEY_Escape:
    case XKB_KEY_q:
    case XKB_KEY_Q:
        app->running = false;
        break;
    }
}

static void keyboard_modifiers(void *data, struct wl_keyboard *keyboard, uint32_t serial,
                               uint32_t depressed, uint32_t latched, uint32_t locked,
                               uint32_t group)
{
    (void)keyboard; (void)serial;
    struct app *app = data;
    if (app->keys)
        xkb_state_update_mask(app->keys, depressed, latched, locked, 0, 0, group);
}

static const struct wl_keyboard_listener keyboard_listener = {
    .keymap = keyboard_keymap, .enter = keyboard_enter, .leave = keyboard_leave,
    .key = keyboard_key, .modifiers = keyboard_modifiers,
};

static void mouse_enter(void *data, struct wl_pointer *pointer, uint32_t serial,
                        struct wl_surface *surface, wl_fixed_t x, wl_fixed_t y)
{
    (void)pointer; (void)serial;
    struct app *app = data;
    app->has_pointer = surface == app->surface;
    app->mouse_x = wl_fixed_to_double(x);
    app->mouse_y = wl_fixed_to_double(y);
    app->dirty = true;
}

static void mouse_leave(void *data, struct wl_pointer *pointer, uint32_t serial,
                        struct wl_surface *surface)
{
    (void)pointer; (void)serial; (void)surface;
    struct app *app = data;
    app->has_pointer = false;
    app->mouse_down = HIT_NONE;
    app->last_click = HIT_NONE;
    app->wheel = 0;
    app->dirty = true;
}

static void mouse_motion(void *data, struct wl_pointer *pointer, uint32_t stamp,
                         wl_fixed_t x, wl_fixed_t y)
{
    (void)pointer; (void)stamp;
    struct app *app = data;
    int previous = hit(app);
    app->mouse_x = wl_fixed_to_double(x);
    app->mouse_y = wl_fixed_to_double(y);
    if (previous != hit(app))
        app->dirty = true;
}

static void mouse_button(void *data, struct wl_pointer *pointer, uint32_t serial,
                         uint32_t stamp, uint32_t button, uint32_t state)
{
    (void)pointer; (void)serial;
    const uint32_t left_button = 0x110;  // BTN_LEFT from the Linux input ABI.
    if (button != left_button)
        return;

    struct app *app = data;
    int target = hit(app);
    if (state == WL_POINTER_BUTTON_STATE_PRESSED) {
        app->mouse_down = target;
        if (target >= 0)
            set_selection(app, target);
        return;
    }

    int down = app->mouse_down;
    app->mouse_down = HIT_NONE;
    app->dirty = true;
    if (target != down || target == HIT_NONE) {
        app->last_click = HIT_NONE;
    } else if (target == HIT_UP) {
        parent(app);
    } else if (target == HIT_REFRESH) {
        visit(app, app->path, true);
    } else if (target == app->last_click && stamp - app->last_stamp <= 400) {
        app->last_click = HIT_NONE;
        open_selected(app);
    } else {
        app->last_click = target;
        app->last_stamp = stamp;
    }
}

static void mouse_axis(void *data, struct wl_pointer *pointer, uint32_t stamp,
                       uint32_t axis, wl_fixed_t value)
{
    (void)pointer; (void)stamp;
    struct app *app = data;
    if (axis != WL_POINTER_AXIS_VERTICAL_SCROLL)
        return;

    app->last_click = HIT_NONE;
    app->wheel += wl_fixed_to_double(value);
    int delta = (int)(app->wheel / 7);
    app->wheel -= delta * 7.0;
    int last = (int)app->list.count - visible_rows(app);
    int first = app->first + delta;
    if (first < 0 || last <= 0)
        first = 0;
    else if (first > last)
        first = last;
    if (first != app->first) {
        app->first = first;
        app->mouse_down = HIT_NONE;
        app->dirty = true;
    }
}

static const struct wl_pointer_listener pointer_listener = {
    .enter = mouse_enter, .leave = mouse_leave, .motion = mouse_motion,
    .button = mouse_button, .axis = mouse_axis,
};

static void seat_caps(void *data, struct wl_seat *seat, uint32_t caps)
{
    struct app *app = data;
    if ((caps & WL_SEAT_CAPABILITY_POINTER) && !app->pointer) {
        app->pointer = wl_seat_get_pointer(seat);
        if (app->pointer)
            wl_pointer_add_listener(app->pointer, &pointer_listener, app);
    } else if (!(caps & WL_SEAT_CAPABILITY_POINTER) && app->pointer) {
        wl_pointer_release(app->pointer);
        app->pointer = NULL;
        app->has_pointer = false;
        app->dirty = true;
    }
    if ((caps & WL_SEAT_CAPABILITY_KEYBOARD) && !app->keyboard) {
        app->keyboard = wl_seat_get_keyboard(seat);
        if (app->keyboard)
            wl_keyboard_add_listener(app->keyboard, &keyboard_listener, app);
    } else if (!(caps & WL_SEAT_CAPABILITY_KEYBOARD) && app->keyboard) {
        wl_keyboard_release(app->keyboard);
        app->keyboard = NULL;
    }
}

static void seat_name(void *data, struct wl_seat *seat, const char *name)
{
    (void)data; (void)seat; (void)name;
}

static const struct wl_seat_listener seat_listener = { .capabilities = seat_caps, .name = seat_name };

static void wm_ping(void *data, struct xdg_wm_base *wm, uint32_t serial)
{
    (void)data;
    xdg_wm_base_pong(wm, serial);
}

static const struct xdg_wm_base_listener wm_listener = { .ping = wm_ping };

static void registry_add(void *data, struct wl_registry *registry, uint32_t id,
                         const char *interface, uint32_t version)
{
    struct app *app = data;
    if (!strcmp(interface, wl_compositor_interface.name))
        app->compositor = wl_registry_bind(registry, id, &wl_compositor_interface, 1);
    else if (!strcmp(interface, wl_shm_interface.name))
        app->shm = wl_registry_bind(registry, id, &wl_shm_interface, 1);
    else if (!strcmp(interface, xdg_wm_base_interface.name)) {
        app->wm = wl_registry_bind(registry, id, &xdg_wm_base_interface, 1);
        if (app->wm)
            xdg_wm_base_add_listener(app->wm, &wm_listener, app);
    } else if (!strcmp(interface, wl_seat_interface.name) && version >= 3 && !app->seat) {
        app->seat = wl_registry_bind(registry, id, &wl_seat_interface, 3);
        if (app->seat)
            wl_seat_add_listener(app->seat, &seat_listener, app);
    }
}

static void registry_remove(void *data, struct wl_registry *registry, uint32_t id)
{
    (void)data; (void)registry; (void)id;
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_add, .global_remove = registry_remove,
};

static void surface_configure(void *data, struct xdg_surface *surface, uint32_t serial)
{
    struct app *app = data;
    xdg_surface_ack_configure(surface, serial);
    if (app->next_width > 0)
        app->width = app->next_width;
    if (app->next_height > 0)
        app->height = app->next_height;
    xdg_surface_set_window_geometry(surface, 0, 0, app->width, app->height);
    app->configured = true;
    set_selection(app, app->selected);
}

static const struct xdg_surface_listener surface_listener = { .configure = surface_configure };

static void top_size(void *data, struct xdg_toplevel *top, int32_t w, int32_t h,
                     struct wl_array *states)
{
    (void)top; (void)states;
    struct app *app = data;
    app->next_width = w;
    app->next_height = h;
}

static void top_close(void *data, struct xdg_toplevel *top)
{
    (void)top;
    ((struct app *)data)->running = false;
}

static const struct xdg_toplevel_listener top_listener = { .configure = top_size, .close = top_close };

static bool create_window(struct app *app)
{
    app->registry = wl_display_get_registry(app->display);
    if (!app->registry)
        return false;
    wl_registry_add_listener(app->registry, &registry_listener, app);
    if (wl_display_roundtrip(app->display) < 0 || !app->compositor || !app->shm || !app->wm)
        return false;

    app->surface = wl_compositor_create_surface(app->compositor);
    if (!app->surface)
        return false;
    app->xdg = xdg_wm_base_get_xdg_surface(app->wm, app->surface);
    if (!app->xdg)
        return false;
    xdg_surface_add_listener(app->xdg, &surface_listener, app);
    app->top = xdg_surface_get_toplevel(app->xdg);
    if (!app->top)
        return false;
    xdg_toplevel_add_listener(app->top, &top_listener, app);
    xdg_toplevel_set_title(app->top, "NixithOS Files");
    xdg_toplevel_set_app_id(app->top, "org.nixith.files");
    xdg_toplevel_set_min_size(app->top, 540, 330);
    wl_surface_commit(app->surface);
    return true;
}

static void cleanup(struct app *app)
{
    if (app->pointer)
        wl_pointer_release(app->pointer);
    if (app->keyboard)
        wl_keyboard_release(app->keyboard);
    if (app->seat)
        wl_seat_destroy(app->seat);
    if (app->top)
        xdg_toplevel_destroy(app->top);
    if (app->xdg)
        xdg_surface_destroy(app->xdg);
    if (app->surface)
        wl_surface_destroy(app->surface);
    free_frame(&app->frames[0]);
    free_frame(&app->frames[1]);
    if (app->wm)
        xdg_wm_base_destroy(app->wm);
    if (app->shm)
        wl_shm_destroy(app->shm);
    if (app->compositor)
        wl_compositor_destroy(app->compositor);
    if (app->registry)
        wl_registry_destroy(app->registry);
    if (app->display) {
        wl_display_flush(app->display);
        wl_display_disconnect(app->display);
    }
    xkb_state_unref(app->keys);
    xkb_context_unref(app->xkb);
    free_listing(&app->list);
    if (app->home >= 0)
        close(app->home);
}

int main(void)
{
    struct sigaction action = { .sa_handler = SIG_IGN };
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGCHLD, &action, NULL) < 0)
        return 1;

    struct app app = {
        .running = true, .width = START_W, .height = START_H, .home = -1,
        .path = ROOT, .selected = HIT_NONE, .mouse_down = HIT_NONE, .last_click = HIT_NONE,
    };
    int home = open("/home", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (home >= 0) {
        app.home = openat(home, "demo", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(home);
    }
    visit(&app, app.path, false);
    app.xkb = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
    app.display = wl_display_connect(NULL);

    bool ok = app.xkb && app.display && create_window(&app);
    while (ok && app.running)
        ok = redraw(&app) && wl_display_dispatch(app.display) >= 0;
    if (!ok)
        fprintf(stderr, "desk-files: Wayland window unavailable\n");
    cleanup(&app);
    return ok ? 0 : 1;
}
