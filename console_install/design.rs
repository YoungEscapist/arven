//! Visual language shared by the installer and the read-only terminal tour.
use crate::terminal::*;

#[derive(Clone, Copy)]
pub struct Theme {
    pub ru: bool,
    pub workstation: bool,
    pub preview: bool,
}

impl Theme {
    pub fn t<'a>(self, ru: &'a str, en: &'a str) -> &'a str {
        if self.ru {
            ru
        } else {
            en
        }
    }
    pub fn edition(self) -> &'static str {
        if self.workstation {
            "Workstation"
        } else {
            "Console"
        }
    }
    pub fn steps(self) -> [&'static str; 7] {
        if self.ru {
            [
                "Регион",
                "Система",
                "Программы",
                "Диск",
                "Доступ",
                "Проверка",
                "Установка",
            ]
        } else {
            [
                "Region", "System", "Software", "Disk", "Access", "Review", "Install",
            ]
        }
    }
}

pub const MIN_W: usize = 68;
pub const MIN_H: usize = 21;

#[derive(Clone, Copy)]
pub struct Area {
    pub x: usize,
    pub y: usize,
    pub w: usize,
    pub h: usize,
}

impl Area {
    pub fn screen(f: &Frame) -> Self {
        let w = (f.w - if f.w >= 112 { 12 } else { 4 }).min(140);
        let h = (f.h - if f.h >= 36 { 4 } else { 0 }).min(46);
        Self {
            x: (f.w - w) / 2,
            y: (f.h - h) / 2,
            w,
            h,
        }
    }

    pub fn right(self) -> usize {
        self.x + self.w
    }
    pub fn bottom(self) -> usize {
        self.y + self.h
    }
}

pub fn small(f: &mut Frame) -> bool {
    if f.w >= MIN_W && f.h >= MIN_H {
        return false;
    }
    for (n, line) in [
        "NixithOS Next",
        "Need 68 x 21",
        "Enlarge terminal",
        "or restart QEMU.",
        "Esc  Exit",
    ]
    .iter()
    .enumerate()
    {
        f.fit(0, n + 1, f.w, line, if n == 0 { MINT } else { INK }, BG);
    }
    true
}

/// Square pixels are pairs of half-block cells, never a bitmap or framebuffer.
fn tiles(
    f: &mut Frame,
    x: usize,
    y: usize,
    w: usize,
    h: usize,
    mut paint: impl FnMut(usize, usize) -> u8,
) {
    for j in 0..h / 2 {
        for i in 0..w {
            let a = paint(i, 2 * j);
            let b = paint(i, 2 * j + 1);
            let (c, fg, bg) = if a == b { (' ', INK, a) } else { ('▀', a, b) };
            f.point(x + i, y + j, c, fg, bg);
        }
    }
}

fn wordmark(f: &mut Frame, x: usize, y: usize) {
    // N i x i t h O S
    let letters: [([u8; 7], usize); 8] = [
        ([17, 25, 25, 21, 19, 19, 17], 5),
        ([1, 0, 1, 1, 1, 1, 1], 1),
        ([0, 0, 17, 10, 4, 10, 17], 5),
        ([1, 0, 1, 1, 1, 1, 1], 1),
        ([4, 4, 15, 4, 4, 4, 3], 4),
        ([8, 8, 14, 9, 9, 9, 9], 4),
        ([14, 17, 17, 17, 17, 17, 14], 5),
        ([15, 16, 16, 14, 1, 1, 30], 5),
    ];
    let mut at = x;
    for (idx, (strokes, width)) in letters.iter().enumerate() {
        let color = if idx >= 6 { MINT } else { INK };
        tiles(f, at, y, *width, 8, |i, j| {
            if j < 7 && strokes[j] & (1 << (width - 1 - i)) != 0 {
                color
            } else {
                BG
            }
        });
        at += width + 1;
    }
}

fn inside(x: f32, y: f32, polygon: &[(f32, f32)]) -> bool {
    let mut inside = false;
    let mut prev = polygon[polygon.len() - 1];
    for &(px, py) in polygon {
        if (py > y) != (prev.1 > y) && x < (prev.0 - px) * (y - py) / (prev.1 - py) + px {
            inside = !inside;
        }
        prev = (px, py);
    }
    inside
}

