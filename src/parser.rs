//! Nith v0 service declarations. Dependency and graph checks run after parsing.
use super::{credentials, Credentials, Identity, Profile, RestartPolicy, Workload};
use crate::{StartMode, Unit};
use std::collections::BTreeSet;
use std::ops::Range;

pub enum Declaration {
    Import(String),
    System(super::System),
    Packages {
        lock: String,
        system: String,
        names: Option<Vec<String>>,
        optional: Vec<String>,
    },
    Unit(Unit),
}

pub struct Item {
    pub line: usize,
    pub column: usize,
    pub declaration: Declaration,
}

/// Parse one UTF-8 module without performing any file IO.
pub fn parse(input: &str) -> Result<Vec<Item>, String> {
    parse_with_package_span(input).map(|(items, _)| items)
}

/// Compile a standalone source selection. A selection deliberately has no
/// Declaration variant: a service or user profile must not ignore its flags.
/// Only nit can authenticate the recipe and decide which choices are legal.
pub fn source_options(input: &str) -> Result<String, String> {
    use std::collections::BTreeMap;
    use std::fmt::Write;

    fn separator(parser: &mut Parser<'_>) -> Result<(), String> {
        if !parser.rest.starts_with(['}', ' ', '\t', '\r', '\n', '#']) {
            return Err(parser.error("expected whitespace between source fields"));
        }
        parser.skip_space()
    }

    let mut parser = Parser { input, rest: input };
    parser.skip_space()?;
    let start = parser;
    if parser.name()? != "source" || !parser.rest.starts_with([' ', '\t', '\r', '\n', '#']) {
        return Err(start.error("expected 'source' and a package name"));
    }
    parser.skip_space()?;
    let package = parser.string()?;
    if !super::packages::token(&package, b"_-") {
        return Err(start.error("invalid source package name"));
    }
    parser.skip_space()?;
    parser.expect('{')?;
    let mut systems = BTreeMap::new();
    let mut flags = BTreeMap::new();
    let mut fields = BTreeSet::new();
    while !parser.eat('}') {
        let at = parser;
        let key = parser.name()?;
        if !fields.insert(key) {
            return Err(at.error(format!("repeated source field {key}")));
        }
        parser.skip_space()?;
        parser.expect('=')?;
        match key {
            "build_system" | "system" => {
                let value = parser.string()?;
                if !matches!(value.as_str(), "x86_64-linux" | "aarch64-linux") {
                    return Err(at.error(format!("unsupported {key}")));
                }
                systems.insert(key, value);
            }
            "flags" => {
                parser.expect('{')?;
                while !parser.eat('}') {
                    let flag_at = parser;
                    let flag = parser.name()?;
                    if !super::packages::token(flag, b"_-") {
                        return Err(flag_at.error("invalid source flag name"));
                    }
                    if flags.len() >= 16 {
                        return Err(flag_at.error("at most 16 source flags"));
                    }
                    parser.skip_space()?;
                    parser.expect('=')?;
                    let value_at = parser;
                    let value = match parser.name()? {
                        "true" => 1,
                        "false" => 0,
                        _ => return Err(value_at.error("expected true or false")),
                    };
                    if flags.insert(flag, value).is_some() {
                        return Err(flag_at.error(format!("repeated source flag {flag}")));
                    }
                    separator(&mut parser)?;
                }
            }
            _ => return Err(at.error(format!("unknown source field {key}"))),
        }
        separator(&mut parser)?;
    }
    parser.skip_space()?;
    if !parser.rest.is_empty() {
        return Err(parser.error("expected a single source selection"));
    }
    for key in ["build_system", "system", "flags"] {
        if !fields.contains(key) {
            return Err(start.error(format!("missing source field {key}")));
        }
    }
    let mut text = format!(
        "nith-source-options-1\t{package}\t{}\t{}\t{}\n",
        systems["build_system"],
        systems["system"],
        flags.len()
    );
    for (flag, value) in flags {
        writeln!(text, "flag\t{flag}\t{value}").unwrap();
    }
    Ok(text)
}

// Only record positions for single-file edits. Ordinary loads skip boot spans.
#[derive(Default)]
pub(super) struct ListSpans {
    // Each name and the offset of its following comma or closing bracket.
    pub(super) items: Vec<(Range<usize>, usize)>,
    pub(super) end: usize,
}

