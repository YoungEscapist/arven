//! A read-only view of installer eligibility. No File, serial number, device
//! identity or write-capable Disk enters this UI, even in the live installer.
use crate::design::{footer, header, info, Area, Theme};
use crate::terminal::*;
use crate::wizard::view_port;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Skip {
    Usb,
    Removable,
    Sector,
    Busy,
    ReadOnly,
    Partitioned,
    Small,
    Large,
    Metadata,
}

pub struct DriveInfo {
    pub name: String,
    pub size: Option<u64>,
    pub skipped: Option<Skip>,
}

impl DriveInfo {
    fn bus(&self) -> &'static str {
        if self.skipped == Some(Skip::Usb) {
            "USB"
        } else if self.name.starts_with("vd") {
            "VirtIO"
        } else if self.name.starts_with("nvme") {
            "NVMe"
        } else {
            "SATA / SCSI"
        }
    }

    fn status(&self, t: Theme) -> &'static str {
        use Skip::*;
        match self.skipped {
            None => t.t("Кандидат", "Candidate"),
            Some(Usb) => "USB",
            Some(Removable) => t.t("Съёмный", "Removable"),
            Some(Sector) => t.t("Не 512 Б", "Not 512 B"),
            Some(Busy) => t.t("Занят", "Busy"),
            Some(ReadOnly) => t.t("Только чтение", "Read only"),
            Some(Partitioned) => t.t("Есть разделы", "Has partitions"),
            Some(Small) => t.t("Малый объём", "Too small"),
            Some(Large) => t.t("Большой объём", "Too large"),
            Some(Metadata) => t.t("Нет сведений", "Unavailable"),
        }
    }

    fn description(&self, t: Theme) -> &'static str {
        use Skip::*;
        match self.skipped {
            None => t.t(
                "Параметры подходят. На шаге выбора проверим, что весь диск пуст.",
                "The drive meets the initial requirements. Choose it on the disk step to check the entire drive for data."),
            Some(Usb | Removable) => t.t(
                "Установка на USB и съёмные носители отключена. Выберите внутренний диск.",
                "USB and removable media are excluded. Choose an internal drive."),
            Some(Sector) => t.t(
                "Нужен логический сектор размером 512 байт.",
                "The installer requires a logical sector size of 512 bytes."),
            Some(Busy) => t.t(
                "Диск связан с другими блочными устройствами. Нужен отдельный свободный диск.",
                "This device depends on other drives or is in use. Choose a separate, unused drive."),
            Some(ReadOnly) => t.t(
                "Ядро сообщает, что запись на этот диск запрещена.",
                "The kernel reports that this drive is read-only."),
            Some(Partitioned) => t.t(
                "На диске уже есть разделы. Установщик их не изменяет.",
                "There are partitions on this drive. Setup leaves them untouched."),
            Some(Small | Large) => t.t(
                "Поддерживаются диски от 512 МиБ до 16 ТиБ включительно.",
                "Supported sizes range from 512 MiB to 16 TiB inclusive."),
            Some(Metadata) => t.t(
                "Не удалось проверить параметры диска. Обновите список клавишей F5.",
                "Drive information could not be verified. Press F5 to refresh."),
        }
    }
}

fn capacity(size: Option<u64>) -> String {
    match size {
        None => "-".into(),
        Some(n) if n > 16u64 << 40 => ">16 TiB".into(),
        Some(n) if n >= 1 << 40 && n % (1 << 40) == 0 => format!("{} TiB", n >> 40),
        Some(n) if n >= 1 << 30 && n % (1 << 30) == 0 => format!("{} GiB", n >> 30),
        Some(n) if n >= 1 << 40 => format!("{} GiB", n >> 30),
        Some(n) if n > 0 && n < 1 << 20 => "<1 MiB".into(),
        Some(n) => format!("{} MiB", n >> 20),
    }
}