fn emblem(f: &mut Frame, x: usize, y: usize, w: usize, h: usize) {
    // Folded N above a double isometric guide, in the colours of the IWC wallpaper.
    tiles(f, x, y, w, h * 2, |i, j| {
        let px = (i as f32 + 0.5) / w as f32 * 64.;
        let py = (j as f32 + 0.5) / (h * 2) as f32 * 56.;
        let face = |p: &[(f32, f32)]| inside(px, py, p);
        if face(&[(13., 10.), (20., 5.), (28., 7.), (21., 12.)]) {
            return MINT;
        }
        if face(&[(39., 17.), (46., 12.), (54., 14.), (47., 19.)]) {
            return MINT;
        }
        if face(&[(47., 19.), (54., 14.), (54., 44.), (47., 49.)]) {
            return DEPTH;
        }
        if face(&[(39., 17.), (47., 19.), (47., 49.), (39., 47.)]) {
            return if py < 34. { SEA } else { 4 };
        }
        if face(&[(13., 10.), (21., 12.), (21., 42.), (13., 40.)]) {
            return if py < 26. { SEA } else { 4 };
        }
        if face(&[(21., 12.), (28., 7.), (39., 22.), (39., 36.)]) {
            return DEPTH;
        }
        if face(&[(21., 12.), (39., 36.), (39., 47.), (21., 23.)]) {
            return SEA;
        }
        if face(&[(21., 23.), (28., 32.), (28., 37.), (21., 42.)]) {
            return LINE;
        }
        let grid = (px - 32.).abs() * 0.49 + (py - 39.).abs();
        if (grid - 14.8).abs() < 0.38 {
            return LINE;
        }
        if (grid - 11.9).abs() < 0.35 {
            return WELL;
        }
        if grid < 14.5 {
            return PANEL;
        }
        if (px - 32.).abs() * 0.49 + (py - 21.).abs() < 26. {
            PANEL
        } else {
            BG
        }
    });
    for i in (0..w).step_by(4) {
        for j in (0..h).step_by(2) {
            if (i < w / 5 || i > w * 86 / 100) && j < h / 2 {
                f.point(x + i, y + j, '·', LINE, BG);
            }
        }
    }
    f.text(x + w - 9, y + 1, "─", SEA, BG);
    f.text(x + w - 6, y + 1, "■", LIME, BG);
    f.text(x + 3, y + h / 3, "+", TEAL, BG);
    f.text(x + 1, y + h / 3, "─", LINE, BG);
}

pub fn header(f: &mut Frame, theme: Theme, a: Area) {
    let y = a.y + usize::from(a.h >= 27);
    f.text(a.x, y, "▌▀▄▐", MINT, BG);
    f.text(a.x + 6, y, "NixithOS", WHITE, BG);
    f.text(a.x + 15, y, "Next", MINT, BG);
    if a.w >= 83 {
        f.text(a.x + 22, y, "/", LINE, BG);
        f.text(a.x + 25, y, theme.edition(), TEXT, BG);
    }
    if a.w >= 106 {
        let what = if theme.preview {
            theme.t("ДЕМО  /  БЕЗ ЗАПИСИ", "DEMO  /  READ ONLY")
        } else {
            "Linux 7.4.0    x86_64    UEFI"
        };
        f.end(
            a.right() - 20,
            y,
            what,
            if theme.preview { GOLD } else { TEXT },
            BG,
        );
    } else if theme.preview {
        f.end(a.right() - 17, y, "DEMO", GOLD, BG);
    }
    f.end(a.right() - 11, y, "Tab", QUIET, BG);
    for (i, (tag, on)) in [(" RU ", theme.ru), (" EN ", !theme.ru)].iter().enumerate() {
        let (fg, bg) = if *on { (MINT, WELL) } else { (QUIET, PANEL) };
        f.text(a.right() - 9 + i * 5, y, tag, fg, bg);
    }
    f.line(a.x, y + 1, a.w, LINE, BG);
    f.line(a.x, y + 1, 19, MINT, BG);
}

pub fn footer(f: &mut Frame, theme: Theme, a: Area, help: &[(&str, &str)], warning: &str) {
    let y = a.bottom() - if a.h >= 27 { 2 } else { 1 };
    if a.h >= 24 {
        f.line(a.x, y - 1, a.w, LINE, BG);
    }
    let mut x = a.x;
    for &(button, action) in help {
        let n = len(button) + len(action) + 3;
        if x + n > a.right() {
            break;
        }
        f.text(x, y, &format!(" {button} "), MINT, WELL);
        f.text(x + len(button) + 3, y, action, INK, BG);
        x += n + if a.w >= 100 { 4 } else { 2 };
    }
    let note = if warning.is_empty() {
        theme.t("Без сети", "Offline")
    } else {
        warning
    };
    if x + len(note) < a.right() {
        f.end(a.right(), y, note, QUIET, BG);
    }
}