// Deleted syntax can contain comments and mixed line endings. Preserve both,
// including '#' inside comment text, without interpreting them as list tokens.
pub(super) fn erase(output: &mut String, span: std::ops::Range<usize>) {
    let mut kept = String::new();
    for line in output[span.clone()].split_inclusive(['\r', '\n']) {
        if !kept.is_empty() && line.trim_matches([' ', '\t']).is_empty() {
            // Keep the indentation of the next retained item on its own line.
            kept.push_str(line);
        } else if let Some((prefix, comment)) = line.split_once('#') {
            kept.push_str(&prefix[prefix.trim_end_matches([' ', '\t']).len()..]);
            kept.push('#');
            kept.push_str(comment);
        } else {
            kept.push_str(&line[line.trim_end_matches(['\r', '\n']).len()..]);
        }
    }
    output.replace_range(span, &kept);
}

// Delete consecutive runs from right to left so original offsets
// remain valid, consuming just one adjacent comma per removed name.
pub(super) fn retain_names(output: &mut String, list: &ListSpans, keep: &BTreeSet<String>) {
    let items = &list.items;
    let mut end = items.len();
    while end > 0 {
        let mut start = end;
        while start > 0 && !keep.contains(&output[items[start - 1].0.clone()]) {
            start -= 1;
        }
        if start != end {
            let span = if start == 0 && end == items.len() {
                items[0].0.start..items[end - 1].0.end
            } else if end < items.len() {
                items[start].0.start..items[end].0.start
            } else {
                items[start - 1].1..items[end - 1].0.end
            };
            erase(output, span);
        }
        end = start.saturating_sub(1);
    }
}

#[derive(Default)]
pub(super) struct BootSpans {
    pub(super) close: usize,
    pub(super) required: Option<ListSpans>,
}

#[derive(Default)]
pub(super) struct PackageSpans {
    pub(super) platform: Range<usize>,
    pub(super) required: ListSpans,
    pub(super) optional: ListSpans,
}

pub(super) fn parse_with_package_span(
    input: &str,
) -> Result<(Vec<Item>, Option<PackageSpans>), String> {
    parse_positions(input, None)
}

pub(super) fn parse_boot(input: &str) -> Result<(Vec<Item>, BootSpans), String> {
    let mut boot = BootSpans::default();
    let (items, _) = parse_positions(input, Some(&mut boot))?;
    Ok((items, boot))
}

fn parse_positions(
    input: &str,
    mut boot: Option<&mut BootSpans>,
) -> Result<(Vec<Item>, Option<PackageSpans>), String> {
    let mut spans = None;
    let mut parser = Parser { input, rest: input };
    let mut items = Vec::new();
    let (mut line, mut column, mut previous) = (1, 1, 0);
    parser.skip_space()?;
    while !parser.rest.is_empty() {
        // Count only the span since the previous declaration to stay linear.
        let offset = input.len() - parser.rest.len();
        for c in input[previous..offset].chars() {
            if c == '\n' {
                line += 1;
                column = 1;
            } else {
                column += 1;
            }
        }
        previous = offset;
        let start = parser;
        let keyword = parser.name()?;
        parser.skip_space()?;
        let declaration = match keyword {
            "import" => Declaration::Import(parser.string()?),
            "system" => Declaration::System(parser.system()?),
            "packages" => {
                let lock = parser.string()?;
                parser.skip_space()?;
                let begin = input.len() - parser.rest.len();
                let system = parser.string()?;
                let mut package = PackageSpans {
                    platform: begin + 1..input.len() - parser.rest.len() - 1,
                    ..PackageSpans::default()
                };
                parser.skip_space()?;
                let names = if parser.rest.starts_with('[') {
                    Some(parser.name_list(&mut package.required, 128)?)
                } else {
                    None
                };
                parser.skip_space()?;
                let mut next = parser;
                let optional = if next.rest.starts_with("optional") && next.name()? == "optional" {
                    if names.is_none() {
                        return Err(parser.error("optional requires an explicit package list"));
                    }
                    parser = next;
                    parser.skip_space()?;
                    if !parser.rest.starts_with('[') {
                        return Err(parser.error("expected a list after 'optional'"));
                    }
                    let list = parser.name_list(&mut package.optional, 128)?;
                    if list.is_empty() {
                        return Err(start.error("empty optional package selection"));
                    }
                    list
                } else {
                    Vec::new()
                };
                spans = Some(package);
                Declaration::Packages {
                    lock,
                    system,
                    names,
                    optional,
                }
            }
            "optional" => return Err(start.error("unexpected or repeated 'optional' package list")),
            "service" | "target" => {
                Declaration::Unit(parser.unit(start, keyword == "service", boot.as_deref_mut())?)
            }
            _ => {
                return Err(
                    start.error("expected 'import', 'packages', 'system', 'service' or 'target'")
                )
            }
        };
        items.push(Item {
            line,
            column,
            declaration,
        });
        parser.skip_space()?;
    }
    Ok((items, spans))
}

#[derive(Clone, Copy)]
struct Parser<'a> {
    input: &'a str,
    rest: &'a str,
}

