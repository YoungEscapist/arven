//! Small, cell-based VT renderer for Linux tty1 and a serial terminal.
//! Only known escape codes leave the renderer. Untrusted labels are text.
use crate::raw_mode::RawMode;
use std::fmt::Write as _;
use std::io::{self, Write};

pub const BG: u8 = 0;
pub const PANEL: u8 = 1;
pub const WELL: u8 = 2;
pub const LINE: u8 = 3;
pub const DEPTH: u8 = 4;
pub const SEA: u8 = 5;
pub const MINT: u8 = 6;
pub const INK: u8 = 7;
pub const QUIET: u8 = 8;
pub const BAD: u8 = 9;
pub const LIME: u8 = 10;
pub const GOLD: u8 = 11;
pub const TEAL: u8 = 12;
pub const TEXT: u8 = 13;
pub const WHITE: u8 = 15;

const RGB: [u32; 16] = [
    0x0b1921, 0x112630, 0x193942, 0x2d515b, 0x21636a, 0x45a997, 0x8beac9, 0xdeeef0, 0x709397,
    0xff918a, 0xcbef9c, 0xf2d092, 0x63c1b4, 0xa2bec2, 0xbcf4dc, 0xf2fbf8,
];

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Key {
    Up,
    Down,
    Left,
    Right,
    PgUp,
    PgDn,
    Home,
    End,
    Enter,
    Tab,
    Escape,
    Backspace,
    Delete,
    Clear,
    Help,
    Layout,
    Inventory,
    Rescan,
    Next,
    Byte(u8),
    Other,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cell {
    pub ch: char,
    pub fg: u8,
    pub bg: u8,
}

const EMPTY: Cell = Cell {
    ch: ' ',
    fg: INK,
    bg: BG,
};

pub fn len(s: &str) -> usize {
    s.chars().count()
}

pub struct Frame {
    pub w: usize,
    pub h: usize,
    cells: Vec<Cell>,
    plain: bool,
}

impl Frame {
    pub fn new(w: usize, h: usize, plain: bool) -> Self {
        Self {
            w,
            h,
            cells: vec![EMPTY; w * h],
            plain,
        }
    }

    pub fn point(&mut self, x: usize, y: usize, ch: char, fg: u8, bg: u8) {
        if x >= self.w || y >= self.h {
            return;
        }
        let ch = if ch.is_control() {
            ' '
        } else if self.plain {
            match ch {
                '─' => '-',
                '│' => '|',
                '┌' | '┐' | '└' | '┘' | '┬' | '┴' | '┤' | '├' => '+',
                '▀' | '▄' | '█' | '▒' | '░' | '■' => '#',
                '·' | '•' => '.',
                '○' => 'o',
                '↓' => 'v',
                '↑' => '^',
                '→' | '►' => '>',
                '←' => '<',
                c if c.is_ascii() => c,
                _ => '*',
            }
        } else {
            ch
        };
        self.cells[y * self.w + x] = Cell { ch, fg, bg };
    }

    pub fn bar(&mut self, x: usize, y: usize, width: usize, bg: u8) {
        for col in x..(x + width).min(self.w) {
            self.point(col, y, ' ', INK, bg);
        }
    }

    pub fn block(&mut self, x: usize, y: usize, w: usize, h: usize, bg: u8) {
        for row in y..(y + h).min(self.h) {
            self.bar(x, row, w, bg);
        }
    }

    pub fn line(&mut self, x: usize, y: usize, w: usize, fg: u8, bg: u8) {
        for i in 0..w {
            self.point(x + i, y, '─', fg, bg);
        }
    }

    pub fn text(&mut self, x: usize, y: usize, s: &str, fg: u8, bg: u8) {
        for (i, c) in s.chars().enumerate() {
            self.point(x + i, y, c, fg, bg);
        }
    }

    pub fn fit(&mut self, x: usize, y: usize, width: usize, s: &str, fg: u8, bg: u8) {
        if len(s) <= width {
            self.text(x, y, s, fg, bg);
            return;
        }
        for (i, c) in s.chars().take(width.saturating_sub(2)).enumerate() {
            self.point(x + i, y, c, fg, bg);
        }
        if width >= 2 {
            self.text(x + width - 2, y, "..", fg, bg);
        }
    }

    pub fn end(&mut self, x: usize, y: usize, s: &str, fg: u8, bg: u8) {
        self.text(x.saturating_sub(len(s)), y, s, fg, bg);
    }

    pub fn wrapped(&mut self, x: usize, y: usize, w: usize, lines: usize, s: &str, fg: u8, bg: u8) {
        let mut line = String::new();
        let mut row = 0;
        for word in s.split_whitespace() {
            if !line.is_empty() && len(&line) + 1 + len(word) > w {
                self.fit(x, y + row, w, &line, fg, bg);
                row += 1;
                if row == lines {
                    return;
                }
                line.clear();
            }
            if !line.is_empty() {
                line.push(' ');
            }
            line.push_str(word);
        }
        if row < lines {
            self.fit(x, y + row, w, &line, fg, bg);
        }
    }

    #[cfg(test)]
    pub fn lines(&self) -> Vec<String> {
        self.cells
            .chunks(self.w)
            .map(|row| row.iter().map(|c| c.ch).collect())
            .collect()
    }
}

#[repr(C)]
#[derive(Default)]
struct Size {
    rows: u16,
    cols: u16,
    xp: u16,
    yp: u16,
}

#[repr(C)]
struct PollFd {
    fd: i32,
    events: i16,
    revents: i16,
}

extern "C" {
    fn ioctl(fd: i32, request: usize, ...) -> i32;
    fn poll(fds: *mut PollFd, count: usize, timeout: i32) -> i32;
    fn read(fd: i32, buf: *mut std::ffi::c_void, count: usize) -> isize;
    fn tcflush(fd: i32, queue: i32) -> i32;
}

fn size() -> (usize, usize) {
    let mut s = Size::default();
    if unsafe { ioctl(1, 0x5413usize, &mut s) } == 0 && s.cols > 0 && s.rows > 0 {
        (usize::from(s.cols).min(400), usize::from(s.rows).min(160))
    } else {
        (80, 24)
    }
}

pub fn pending(ms: i32) -> io::Result<bool> {
    let mut f = PollFd {
        fd: 0,
        events: 1,
        revents: 0,
    };
    loop {
        let n = unsafe { poll(&mut f, 1, ms) };
        if n >= 0 {
            return Ok(n > 0);
        }
        let e = io::Error::last_os_error();
        if e.kind() != io::ErrorKind::Interrupted {
            return Err(e);
        }
    }
}

fn byte() -> io::Result<u8> {
    let mut b = 0u8;
    loop {
        match unsafe { read(0, std::ptr::addr_of_mut!(b).cast(), 1) } {
            1 => return Ok(b),
            0 => return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "input closed")),
            _ => {
                let e = io::Error::last_os_error();
                if e.kind() != io::ErrorKind::Interrupted {
                    return Err(e);
                }
            }
        }
    }
}

