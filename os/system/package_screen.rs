//! Render a package choice or its final diff using the installer cell renderer.
use super::{
    Frame, Notice, Picker, BAD, BG, DEPTH, GOLD, INK, LIME, MINT, PANEL, QUIET, SEA, TEAL, TEXT,
    WELL, WHITE,
};

fn description(name: &str) -> (&'static str, &'static str) {
    match name {
        "fd" => (
            "Поиск файлов по имени и пути",
            "Search files by name and path",
        ),
        "file" => (
            "Определение типа файла по его содержимому",
            "Identify file types from their contents",
        ),
        "fzf" => (
            "Интерактивный поиск и выбор строк",
            "Find and select lines interactively",
        ),
        "hello" => (
            "Пример программы из базового профиля",
            "Example command in the base profile",
        ),
        "hyperfine" => (
            "Сравнение времени работы команд",
            "Measure and compare command times",
        ),
        "jq" => (
            "Чтение и обработка данных JSON",
            "Read and transform JSON data",
        ),
        "micro" => (
            "Текстовый редактор для терминала",
            "A text editor for the terminal",
        ),
        "ripgrep" => (
            "Поиск текста в файлах командой rg",
            "Search file contents with rg",
        ),
        "tree" => ("Просмотр дерева каталогов", "Display a directory tree"),
        "which" => (
            "Путь к программе из переменной PATH",
            "Locate a program on PATH",
        ),
        _ => (
            "Пакет из локального каталога",
            "Package from the local catalogue",
        ),
    }
}