pub fn draw(f: &mut Frame, t: Theme, snapshot: Option<&[DriveInfo]>, at: usize, scan: u32) {
    let a = Area::screen(f);
    header(f, t, a);
    let rows = snapshot.unwrap_or_default();
    let count = rows.iter().filter(|d| d.skipped.is_none()).count();
    let roomy = a.h >= 32;
    let x = a.x + if a.w >= 108 { 4 } else { 0 };
    let width = a.w - 2 * (x - a.x);
    let right = x + width;
    let title = a.y
        + if roomy {
            5
        } else if a.h >= 27 {
            4
        } else {
            3
        };
    f.text(x, title, t.t("Обзор дисков", "Storage overview"), WHITE, BG);
    if scan > 1 {
        f.text(
            x + 20,
            title,
            &format!("{} {}", t.t("Поиск", "Scan"), scan),
            TEAL,
            BG,
        );
    }
    if snapshot.is_some() {
        let counter = format!(
            "{}   {} / {}",
            t.t("Кандидаты", "Candidates"),
            count,
            rows.len()
        );
        f.end(right, title, &counter, MINT, BG);
    }
    let head = title + if roomy { 3 } else { 2 };
    let bus = x + 20 + (width - 64) / 4;
    let status = right - 17 - (width - 64) / 5;
    let size_end = status - 3;
    f.text(x + 2, head, t.t("ДИСК", "DRIVE"), QUIET, BG);
    f.text(bus, head, t.t("ИНТЕРФЕЙС", "INTERFACE"), QUIET, BG);
    f.end(size_end, head, t.t("ОБЪЁМ", "SIZE"), QUIET, BG);
    f.text(status, head, t.t("СТАТУС", "STATUS"), QUIET, BG);
    let note_h = if roomy { 6 } else { 4 };
    let note_y = a.bottom()
        - note_h
        - if a.h >= 27 {
            4
        } else if a.h >= 24 {
            3
        } else {
            2
        };
    let first = head + if roomy { 2 } else { 1 };
    let space = note_y - first - 1;
    let step = if space >= 18 {
        3
    } else if space >= 12 {
        2
    } else {
        1
    };
    let visible = space / step;
    let start = view_port(at, rows.len(), visible);
    for (i, d) in rows.iter().enumerate().skip(start).take(visible) {
        let top = first + step * (i - start);
        let y = top + usize::from(step == 3);
        let (fg, bg, badge) = if i == at {
            (BG, MINT, BG)
        } else {
            (INK, PANEL, if d.skipped.is_none() { LIME } else { GOLD })
        };
        f.block(x, top, width, if step == 2 { 1 } else { step }, bg);
        f.fit(x + 2, y, bus - x - 3, &format!("/dev/{}", d.name), fg, bg);
        f.text(bus, y, d.bus(), fg, bg);
        f.end(size_end, y, &capacity(d.size), fg, bg);
        f.text(status, y, d.status(t), badge, bg);
    }
    if rows.len() > visible {
        f.end(
            right,
            note_y - 1,
            &format!("{} / {}", at + 1, rows.len()),
            TEAL,
            BG,
        );
    }
    let (label, message, accent) = if let Some(d) = rows.get(at) {
        (
            t.t("Содержимое не проверялось", "Contents not checked"),
            d.description(t),
            if d.skipped.is_some() { GOLD } else { MINT },
        )
    } else if snapshot.is_none() {
        (
            t.t("Нет доступа к списку дисков", "Cannot read drive list"),
            t.t(
                "Нажмите F5 для повторной попытки.",
                "Press F5 to try again.",
            ),
            BAD,
        )
    } else {
        (
            t.t(
                "Поддерживаемые диски не обнаружены",
                "No supported drives found",
            ),
            t.t(
                "Показаны только целые диски sd, vd и NVMe. F5 повторяет поиск.",
                "Only whole sd, vd and NVMe drives are shown. Press F5 to rescan.",
            ),
            GOLD,
        )
    };
    info(
        f,
        Area {
            x,
            y: note_y,
            w: width,
            h: note_h,
        },
        label,
        message,
        accent,
    );
    footer(
        f,
        t,
        a,
        &[
            ("↑↓", t.t("Диск", "Drive")),
            ("F5", t.t("Обновить", "Refresh")),
            ("Esc", t.t("Назад", "Back")),
            ("Tab", "RU / EN"),
        ],
        t.t("Без записи", "Read only"),
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::design::{MIN_H, MIN_W};

    #[test]
    fn overview_scrolls_and_keeps_actions_in_narrow_terminals() {
        let rows: Vec<_> = (0..60)
            .map(|i| DriveInfo {
                name: format!("nvme{i}n1"),
                size: Some(512 << 20),
                skipped: if i == 59 {
                    Some(Skip::Partitioned)
                } else {
                    None
                },
            })
            .collect();
        for (w, h) in [
            (MIN_W, MIN_H),
            (80, 25),
            (91, 32),
            (112, 36),
            (140, 45),
            (185, 60),
        ] {
            for ru in [true, false] {
                let t = Theme {
                    ru,
                    workstation: true,
                    preview: false,
                };
                let mut f = Frame::new(w, h, false);
                draw(&mut f, t, Some(&rows), 59, 2);
                let lines = f.lines();
                let last = lines
                    .iter()
                    .find(|line| line.contains("/dev/nvme59n1"))
                    .unwrap();
                for label in ["512 MiB", "NVMe", t.t("Есть разделы", "Has partitions")] {
                    assert!(last.contains(label), "{w}x{h}: {last}");
                }
                let text = lines.join("\n");
                assert!(!text.contains("/dev/nvme0n1"));
                for label in [
                    "59 / 60",
                    "60 / 60",
                    "F5",
                    "Esc",
                    "Tab",
                    t.t("Поиск 2", "Scan 2"),
                ] {
                    assert!(text.contains(label), "{w}x{h}: {text}");
                }
            }
        }
    }

    #[test]
    fn capacity_keeps_the_supported_limits_distinct() {
        assert_eq!(capacity(Some((512 << 20) - 512)), "511 MiB");
        assert_eq!(capacity(Some(512 << 20)), "512 MiB");
        assert_eq!(capacity(Some(16u64 << 40)), "16 TiB");
        assert_eq!(capacity(Some((16u64 << 40) + 512)), ">16 TiB");
    }

    #[test]
    fn missing_inventory_is_distinct_from_an_empty_list() {
        let t = Theme {
            ru: false,
            workstation: false,
            preview: false,
        };
        for (snapshot, expected) in [
            (None, "Cannot read drive list"),
            (Some(&[][..]), "No supported drives"),
        ] {
            let mut f = Frame::new(MIN_W, MIN_H, true);
            draw(&mut f, t, snapshot, 0, 1);
            let text = f.lines().join("\n");
            assert!(text.contains(expected));
            assert!(!text.contains("/dev/"));
        }
    }
}