fn sequence(seq: &[u8]) -> Key {
    use Key::*;
    match seq {
        b"[A" | b"OA" => Up,
        b"[B" | b"OB" => Down,
        b"[C" | b"OC" => Right,
        b"[D" | b"OD" => Left,
        b"[5~" => PgUp,
        b"[6~" => PgDn,
        b"[H" | b"OH" | b"[1~" => Home,
        b"[F" | b"OF" | b"[4~" => End,
        b"[3~" => Delete,
        b"[[A" | b"OP" | b"[11~" => Help,
        b"[[B" | b"OQ" | b"[12~" => Layout,
        b"[[C" | b"OR" | b"[13~" => Inventory,
        b"[[E" | b"[15~" => Rescan,
        b"[21~" => Next,
        b"[Z" => Up,
        _ => Other,
    }
}

pub fn key() -> io::Result<Key> {
    use Key::*;
    let k = byte()?;
    Ok(match k {
        3 | 4 => Escape,
        8 | 127 => Backspace,
        9 => Tab,
        10 | 13 => Enter,
        21 => Clear,
        27 => {
            if !pending(75)? {
                return Ok(Escape);
            }
            let mut buf = [0; 16];
            buf[0] = byte()?;
            if !matches!(buf[0], b'[' | b'O') {
                return Ok(Escape);
            }
            for n in 1..buf.len() {
                if !pending(75)? {
                    return Ok(Other);
                }
                buf[n] = byte()?;
                if buf[n].is_ascii_alphabetic() || buf[n] == b'~' {
                    return Ok(sequence(&buf[..=n]));
                }
            }
            Other
        }
        32..=255 => Byte(k),
        _ => Other,
    })
}

pub fn flush_keys() -> io::Result<()> {
    if unsafe { tcflush(0, 0) } < 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(())
}

pub struct Terminal {
    _guard: RawMode,
    vt: bool,
    plain: bool,
    last: Option<Frame>,
}