impl<'a> Parser<'a> {
    // Compute line and Unicode column only for the first error.
    fn error(self, message: impl std::fmt::Display) -> String {
        let prefix = &self.input[..self.input.len() - self.rest.len()];
        let line = prefix.bytes().filter(|&b| b == b'\n').count() + 1;
        let column = prefix.rsplit('\n').next().unwrap().chars().count() + 1;
        format!("{line}:{column}: {message}")
    }

    fn eat(&mut self, c: char) -> bool {
        if let Some(tail) = self.rest.strip_prefix(c) {
            self.rest = tail;
            true
        } else {
            false
        }
    }

    fn expect(&mut self, c: char) -> Result<(), String> {
        if !self.eat(c) {
            return Err(self.error(format!("expected '{c}'")));
        }
        self.skip_space()
    }

    fn skip_space(&mut self) -> Result<(), String> {
        loop {
            self.rest = self.rest.trim_start_matches([' ', '\t', '\r', '\n']);
            if !self.eat('#') {
                return Ok(());
            }
            let end = self.rest.find(['\n', '\r']).unwrap_or(self.rest.len());
            if let Some(i) = self.rest[..end].find(|c: char| c.is_control() && c != '\t') {
                self.rest = &self.rest[i..];
                return Err(self.error("control character in comment"));
            }
            self.rest = &self.rest[end..];
        }
    }

