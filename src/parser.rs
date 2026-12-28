//! Nith v0 service declarations. Dependency and graph checks run after parsing.
use crate::Unit;

pub fn parse(input: &str) -> Result<Vec<Unit>, String> {
    let mut parser = Parser { input, rest: input };
    let mut units = Vec::new();
    parser.skip_space()?;
    while !parser.rest.is_empty() {
        units.push(parser.unit()?);
        parser.skip_space()?;
    }
    Ok(units)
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

    fn unit(&mut self) -> Result<Unit, String> {
        let start = *self;
        let service = match self.name()? {
            "service" => true,
            "target" => false,
            _ => return Err(start.error("expected 'service' or 'target'")),
        };
        self.skip_space()?;
        let name = self.name()?.to_owned();
        self.skip_space()?;
        self.expect('{')?;
        let (mut exec, mut requires, mut wants, mut after) = (None, None, None, None);
        while !self.eat('}') {
            if self.rest.is_empty() {
                return Err(self.error(format!("missing '}}' for '{name}'")));
            }
            let at = *self;
            let field = self.name()?;
            let slot = match field {
                "exec" if service => &mut exec,
                "exec" => return Err(at.error("target cannot have exec")),
                "requires" => &mut requires,
                "wants" => &mut wants,
                "after" => &mut after,
                _ => return Err(at.error(format!("unknown field '{field}'"))),
            };
            if slot.is_some() {
                return Err(at.error(format!("duplicate field '{field}'")));
            }
            self.skip_space()?;
            self.expect('=')?;
            let values = self.array(field == "exec")?;
            if field == "exec" && values.first().is_none_or(String::is_empty) {
                return Err(at.error("exec requires a nonempty program name"));
            }
            *slot = Some(values);
            let before_space = self.rest.len();
            self.skip_space()?;
            if self.rest.len() == before_space && !self.rest.starts_with('}') {
                return Err(self.error("expected whitespace or '}' after field"));
            }
        }
        if service && exec.is_none() {
            return Err(start.error(format!("service '{name}' requires exec")));
        }
        Ok(Unit {
            name,
            exec,
            requires: requires.unwrap_or_default(),
            wants: wants.unwrap_or_default(),
            after: after.unwrap_or_default(),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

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