pub fn welcome(f: &mut Frame, theme: Theme, cursor: usize) {
    let a = Area::screen(f);
    header(f, theme, a);
    let rich = a.h >= 32 && a.w >= 92;
    let roomy = a.h >= 38;
    let left = a.x
        + if a.w >= 111 {
            6
        } else if rich {
            3
        } else {
            1
        };
    let bw = if rich { 43 } else { (a.w - 2).min(40) };
    let start = a.y
        + if roomy {
            (a.h - 29) / 2
        } else if rich {
            5
        } else if a.h >= 26 {
            5
        } else {
            3
        };
    if rich {
        f.text(
            left,
            start,
            theme.t("У С Т А Н О В К А", "I N S T A L L E R"),
            TEAL,
            BG,
        );
        wordmark(f, left, start + 3);
        f.text(left, start + 8, "NEXT", MINT, BG);
        f.text(left + 7, start + 8, "/", LINE, BG);
        f.text(left + 10, start + 8, theme.edition(), TEXT, BG);
    } else {
        f.text(
            left,
            start,
            theme.t("Установка NixithOS Next", "Install NixithOS Next"),
            MINT,
            BG,
        );
    }
    let y = start + if rich { 11 } else { 2 };
    let tagline = if theme.preview {
        theme.t(
            "Демонстрация. Диски не используются.",
            "Demo mode. No drives will be accessed.",
        )
    } else {
        theme.t(
            "Установка с этого образа, без интернета.",
            "Install offline from this image.",
        )
    };
    f.fit(left, y, bw + 1, tagline, INK, BG);
    f.fit(
        left,
        y + 1,
        bw + 1,
        theme.t(
            "Перед записью вы проверите весь план.",
            "Review the full plan before writing.",
        ),
        TEXT,
        BG,
    );
    let first = y + if roomy { 5 } else { 3 };
    let spacing = if roomy {
        4
    } else if a.h >= 24 {
        3
    } else {
        2
    };
    for (i, title) in [
        theme.t("Начать установку", "Start installation"),
        theme.t("Как проходит установка", "Installation guide"),
        if theme.preview {
            theme.t("Выйти из демо", "Exit demo")
        } else {
            theme.t("Выключить", "Power off")
        },
    ]
    .iter()
    .enumerate()
    {
        let at = first + i * spacing;
        let (fg, bg) = if cursor == i {
            (BG, MINT)
        } else {
            (INK, PANEL)
        };
        let pad = usize::from(roomy);
        f.block(left, at - pad, bw, pad * 2 + 1, bg);
        f.text(left + 2, at, if cursor == i { "►" } else { " " }, fg, bg);
        f.text(left + 5, at, title, fg, bg);
        if cursor == i {
            f.end(left + bw - 2, at, "→", fg, bg);
        }
    }
    if a.w >= 88 {
        let width = (a.right() - left - bw - 3).min(68);
        let height = (width * 7 / 16).min(a.h - 10);
        let x = left + bw + 2 + (a.right() - left - bw - 2 - width) / 2;
        emblem(f, x, a.y + (a.h - height) / 2, width, height);
    } else if a.w >= 64 {
        let width = a.right() - left - bw - 3;
        let height = (width * 7 / 16).min(a.h - 9);
        emblem(f, left + bw + 3, a.y + (a.h - height) / 2, width, height);
    }
    footer(
        f,
        theme,
        a,
        &[
            ("↑↓", theme.t("Выбрать", "Select")),
            ("Enter", theme.t("Открыть", "Open")),
            ("F3", theme.t("Диски", "Storage")),
            ("F1", theme.t("Справка", "Help")),
            ("Tab", "RU / EN"),
        ],
        if theme.preview {
            "DEMO"
        } else if a.w < 84 {
            "7.4.0 / ninit"
        } else {
            "Linux 7.4.0  /  ninit"
        },
    );
}

