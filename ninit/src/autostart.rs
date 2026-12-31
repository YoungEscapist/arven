//! Edit the direct mandatory boot edges of a single source file. Do not
//! follow imports, open package locks or submit anything to a live manager.
use super::parser::{self, BootSpans, Declaration};
use super::{graph, packages, Unit};
use std::collections::BTreeSet;
use std::path::Path;

fn parse(input: &str) -> Result<(Vec<Unit>, BootSpans), String> {
    let (items, spans) = parser::parse_boot(input)?;
    let mut units = Vec::new();
    let mut selection = None;
    let mut system = false;
    for item in items {
        match item.declaration {
            Declaration::Unit(unit) => units.push(unit),
            Declaration::Import(_) => {
                return Err("autostart needs a single file without imports".into())
            }
            Declaration::System(_) if !system => system = true,
            Declaration::System(_) => return Err("duplicate system declaration".into()),
            Declaration::Packages {
                lock,
                names,
                optional,
                ..
            } => {
                if selection.is_some() {
                    return Err("duplicate packages declaration".into());
                }
                if lock.is_empty() || Path::new(&lock).is_absolute() {
                    return Err("expected a nonempty relative lock path".into());
                }
                // A lock with no explicit selection allows the entire lock.
                // Full path resolution belongs to check/profile, after editing.
                selection = Some(if let Some(names) = names {
                    packages::required_names(&names, &optional)?
                        .into_iter()
                        .map(str::to_owned)
                        .collect()
                } else {
                    BTreeSet::new()
                });
            }
        }
    }
    Ok((graph::order_source(units, selection.as_ref())?, spans))
}

fn boot(units: &[Unit]) -> &Unit {
    // graph::order_source has checked that this target exists exactly once.
    units.iter().find(|unit| unit.name == "boot").unwrap()
}

fn insert_field(output: &mut String, close: usize, names: &str) {
    let prefix = &output[..close];
    let last = prefix.rsplit(['\r', '\n']).next().unwrap();
    let field = if last.trim_matches([' ', '\t']).is_empty() {
        let newline = if prefix.ends_with(&format!("\r\n{last}")) {
            "\r\n"
        } else if prefix.ends_with(&format!("\r{last}")) {
            "\r"
        } else {
            "\n"
        };
        format!("    requires = [{names}]{newline}{last}")
    } else {
        let space = if prefix.ends_with([' ', '\t']) {
            ""
        } else {
            " "
        };
        format!("{space}requires = [{names}] ")
    };
    output.insert_str(close, &field);
}

pub fn edit_autostart(input: &str, action: &str, names: &[String]) -> Result<String, String> {
    if !matches!(action, "enable" | "disable") || !(1..=128).contains(&names.len()) {
        return Err("expected enable or disable followed by 1 to 128 unit names".into());
    }
    let (units, spans) = parse(input)?;
    let known: BTreeSet<_> = units.iter().map(|u| u.name.as_str()).collect();
    let target = boot(&units);
    let mut required: BTreeSet<_> = target.requires.iter().cloned().collect();
    let mut requested = BTreeSet::new();
    let mut add = Vec::new();
    for name in names {
        if name == "boot" || !known.contains(name.as_str()) {
            return Err(format!(
                "expected a declared unit other than boot, got {name:?}"
            ));
        }
        if !requested.insert(name) {
            return Err(format!("duplicate unit argument {name:?}"));
        }
        if target.wants.binary_search(name).is_ok() {
            return Err(format!(
                "{name}: review the optional boot.wants edge in the source"
            ));
        }
        if action == "enable" {
            if target.after.binary_search(name).is_ok() {
                return Err(format!(
                    "{name}: review the ordering edge boot.after in the source"
                ));
            }
            if required.insert(name.clone()) {
                add.push(name.as_str());
            }
        } else {
            required.remove(name);
        }
    }
    let mut output = input.to_owned();
    if !add.is_empty() {
        let extra = add.join(", ");
        if let Some(list) = spans.required {
            if let Some((last, _)) = list.items.last() {
                output.insert_str(last.end, &format!(", {extra}"));
            } else {
                output.insert_str(list.end - 1, &extra);
            }
        } else {
            insert_field(&mut output, spans.close, &extra);
        }
    } else if required.len() != target.requires.len() {
        let list = spans.required.ok_or("missing boot requirements")?;
        parser::retain_names(&mut output, &list, &required);
    }
    let (edited, _) = parse(&output)?;
    if !boot(&edited).requires.iter().eq(&required) {
        return Err("unexpected change to boot requirements".into());
    }
    if action == "disable" {
        let desired = graph::desired(&edited);
        if let Some(name) = names.iter().find(|name| desired.contains(name.as_str())) {
            return Err(format!("{name}: still selected through another boot dependency, inspect the graph with why"));
        }
    }
    Ok(output)
}