impl Terminal {
    pub fn open(vt: bool, plain: bool) -> io::Result<Self> {
        let mut term = Self {
            _guard: RawMode::start(true)?,
            vt,
            plain,
            last: None,
        };
        let mut buf = String::new();
        if vt {
            // Linux vt.c takes ANSI colour numbers. This sequence must never
            // reach the host terminal over a serial connection.
            for (i, rgb) in RGB.iter().enumerate() {
                write!(buf, "\x1b]P{i:x}{rgb:06x}").unwrap();
            }
        } else {
            buf.push_str("\x1b[?1049h");
        }
        buf.push_str("\x1b[?25l\x1b[0m\x1b[2J\x1b[H");
        send(&buf)?;
        term.invalidate();
        Ok(term)
    }

    pub fn invalidate(&mut self) {
        self.last = None;
    }
    pub fn frame(&self) -> Frame {
        let (w, h) = size();
        Frame::new(w, h, self.plain)
    }
    pub fn dimensions_changed(&self) -> bool {
        self.last.as_ref().is_some_and(|f| (f.w, f.h) != size())
    }

    pub fn show(&mut self, f: Frame) -> io::Result<()> {
        let before = self.last.as_ref().filter(|o| o.w == f.w && o.h == f.h);
        let mut buf = String::new();
        if before.is_none() {
            style(&mut buf, INK, BG, self.vt);
            buf.push_str("\x1b[2J\x1b[H");
        }
        let mut current = None;
        for (y, row) in f.cells.chunks(f.w).enumerate() {
            let at = y * f.w;
            let changed = |i: usize| row[i] != before.map_or(EMPTY, |old| old.cells[at + i]);
            let Some(start) = (0..row.len()).find(|&i| changed(i)) else {
                continue;
            };
            let end = (start..row.len()).rfind(|&i| changed(i)).unwrap();
            write!(buf, "\x1b[{};{}H", y + 1, start + 1).unwrap();
            for c in &row[start..=end] {
                if current != Some((c.fg, c.bg)) {
                    style(&mut buf, c.fg, c.bg, self.vt);
                    current = Some((c.fg, c.bg));
                }
                buf.push(c.ch);
            }
        }
        if !buf.is_empty() {
            buf.push_str("\x1b[0m\x1b[H");
            send(&buf)?;
        }
        self.last = Some(f);
        Ok(())
    }
}

fn style(buf: &mut String, fg: u8, bg: u8, vt: bool) {
    if vt {
        write!(
            buf,
            "\x1b[0;{}{};{}m",
            if fg >= 8 { "1;" } else { "" },
            30 + fg % 8,
            40 + bg % 8
        )
        .unwrap();
    } else {
        let f = RGB[fg as usize];
        let b = RGB[bg as usize];
        write!(
            buf,
            "\x1b[0;38;2;{};{};{};48;2;{};{};{}m",
            f >> 16,
            (f >> 8) & 255,
            f & 255,
            b >> 16,
            (b >> 8) & 255,
            b & 255
        )
        .unwrap();
    }
}

fn send(buf: &str) -> io::Result<()> {
    let mut out = io::stdout().lock();
    out.write_all(buf.as_bytes())?;
    out.flush()
}

impl Drop for Terminal {
    fn drop(&mut self) {
        let _ = send(if self.vt {
            "\x1b[0m\x1b]R\x1b[?25h\x1b[2J\x1b[H"
        } else {
            "\x1b[0m\x1b[?25h\x1b[?1049l"
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn navigation_keys_on_linux_and_xterm() {
        for (raw, expected) in [
            ("[A", Key::Up),
            ("OD", Key::Left),
            ("[3~", Key::Delete),
            ("[[A", Key::Help),
            ("OP", Key::Help),
            ("[[C", Key::Inventory),
            ("OR", Key::Inventory),
            ("[13~", Key::Inventory),
            ("[[E", Key::Rescan),
            ("[21~", Key::Next),
            ("[999~", Key::Other),
        ] {
            assert_eq!(sequence(raw.as_bytes()), expected);
        }
    }

    #[test]
    fn labels_cannot_emit_terminal_controls() {
        let mut f = Frame::new(14, 3, false);
        f.fit(0, 0, 10, "abc\x1b[0m\r\nxxxx", MINT, BG);
        assert!(f.lines().iter().all(|l| !l.chars().any(char::is_control)));
        assert!(f.lines()[0].starts_with("abc [0m .."));
    }

    #[test]
    fn serial_link_uses_no_linux_palette_sequences() {
        let mut out = String::new();
        style(&mut out, WHITE, BG, false);
        assert!(out.starts_with("\x1b[0;38;2;") && !out.contains(']'));
    }
}