    fn name(&mut self) -> Result<&'a str, String> {
        let valid = |c: char| c.is_ascii_alphanumeric() || c == '_';
        if !self.rest.starts_with(valid) {
            return Err(self.error("expected a name"));
        }
        let start = self.rest;
        self.rest = start.trim_start_matches(|c| valid(c) || c == '.' || c == '-');
        Ok(&start[..start.len() - self.rest.len()])
    }

    fn string(&mut self) -> Result<String, String> {
        if !self.eat('"') {
            return Err(self.error("expected a quoted argument"));
        }
        let mut value = String::new();
        loop {
            if self.eat('"') {
                return Ok(value);
            }
            if self.eat('\\') && !self.rest.starts_with(['"', '\\']) {
                return Err(self.error("expected quote or backslash after escape"));
            }
            let Some(c) = self.rest.chars().next() else {
                return Err(self.error("unterminated string"));
            };
            if c.is_control() {
                return Err(self.error("control character in argument"));
            }
            value.push(c);
            self.rest = &self.rest[c.len_utf8()..];
        }
    }

    fn name_list(&mut self, spans: &mut ListSpans, limit: usize) -> Result<Vec<String>, String> {
        let names = self.array_with_positions(false, |name, separator| {
            if spans.items.len() < limit {
                spans.items.push((name, separator));
            }
        })?;
        spans.end = self.input.len() - self.rest.len();
        Ok(names)
    }

    fn array(&mut self, argv: bool) -> Result<Vec<String>, String> {
        self.array_with_positions(argv, |_, _| {})
    }

    fn array_with_positions(
        &mut self,
        argv: bool,
        mut record: impl FnMut(Range<usize>, usize),
    ) -> Result<Vec<String>, String> {
        self.expect('[')?;
        let mut items = Vec::new();
        if self.eat(']') {
            return Ok(items);
        }
        loop {
            let start = self.input.len() - self.rest.len();
            items.push(if argv {
                self.string()?
            } else {
                self.name()?.to_owned()
            });
            let end = self.input.len() - self.rest.len();
            self.skip_space()?;
            record(start..end, self.input.len() - self.rest.len());
            if self.eat(']') {
                return Ok(items);
            }
            self.expect(',')?;
        }
    }

    fn access(&mut self) -> Result<super::access::Access, String> {
        let start = *self;
        self.expect('{')?;
        let mut provider = None;
        let mut rules = Vec::new();
        let mut fields = BTreeSet::new();
        while !self.eat('}') {
            let at = *self;
            let name = self.name()?;
            if !fields.insert(name) {
                return Err(at.error(format!("duplicate access field {name}")));
            }
            self.skip_space()?;
            self.expect('=')?;
            match name {
                "provider" => provider = Some(self.name()?.to_owned()),
                "permit" | "deny" => {
                    self.expect('[')?;
                    if self.eat(']') {
                        return Err(at.error("empty access rule list"));
                    }
                    loop {
                        if rules.len() >= super::access::MAX_RULES {
                            return Err(at.error("too many access rules"));
                        }
                        rules.push((name == "permit", self.array(true)?));
                        self.skip_space()?;
                        if self.eat(']') {
                            break;
                        }
                        self.expect(',')?;
                    }
                }
                _ => return Err(at.error(format!("unknown access field {name}"))),
            }
            if !self.rest.starts_with(['}', ' ', '\t', '\r', '\n', '#']) {
                return Err(self.error("expected whitespace between access fields"));
            }
            self.skip_space()?;
        }
        let provider = provider.ok_or_else(|| start.error("missing access provider"))?;
        super::access::Access::new(provider, rules).map_err(|err| start.error(err))
    }

    fn setup(&mut self) -> Result<super::Setup, String> {
        self.expect('{')?;
        let mut setup = super::Setup::default();
        if self.rest.starts_with('}') {
            return Err(self.error("empty system setup"));
        }
        while !self.eat('}') {
            let at = *self;
            let name = self.name()?;
            let field = match name {
                "language" => Some(&mut setup.language),
                "locale" => Some(&mut setup.locale),
                "timezone" => Some(&mut setup.timezone),
                "keyboard" => Some(&mut setup.keyboard),
                "network" => Some(&mut setup.network),
                "utilities" => Some(&mut setup.utilities),
                "shell" => Some(&mut setup.shell),
                "personal" => None,
                _ => return Err(at.error(format!("unknown setup field {name}"))),
            };
            let duplicate = match &field {
                Some(field) => field.is_some(),
                None => setup.personal.is_some(),
            };
            if duplicate {
                return Err(at.error(format!("duplicate setup field {name}")));
            }
            self.skip_space()?;
            self.expect('=')?;
            if let Some(field) = field {
                *field = Some(self.setup_value(name, at)?);
            } else {
                let mut personal = self.array(false)?;
                for item in &personal {
                    if !matches!(
                        item.as_str(),
                        "fd" | "file" | "fzf" | "hyperfine" | "jq" | "micro" | "tree" | "which"
                    ) {
                        return Err(at.error(format!("invalid setup personal item {item}")));
                    }
                }
                personal.sort_unstable();
                if let Some(pair) = personal.windows(2).find(|pair| pair[0] == pair[1]) {
                    return Err(at.error(format!("duplicate setup personal item {}", pair[0])));
                }
                setup.personal = Some(personal);
            }
            if !self.rest.starts_with('}') && !self.rest.starts_with([' ', '\t', '\r', '\n', '#']) {
                return Err(self.error("expected whitespace between setup fields"));
            }
            self.skip_space()?;
        }
        Ok(setup)
    }

    fn setup_value(&mut self, name: &str, at: Self) -> Result<String, String> {
        if name == "network" && self.rest.starts_with('[') {
            let fields = self.array(true)?;
            if fields.len() == 3 {
                let addresses = fields.join(" ");
                if super::ipv4::valid(&addresses) {
                    return Ok(format!("static {addresses}"));
                }
            }
            return Err(at.error("invalid setup network"));
        }
        let value = match name {
            "language" | "network" | "utilities" | "shell" => self.name()?.to_owned(),
            _ => self.string()?,
        };
        let valid = match name {
            "language" => matches!(value.as_str(), "ru" | "en"),
            "network" => matches!(value.as_str(), "dhcp" | "manual"),
            "utilities" => matches!(value.as_str(), "uutils" | "busybox"),
            "shell" => matches!(value.as_str(), "brush" | "busybox"),
            "keyboard" => {
                value.len() <= 63
                    && value.split(',').all(|layout| {
                        !layout.is_empty() && layout.bytes().all(|b| b.is_ascii_lowercase())
                    })
            }
            "locale" => {
                value.len() <= 63
                    && value.split('.').all(|part| {
                        part.starts_with(|c: char| c.is_ascii_alphanumeric())
                            && part
                                .bytes()
                                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
                    })
            }
            "timezone" => {
                value.len() <= 127
                    && value.split('/').all(|part| {
                        !part.is_empty()
                            && part.bytes().all(|b| {
                                b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-' | b'+')
                            })
                    })
            }
            _ => unreachable!(),
        };
        if !valid {
            return Err(at.error(format!("invalid setup {name}")));
        }
        Ok(value)
    }

    fn system(&mut self) -> Result<super::System, String> {
        self.expect('{')?;
        let mut hostname = None;
        let mut init = None;
        let mut desktop = None;
        let mut setup = None;
        let mut etc = None;
        let mut access = None;
        let mut uutils = None;
        let mut fields = BTreeSet::new();
        while !self.eat('}') {
            let at = *self;
            let name = self.name()?;
            if !fields.insert(name) {
                return Err(at.error(format!("duplicate system field {name}")));
            }
            self.skip_space()?;
            self.expect('=')?;
            match name {
                "hostname" => {
                    let text = self.string()?;
                    if text.is_empty()
                        || text.len() > 63
                        || text.starts_with('-')
                        || text.ends_with('-')
                        || !text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
                    {
                        return Err(at.error("invalid system hostname"));
                    }
                    hostname = Some(text);
                }
                "init" => {
                    let choice = self.name()?;
                    if !matches!(choice, "ninit" | "dinit") {
                        return Err(at.error("expected init = ninit or dinit"));
                    }
                    init = Some(choice.to_owned());
                }
                "desktop" => {
                    let choice = self.name()?;
                    if !matches!(choice, "console" | "iwc" | "dwr-rattle") {
                        return Err(at.error("expected desktop = console, iwc or dwr-rattle"));
                    }
                    desktop = Some(choice.to_owned());
                }
                "setup" => setup = Some(self.setup()?),
                "etc" => etc = Some(self.array(true)?),
                "access" => access = Some(self.access()?),
                "uutils" => {
                    let names = self.array(false)?;
                    uutils = Some(super::uutils::Commands::new(names).map_err(|e| at.error(e))?);
                }
                _ => return Err(at.error(format!("unknown system field {name}"))),
            }
            if !self.rest.starts_with('}') && !self.rest.starts_with([' ', '\t', '\r', '\n', '#']) {
                return Err(self.error("expected whitespace between system fields"));
            }
            self.skip_space()?;
        }
        Ok(super::System {
            hostname: hostname.ok_or_else(|| self.error("missing system hostname"))?,
            init: init.ok_or_else(|| self.error("missing system init"))?,
            desktop: desktop.unwrap_or_else(|| "console".to_string()),
            setup,
            etc: etc.unwrap_or_default(),
            access,
            uutils,
        })
    }

    fn memory(&mut self) -> Result<u64, String> {
        let at = *self;
        let token = self.name()?;
        let (digits, scale) = [("KiB", 1u64 << 10), ("MiB", 1 << 20), ("GiB", 1 << 30)]
            .iter()
            .find_map(|&(suffix, scale)| token.strip_suffix(suffix).map(|d| (d, scale)))
            .unwrap_or((token, 1));
        digits
            .parse::<u64>()
            .ok()
            .and_then(|n| n.checked_mul(scale))
            .ok_or_else(|| at.error("memory_max requires bytes, KiB, MiB or GiB"))
    }

    fn timeout_ms(&mut self) -> Result<u32, String> {
        let at = *self;
        let token = self.name()?;
        let (digits, scale) = if let Some(ms) = token.strip_suffix("ms") {
            (ms, 1)
        } else if let Some(seconds) = token.strip_suffix('s') {
            (seconds, 1000)
        } else {
            return Err(at.error("expected a timeout in ms or s"));
        };
        digits
            .parse::<u32>()
            .ok()
            .and_then(|n| n.checked_mul(scale))
            .filter(|&ms| ms > 0 && ms < i32::MAX as u32)
            .ok_or_else(|| at.error("timeout must be 1..2147483646 ms"))
    }

    fn unit(
        &mut self,
        start: Self,
        service: bool,
        boot: Option<&mut BootSpans>,
    ) -> Result<Unit, String> {
        let name = self.name()?.to_owned();
        let mut boot = boot.filter(|_| !service && name == "boot");
        self.skip_space()?;
        self.expect('{')?;
        let mut unit = Unit {
            name,
            mode: StartMode::Immediate,
            exec: None,
            stop_exec: Vec::new(),
            cwd: "/".into(),
            listen: None,
            log: None,
            credentials: None,
            isolation: Default::default(),
            restart: None,
            start_ms: 5000,
            stop_ms: 2000,
            requires: Vec::new(),
            wants: Vec::new(),
            after: Vec::new(),
        };
        let mut seen = BTreeSet::new();
        let mut oneshot = false;
        let (mut uid, mut gid) = (None, None);
        let mut groups = Vec::new();
        let mut env = Vec::new();
        let mut restart = RestartPolicy::default();
        while !self.eat('}') {
            if self.rest.is_empty() {
                return Err(self.error(format!("missing '}}' for '{}'", unit.name)));
            }
            let at = *self;
            let field = self.name()?;
            if !seen.insert(field) {
                return Err(at.error(format!("duplicate field '{field}'")));
            }
            self.skip_space()?;
            self.expect('=')?;
            match field {
                "requires" => {
                    unit.requires = if let Some(spans) = boot.as_deref_mut() {
                        self.name_list(spans.required.insert(ListSpans::default()), usize::MAX)?
                    } else {
                        self.array(false)?
                    };
                }
                "wants" => unit.wants = self.array(false)?,
                "after" => unit.after = self.array(false)?,
                _ if !service => return Err(at.error(format!("target cannot have '{field}'"))),
                "exec" | "stop_exec" => {
                    let argv = self.array(true)?;
                    if argv.first().is_none_or(String::is_empty) {
                        return Err(at.error(format!("{field} requires a nonempty program name")));
                    }
                    if field == "exec" {
                        unit.exec = Some(argv);
                    } else {
                        unit.stop_exec = argv;
                    }
                }
                "type" => {
                    oneshot = match self.name()? {
                        "process" => false,
                        "oneshot" => true,
                        _ => return Err(at.error("expected type = process or type = oneshot")),
                    }
                }
                "readiness" => {
                    if self.name()? != "fd" {
                        return Err(at.error("expected readiness = fd"));
                    }
                }
                "isolation" => {
                    unit.isolation.profile =
                        Profile::parse(self.name()?).map_err(|e| at.error(e))?
                }
                "workload" => {
                    unit.isolation.workload =
                        Some(Workload::parse(self.name()?).map_err(|e| at.error(e))?)
                }
                "cpu_percent" => {
                    unit.isolation.cpu_percent = Some(
                        self.name()?
                            .parse()
                            .map_err(|_| at.error("cpu_percent must be in 1..100"))?,
                    )
                }
                "memory_max" => unit.isolation.memory_max = Some(self.memory()?),
                "cwd" => unit.cwd = self.string()?,
                "listen" => unit.listen = Some(self.string()?),
                "log" => unit.log = Some(self.string()?),
                "uid" => uid = Some(credentials::id(self.name()?).map_err(|e| at.error(e))?),
                "gid" => gid = Some(credentials::id(self.name()?).map_err(|e| at.error(e))?),
                "groups" => {
                    for group in self.array(false)? {
                        groups.push(credentials::id(&group).map_err(|e| at.error(e))?);
                    }
                    groups.sort_unstable();
                }
                "env" => {
                    env = self.array(true)?;
                    env.sort_unstable_by(|a, b| credentials::key(a).cmp(credentials::key(b)));
                }
                "restart" => {
                    if self.name()? != "on_failure" {
                        return Err(at.error("expected restart = on_failure"));
                    }
                }
                "restart_delay" => restart.delay_ms = self.timeout_ms()?,
                "restart_window" => restart.window_ms = self.timeout_ms()?,
                "restart_limit" => {
                    restart.limit = self
                        .name()?
                        .parse::<u32>()
                        .ok()
                        .filter(|n| (1..=1000).contains(n))
                        .ok_or_else(|| at.error("restart_limit must be 1..1000"))?;
                }
                "start_timeout" => unit.start_ms = self.timeout_ms()?,
                "stop_timeout" => unit.stop_ms = self.timeout_ms()?,
                _ => return Err(at.error(format!("unknown field '{field}'"))),
            }
            let before_space = self.rest.len();
            self.skip_space()?;
            if self.rest.len() == before_space && !self.rest.starts_with('}') {
                return Err(self.error("expected whitespace or '}' after field"));
            }
        }
        if service && unit.exec.is_none() {
            return Err(start.error(format!("service '{}' requires exec", unit.name)));
        }
        if !oneshot && !unit.stop_exec.is_empty() {
            return Err(start.error("stop_exec requires type = oneshot"));
        }
        let identity = match (uid, gid) {
            (Some(uid), Some(gid)) => Some(Identity { uid, gid, groups }),
            (None, None) if !seen.contains("groups") => None,
            _ => return Err(start.error("uid and gid must be set together, including with groups")),
        };
        if identity.is_some() || seen.contains("env") {
            unit.credentials = Some(Credentials { identity, env });
        }
        if seen.contains("restart") {
            if oneshot {
                return Err(start.error("restart requires type = process"));
            }
            unit.restart = Some(restart);
        } else if seen.iter().any(|key| key.starts_with("restart_")) {
            return Err(start.error("restart options require restart = on_failure"));
        }
        unit.mode = match (oneshot, seen.contains("readiness")) {
            (true, true) => return Err(start.error("oneshot cannot have readiness")),
            (true, false) => StartMode::Oneshot,
            (false, true) => StartMode::ReadyFd,
            (false, false) if seen.contains("start_timeout") => {
                return Err(start.error("start_timeout requires readiness = fd or type = oneshot"));
            }
            (false, false) => StartMode::Immediate,
        };
        if let Some(spans) = boot {
            spans.close = self.input.len() - self.rest.len() - 1;
        }
        Ok(unit)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(input: &str) -> Result<Vec<Unit>, String> {
        super::parse(input)?
            .into_iter()
            .map(|item| match item.declaration {
                Declaration::Unit(unit) => Ok(unit),
                Declaration::Import(_) | Declaration::Packages { .. } | Declaration::System(_) => {
                    Err("expected unit".to_string())
                }
            })
            .collect()
    }

    #[test]
    fn setup_accepts_partial_choices() {
        for zone in ["UTC", "America/Argentina/Buenos_Aires", "Etc/GMT+3"] {
            let input = format!(
                r#"system {{ hostname = "host" init = ninit setup = {{ timezone = "{zone}" locale = "C.UTF-8" }} }}"#
            );
            assert!(super::parse(&input).is_ok());
        }
    }

    #[test]
    fn setup_network_preserves_modes_and_static_address_order() {
        for (value, expected) in [
            ("dhcp", "dhcp"),
            ("manual", "manual"),
            (
                r#"["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]"#,
                "static 10.0.2.33/24 10.0.2.2 10.0.2.3",
            ),
            (
                "[\"192.168.10.1/30\", # gateway follows\n \"192.168.10.2\", \"1.1.1.1\"]",
                "static 192.168.10.1/30 192.168.10.2 1.1.1.1",
            ),
        ] {
            let input = format!(
                r#"system {{ hostname = "host" init = ninit setup = {{ network = {value} }} }}"#
            );
            let items = super::parse(&input).unwrap();
            let Declaration::System(system) = &items[0].declaration else {
                panic!("expected system declaration");
            };
            assert_eq!(
                system.setup.as_ref().unwrap().network.as_deref(),
                Some(expected)
            );
        }
    }

    #[test]
    fn rejects_invalid_setup() {
        for fields in [
            "",
            "language = ru language = en",
            "language = en-US",
            r#"network = "dhcp""#,
            "network = auto",
            "network = static",
            "network = []",
            r#"network = ["10.0.2.33/24", "10.0.2.2"]"#,
            r#"network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3", "1.1.1.1"]"#,
            r#"network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3",]"#,
            r#"network = ["10.0.2.33/24", 10.0.2.2, "10.0.2.3"]"#,
            r#"network = ["10.0.2.33/024", "10.0.2.2", "10.0.2.3"]"#,
            r#"network = ["10.0.2.33/24", "10.0.3.2", "10.0.2.3"]"#,
            r#"network = ["10.0.2.33/24 10.0.2.2", "", "10.0.2.3"]"#,
            r#"network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3"] network = dhcp"#,
            "locale = ru",
            r#"locale = """#,
            r#"keyboard = "us,,ru""#,
            r#"timezone = "/UTC""#,
            r#"timezone = "Etc/../UTC""#,
            r#"timezone = "A//B""#,
            r#"disk = "sda""#,
            r#"login = "user""#,
            r#"password = "secret""#,
        ] {
            let input =
                format!(r#"system {{ hostname = "host" init = ninit setup = {{ {fields} }} }}"#);
            assert!(super::parse(&input).is_err(), "{fields}");
        }
    }

    #[test]
    fn declarations_preserve_argv_and_edge_types() {
        let units = parse(
            r#"
            # Names and edges are resolved later.
            service worker-1.dev {
                after = [_clock]
                exec = ["/bin/worker", "ё # ", "", "say \"ok\"", "\\"] # argument vector
                requires = [db, # another dependency
                            2nd]
                wants = [logger]
            }
            target boot { requires = [worker-1.dev] }
        "#,
        )
        .unwrap();
        assert_eq!(units.len(), 2);
        let worker = &units[0];
        assert_eq!(worker.name, "worker-1.dev");
        assert_eq!(
            worker.exec.as_ref().unwrap(),
            &["/bin/worker", "ё # ", "", "say \"ok\"", "\\"]
        );
        assert_eq!(worker.requires, ["db", "2nd"]);
        assert_eq!(worker.wants, ["logger"]);
        assert_eq!(worker.after, ["_clock"]);
        assert_eq!(units[1].name, "boot");
        assert!(units[1].exec.is_none());
        assert_eq!(units[1].requires, ["worker-1.dev"]);
        assert!(units[1].wants.is_empty() && units[1].after.is_empty());
    }

    #[test]
    fn diagnostics_use_one_based_lines_and_unicode_columns() {
        for (input, location) in [
            ("# header\r\ntarget boot {\r\n  unknown = []}", "3:3:"),
            ("target boot {after=[]\n after=[]}", "2:2:"),
            ("service a {exec=[\"я\", 3]}", "1:23:"),
            ("target boot {\n", "2:1:"),
        ] {
            let error = parse(input).unwrap_err();
            assert!(error.starts_with(location), "{input:?} produced {error}");
        }
    }

    #[test]
    fn service_options_are_canonical() {
        let config = |opts| parse(&format!(r#"service a {{ exec = ["/cmd"] {opts} }}"#)).unwrap();
        assert_eq!(config(""), config("type = process stop_timeout = 2s"));
        let fd = config("readiness = fd");
        assert_eq!(
            fd,
            config("start_timeout=5s readiness=fd stop_timeout=2000ms")
        );
        assert_eq!(fd[0].mode, StartMode::ReadyFd);
        let once = config(
            r#"stop_exec=["/stop",""] start_timeout=1ms stop_timeout=2147483646ms type=oneshot"#,
        );
        assert_eq!(once[0].mode, StartMode::Oneshot);
        assert_eq!(once[0].start_ms, 1);
        assert_eq!(once[0].stop_ms, 2147483646);
        assert_eq!(once[0].stop_exec, ["/stop", ""]);
    }

    #[test]
    fn restart_is_explicit_and_bounded() {
        let config = |opts| parse(&format!(r#"service a {{ exec = ["/cmd"] {opts} }}"#));
        assert_eq!(config("").unwrap()[0].restart, None);
        let defaults = config("restart=on_failure").unwrap();
        assert_eq!(defaults[0].restart, Some(RestartPolicy::default()));
        assert_eq!(
            defaults,
            config("restart_delay=1000ms restart_limit=3 restart_window=30s restart=on_failure")
                .unwrap()
        );
        assert_eq!(
            config("restart=on_failure readiness=fd restart_delay=5ms restart_limit=1000 restart_window=20s")
                .unwrap()[0].restart,
            Some(RestartPolicy { delay_ms: 5, limit: 1000, window_ms: 20_000 })
        );
        for opts in [
            "restart=always",
            "restart=on_failure restart=on_failure",
            "restart=on_failure type=oneshot",
            "type=oneshot restart=on_failure",
            "restart_limit=1",
            "restart_delay=5s",
            "restart_window=1s",
            "restart=on_failure restart_limit=0",
            "restart=on_failure restart_limit=1001",
            "restart=on_failure restart_limit=5s",
            "restart=on_failure restart_delay=0ms",
            "restart=on_failure restart_window=0s",
            "restart=on_failure restart_window=2147483647ms",
        ] {
            assert!(config(opts).is_err(), "unexpectedly accepted {opts}");
        }
        assert!(parse("target boot { restart=on_failure }").is_err());
    }

    #[test]
    fn rejects_invalid_service_options() {
        for opts in [
            "type=daemon",
            "type=process type=oneshot",
            "readiness=true",
            "readiness=fd readiness=fd",
            "type=oneshot readiness=fd",
            "readiness=fd type=oneshot",
            "start_timeout=5s",
            "stop_timeout=1",
            "stop_timeout=0ms",
            "stop_timeout=1.5s",
            "stop_timeout=-1ms",
            "stop_timeout=1 s",
            "stop_timeout=5m",
            "stop_timeout=2147483647ms",
            "stop_timeout=2147484s",
            "stop_timeout=4294968s",
            "stop_timeout=999999999999999999999999s",
            "stop_timeout=1s stop_timeout=1000ms",
            r#"stop_exec=["/stop"]"#,
            "type=oneshot stop_exec=[]",
            r#"type=oneshot stop_exec=[""]"#,
        ] {
            let input = format!(r#"service worker {{ exec = ["/cmd"] {opts} }}"#);
            assert!(parse(&input).is_err(), "unexpectedly accepted {input}");
        }
        for field in [
            "type=process",
            "readiness=fd",
            "stop_timeout=1s",
            "start_timeout=1s",
            r#"stop_exec=["/stop"]"#,
        ] {
            assert!(parse(&format!("target boot {{ {field} }}")).is_err());
        }
    }

    #[test]
    fn rejects_invalid_declarations() {
        for input in [
            "daemon a {}",
            "target -boot {}",
            "target .boot {}",
            "target б {}",
            "target a {requires=[abc/def]}",
            "target a {unknown=[]}",
            "target a {after=[] after=[]}",
            "target a {wants=[]requires=[]}",
            "target a {requires=[b c]}",
            "target a {requires=[b,]}",
            "target a {requires=[\"b\"]}",
            "target a {exec=[\"/bin/true\"]}",
            "service a {}",
            "service a {exec=[]}",
            "service a {exec=[\"\", \"arg\"]}",
            "service a {exec=[foo]}",
            "service a {exec=[\"foo\"] exec=[\"bar\"]}",
            "service a {exec=[\"foo\\n\"]}",
            "service a {exec=[\"foo\nbar\"]}",
            "service a {exec=[\"foo\0bar\"]}",
            "service a {exec=[\"foo\u{7f}\"]}",
            "service a {exec=[\"foo",
            "service a {exec=[\"foo\\",
            "# comment\0",
            "target boot {} garbage",
        ] {
            assert!(parse(input).is_err(), "unexpectedly accepted {input:?}");
        }
    }
}
