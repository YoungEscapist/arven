//! Nith v0 service declarations. Dependency and graph checks run after parsing.
use crate::{StartMode, Unit};
use std::collections::BTreeSet;

pub enum Declaration {
    Import(String),
    Unit(Unit),
}

pub struct Item {
    pub line: usize,
    pub column: usize,
    pub declaration: Declaration,
}

/// Parse one UTF-8 module without performing any file IO.
pub fn parse(input: &str) -> Result<Vec<Item>, String> {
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
            "service" | "target" => Declaration::Unit(parser.unit(start, keyword == "service")?),
            _ => return Err(start.error("expected 'import', 'service' or 'target'")),
        };
        items.push(Item {
            line,
            column,
            declaration,
        });
        parser.skip_space()?;
    }
    Ok(items)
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

    fn array(&mut self, argv: bool) -> Result<Vec<String>, String> {
        self.expect('[')?;
        let mut items = Vec::new();
        if self.eat(']') {
            return Ok(items);
        }
        loop {
            items.push(if argv {
                self.string()?
            } else {
                self.name()?.to_owned()
            });
            self.skip_space()?;
            if self.eat(']') {
                return Ok(items);
            }
            self.expect(',')?;
        }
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
        // ninit reserves i32::MAX as its "no epoll deadline" sentinel.
        digits
            .parse::<u32>()
            .ok()
            .and_then(|n| n.checked_mul(scale))
            .filter(|&ms| ms > 0 && ms < i32::MAX as u32)
            .ok_or_else(|| at.error("timeout must be 1..2147483646 ms"))
    }

    fn unit(&mut self, start: Self, service: bool) -> Result<Unit, String> {
        let name = self.name()?.to_owned();
        self.skip_space()?;
        self.expect('{')?;
        let mut unit = Unit {
            name,
            mode: StartMode::Immediate,
            exec: None,
            stop_exec: Vec::new(),
            start_ms: 5000,
            stop_ms: 2000,
            requires: Vec::new(),
            wants: Vec::new(),
            after: Vec::new(),
        };
        let mut seen = BTreeSet::new();
        let mut oneshot = false;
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
                "requires" => unit.requires = self.array(false)?,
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
        unit.mode = match (oneshot, seen.contains("readiness")) {
            (true, true) => return Err(start.error("oneshot cannot have readiness")),
            (true, false) => StartMode::Oneshot,
            (false, true) => StartMode::ReadyFd,
            (false, false) if seen.contains("start_timeout") => {
                return Err(start.error("start_timeout requires readiness = fd or type = oneshot"));
            }
            (false, false) => StartMode::Immediate,
        };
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
                Declaration::Import(_) => Err("expected unit".to_string()),
            })
            .collect()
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