pub fn page(f: &mut Frame, theme: Theme, step: usize, title: &str) -> Area {
    let a = Area::screen(f);
    header(f, theme, a);
    let top = a.y
        + if a.h >= 32 {
            5
        } else if a.h >= 27 {
            4
        } else {
            3
        };
    let bottom = a.bottom()
        - if a.h >= 27 {
            5
        } else if a.h >= 24 {
            3
        } else {
            2
        };
    let mut x = a.x;
    let tall = a.h >= 32;
    if a.w >= 106 && a.h >= 27 {
        let nav = if a.w >= 124 { 29 } else { 23 };
        f.text(x + 1, top, theme.t("ЭТАПЫ", "STEPS"), QUIET, BG);
        let stride = if a.h >= 40 {
            4
        } else if tall {
            3
        } else {
            2
        };
        for (i, s) in theme.steps().iter().enumerate() {
            let y = top + 3 + i * stride;
            let number = format!("{:02}", i + 1);
            let here = step == i;
            let bg = if here { WELL } else { BG };
            if here {
                let pad = usize::from(stride == 4);
                f.block(x, y - pad, nav - 2, 1 + 2 * pad, bg);
                for k in 0..=2 * pad {
                    f.point(x, y - pad + k, '▌', MINT, bg);
                }
            }
            f.text(
                x + 2,
                y,
                if i < step { "■ " } else { &number },
                if i < step {
                    SEA
                } else if here {
                    MINT
                } else {
                    QUIET
                },
                bg,
            );
            f.text(
                x + 7,
                y,
                s,
                if here {
                    WHITE
                } else if i < step {
                    TEXT
                } else {
                    QUIET
                },
                bg,
            );
        }
        for y in top..bottom {
            f.point(x + nav, y, '│', LINE, BG);
        }
        x += nav + 4;
    } else {
        let count = format!("{:02} / 07", step + 1);
        f.end(a.right(), top, &count, TEAL, BG);
    }
    let w = a.right() - x;
    f.text(x, top, title, WHITE, BG);
    if tall {
        let label = format!("{:02} / 07", step + 1);
        f.end(a.right(), top, &label, TEAL, BG);
        let n = (w as u64 * (step + 1) as u64 / 7) as usize;
        f.line(x, top + 2, w, LINE, BG);
        f.line(x, top + 2, n, MINT, BG);
    }
    let y = top + if tall { 4 } else { 2 };
    Area {
        x,
        y,
        w,
        h: bottom - y,
    }
}

pub fn info(f: &mut Frame, a: Area, title: &str, text: &str, fg: u8) {
    f.block(a.x, a.y, a.w, a.h, PANEL);
    for j in 0..a.h {
        f.point(a.x, a.y + j, '▌', fg, PANEL);
    }
    let pad = usize::from(a.h >= 4);
    f.fit(a.x + 3, a.y + pad, a.w - 5, title, fg, PANEL);
    if a.h >= 2 {
        f.wrapped(
            a.x + 3,
            a.y + pad + 1,
            a.w - 5,
            a.h - pad - 1,
            text,
            INK,
            PANEL,
        );
    }
}

pub fn row(
    f: &mut Frame,
    a: Area,
    y: usize,
    label: &str,
    value: &str,
    selected: bool,
    padded: bool,
    action: bool,
) {
    let bg = if selected && action {
        MINT
    } else if selected {
        WELL
    } else {
        PANEL
    };
    let fg = if selected && action {
        BG
    } else if selected {
        WHITE
    } else {
        INK
    };
    let val = if selected && action {
        BG
    } else if selected {
        MINT
    } else {
        TEXT
    };
    let pad = usize::from(padded);
    f.block(a.x, y - pad, a.w, 1 + 2 * pad, bg);
    if selected {
        for j in 0..=pad * 2 {
            f.point(a.x, y - pad + j, '▌', if action { DEPTH } else { MINT }, bg);
        }
    }
    let vlen = len(value).min(
        a.w.saturating_sub(12)
            .saturating_sub(len(label).min(a.w / 2)),
    );
    f.fit(a.x + 3, y, a.w - vlen - 8, label, fg, bg);
    f.fit(a.right() - 3 - vlen, y, vlen, value, val, bg);
}

pub fn meter(f: &mut Frame, a: Area, y: usize, value: u64, total: u64) {
    let count = (a.w as u64 * value / total.max(1)).min(a.w as u64) as usize;
    f.bar(a.x, y, a.w, WELL);
    f.bar(a.x, y, count, MINT);
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn layout_is_bounded_even_on_small_terminals() {
        for (w, h) in [
            (68, 21),
            (80, 24),
            (96, 32),
            (120, 40),
            (160, 50),
            (300, 90),
        ] {
            let mut f = Frame::new(w, h, false);
            let t = Theme {
                ru: true,
                workstation: true,
                preview: false,
            };
            welcome(&mut f, t, 0);
            let lines = f.lines();
            assert!(lines.iter().any(|l| l.contains("Начать установку")));
            assert!(lines.iter().any(|l| l.contains("Выключить")));
            let area = page(&mut f, t, 5, "Проверка");
            assert!(area.h >= 14 && area.w >= 64);
            assert!(area.right() <= w && area.bottom() <= h);
        }
    }
}