impl Picker {
    pub(super) fn paint(&self, f: &mut Frame) -> usize {
        let t = |a, b| self.t(a, b);
        if f.w < 64 || f.h < 18 {
            f.fit(0, 0, f.w, "NixithOS Next", MINT, BG);
            f.fit(
                0,
                2,
                f.w,
                t("Увеличьте окно до 64 x 18", "Resize to 64 x 18"),
                INK,
                BG,
            );
            f.fit(0, 3, f.w, t("Esc   Отмена", "Esc   Cancel"), TEXT, BG);
            return 0;
        }
        let visible = self.visible();
        let current = visible.get(self.cursor).map(|&i| &self.items[i]);
        let changes = self.count();
        let w = f.w.saturating_sub(if f.w >= 72 { 6 } else { 0 }).min(116);
        let h = f.h.min((self.items.len() + 16).clamp(23, 38));
        let x = (f.w - w) / 2;
        let y = (f.h - h) / 2;
        let right = x + w;
        let bottom = y + h;
        let side = if w >= 96 && h >= 22 { 31 } else { 0 };
        let split = right - side;
        let rows = h - 13;
        let offset = self
            .cursor
            .saturating_sub(rows / 2)
            .min(visible.len().saturating_sub(rows));
        let list = y + 7;
        let mut status = String::new();
        if !self.plain {
            status.push_str(t("Tab  EN", "Tab  RU"));
        }

        // Common header. All backgrounds stay within the Linux VT's eight colours.
        f.block(x, y, w, 3, PANEL);
        f.block(x, y, 1, 3, SEA);
        f.text(x + 3, y + 1, "▀▄▀", MINT, PANEL);
        f.text(x + 8, y + 1, "NixithOS Next", WHITE, PANEL);
        f.text(x + 24, y + 1, "~/profile.nith", TEXT, PANEL);
        f.end(right - 3, y + 1, &status, TEAL, PANEL);

        let title = if self.review {
            t("Проверка изменений", "Review changes")
        } else {
            t("Личные пакеты", "Personal packages")
        };
        f.text(x + 2, y + 4, title, WHITE, BG);
        let info = if self.review {
            format!("{}  {}   /   2", t("Шаг", "Step"), 2)
        } else if self.query.is_empty() {
            format!(
                "{}   {} / {}",
                t("Локальный каталог", "Local catalogue"),
                visible.len(),
                self.items.len()
            )
        } else {
            let from = self.query.len().saturating_sub(w - 43);
            format!(
                "{}   {}_   {}",
                t("Поиск", "Find"),
                &self.query[from..],
                visible.len()
            )
        };
        f.end(
            right - 2,
            y + 4,
            &info,
            if self.query.is_empty() || self.review {
                TEXT
            } else {
                MINT
            },
            BG,
        );

        let active = split - 32;
        let draft = split - 21;
        let proposed = split - 10;
        f.block(x, list - 1, split - x, rows + 1, PANEL);
        f.bar(x, list - 1, split - x, WELL);
        for (at, label) in [
            (x + 5, t("Пакет", "Package")),
            (active, t("Сейчас", "Active")),
            (draft, t("В файле", "Draft")),
            (proposed, t("Выбор", "Choice")),
        ] {
            f.text(at, list - 1, label, TEXT, WELL);
        }
        if visible.is_empty() {
            f.text(
                x + 5,
                list + 1,
                t(
                    "Ничего не найдено. Ctrl+U сбросит поиск.",
                    "No matches. Ctrl+U clears the search.",
                ),
                GOLD,
                PANEL,
            );
        }
        for (n, &index) in visible.iter().enumerate().skip(offset).take(rows) {
            let p = &self.items[index];
            let line = list + n - offset;
            let selected = n == self.cursor;
            let back = if selected { DEPTH } else { PANEL };
            let fg = if selected { WHITE } else { INK };
            if selected {
                f.bar(x, line, split - x, back);
                f.text(x + 1, line, "►", MINT, back);
            }
            if p.changed() {
                let (mark, color) = if p.wanted { ("+", LIME) } else { ("-", GOLD) };
                f.text(x + 3, line, mark, color, back);
            }
            f.fit(x + 5, line, active - x - 7, &p.name, fg, back);
            let inactive = if selected { INK } else { QUIET };
            for (at, state) in [(active, p.active), (draft, p.draft.unwrap_or(false))] {
                let (text, color) = if state {
                    (t("да", "yes"), fg)
                } else {
                    (t("нет", "no"), inactive)
                };
                f.text(at, line, text, color, back);
            }
            let (mark, color) = if p.fixed() && p.wanted {
                (t("база", "base"), TEXT)
            } else if p.wanted {
                ("[+]", MINT)
            } else {
                ("[ ]", inactive)
            };
            f.text(proposed, line, mark, color, back);
        }

        let added = self
            .items
            .iter()
            .filter(|p| p.changed() && p.wanted)
            .count();
        let counts = format!("+{}   -{}", added, changes - added);
        if side > 0 {
            let left = split + 3;
            f.block(split + 1, list - 1, side - 1, rows + 1, WELL);
            f.text(left, list, t("О ПАКЕТЕ", "ABOUT"), TEAL, WELL);
            if let Some(p) = current {
                f.fit(left, list + 2, side - 5, &p.name, WHITE, WELL);
                let (ru, en) = description(&p.name);
                f.wrapped(left, list + 3, side - 5, 3, t(ru, en), INK, WELL);
                if p.fixed() {
                    f.text(
                        left,
                        list + 6,
                        t("Базовый пакет", "Base package"),
                        GOLD,
                        WELL,
                    );
                }
            }
            f.text(left, list + rows - 1, t("Правки", "Edits"), TEXT, WELL);
            f.end(right - 2, list + rows - 1, &counts, MINT, WELL);
        }

        let foot = bottom - 6;
        f.line(x, foot, w, WELL, BG);
        let position = format!(
            "{} / {}",
            usize::from(!visible.is_empty()) + self.cursor,
            visible.len()
        );
        f.end(right - 2, foot + 1, &position, TEAL, BG);
        if self.review {
            f.text(
                x + 2,
                foot + 1,
                t(
                    "Будет записан только ~/profile.nith",
                    "Only ~/profile.nith will be saved",
                ),
                MINT,
                BG,
            );
            f.text(
                x + 2,
                foot + 2,
                t(
                    "Затем проверьте весь черновик через nixith plan.",
                    "Then check the full draft with nixith plan.",
                ),
                TEXT,
                BG,
            );
            f.text(
                x + 2,
                foot + 3,
                t(
                    "Активный профиль останется прежним.",
                    "Your active profile will stay unchanged.",
                ),
                TEXT,
                BG,
            );
        } else {
            let summary = format!(
                "{}   {}     {}",
                t("Изменения", "Changes"),
                counts,
                t("Пробел  выбрать", "Space  toggle")
            );
            f.text(x + 2, foot + 1, &summary, MINT, BG);
            let (message, color) = match self.notice {
                Notice::Locked => (
                    t(
                        "Базовый пакет нужен при запуске системы.",
                        "The base profile needs this package.",
                    ),
                    GOLD,
                ),
                Notice::Rejected => (
                    t(
                        "Проверка не прошла. Проверьте пакеты и службы.",
                        "Check failed. Review package and service requirements.",
                    ),
                    BAD,
                ),
                Notice::Unchanged => (
                    t(
                        "В файле уже выбран этот набор.",
                        "The draft already has this selection.",
                    ),
                    GOLD,
                ),
                Notice::None => {
                    if let Some(p) = current.filter(|_| side == 0) {
                        let (ru, en) = description(&p.name);
                        (t(ru, en), INK)
                    } else {
                        (
                            t(
                                "Введите имя для поиска. Ctrl+U очистит строку.",
                                "Type to search. Ctrl+U clears the filter.",
                            ),
                            TEXT,
                        )
                    }
                }
            };
            f.text(x + 2, foot + 2, message, color, BG);
            f.text(
                x + 2,
                foot + 3,
                t(
                    "Запись только после проверки. Сеанс не изменится.",
                    "Review before saving. Your session stays unchanged.",
                ),
                TEXT,
                BG,
            );
        }
        // A clipped row is never the only way to distinguish long names.
        // Catalog names are ASCII, up to 128 bytes, so three lines suffice.
        if let Some(p) =
            current.filter(|p| p.name.len() > active - x - 7 && self.notice == Notice::None)
        {
            f.block(x, foot + 1, w, 3, BG);
            for (i, start) in (0..p.name.len()).step_by(w - 4).enumerate() {
                let end = (start + w - 4).min(p.name.len());
                f.text(x + 2, foot + 1 + i, &p.name[start..end], MINT, BG);
            }
        }
        f.bar(x, bottom - 1, w, WELL);
        let (primary, keys) = if self.review {
            (
                t(" F10  Сохранить ", " F10  Save draft "),
                t("←  Назад     Esc  Отмена", "←  Back     Esc  Cancel"),
            )
        } else {
            (
                t(" Enter  Проверить ", " Enter  Review "),
                t("↑↓  Выбор    Esc  Отмена", "↑↓  Move    Esc  Cancel"),
            )
        };
        f.text(x + 1, bottom - 1, primary, BG, MINT);
        f.end(right - 2, bottom - 1, keys, WHITE, WELL);
        rows
    }
}
