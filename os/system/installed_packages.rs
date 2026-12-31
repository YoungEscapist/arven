//! Edit the user package list from a system preset or the local picker.
//! Run both Nith edits under the same lock. Only publish the final, checked
//! source. An intermediate role change must never reach ~/profile.nith.
use super::{bytes, defaults, require, Draft};
use crate::{
    command_output, context, journal, lock_profile, managed, require_idle, saved, source, ENTRY,
    GUARD, PROJECT, ROOT,
};
use std::collections::BTreeMap;
use std::fs;
use std::io;
use std::os::unix::fs::MetadataExt;
use std::path::Path;

#[path = "package_picker.rs"]
mod picker;
pub(crate) use picker::choose_packages;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Mode {
    Preset,
    Draft,
    Stage,
    DraftAll,
    StageAll,
}

const EXTRAS: [&str; 3] = ["fd", "jq", "tree"];
type Roles = BTreeMap<String, bool>;

fn editable(all: bool) -> Vec<&'static str> {
    if !all {
        return EXTRAS.to_vec();
    }
    let mut names = defaults::PERSONAL_EXTRAS.to_vec();
    names.sort_unstable();
    names
}

fn roles(text: &str) -> io::Result<Roles> {
    let bad = || io::Error::other("unexpected Nith package roles");
    let mut result = Roles::new();
    for row in text.lines() {
        let (name, role) = row.split_once('\t').ok_or_else(bad)?;
        let required = match role {
            "required" => true,
            "optional" => false,
            _ => return Err(bad()),
        };
        if name.is_empty() || result.insert(name.to_owned(), required).is_some() {
            return Err(bad());
        }
    }
    if result.len() > 128 || !result.values().any(|&active| active) {
        return Err(bad());
    }
    Ok(result)
}

#[derive(Debug, PartialEq, Eq)]
struct Change<'a> {
    add: Vec<&'a str>,
    remove: Vec<&'a str>,
    after: Roles,
}

fn changes(current: Roles, selected: &str, all: bool) -> io::Result<Change<'static>> {
    let mask = defaults::personal_mask(selected)
        .ok_or_else(|| io::Error::other("missing or invalid setup.personal"))?;
    require(
        all || mask < 8,
        "this project selects more than fd, jq and tree. Add --all before FILE to edit all eight choices",
    )?;
    Ok(difference(
        current,
        editable(all)
            .into_iter()
            .map(|name| (name, selected.split(',').any(|entry| entry == name))),
    ))
}

fn difference<'a>(
    mut current: Roles,
    selections: impl IntoIterator<Item = (&'a str, bool)>,
) -> Change<'a> {
    let mut add = Vec::new();
    let mut remove = Vec::new();
    for (name, next) in selections {
        // An absent, unselected package should remain absent. In particular
        // do not manufacture an optional list for a hand-edited profile.
        if current.get(name).copied().unwrap_or(false) != next {
            if next {
                add.push(name);
            } else {
                remove.push(name);
            }
            current.insert(name.to_owned(), next);
        }
    }
    Change {
        add,
        remove,
        after: current,
    }
}

fn role_table(file: &str, diagnostics: bool) -> io::Result<Roles> {
    roles(&command_output(
        "/bin/nith",
        &["requests", "--user", "--roles", file],
        diagnostics,
    )?)
}

fn extras(roles: &Roles, all: bool) -> String {
    let names = editable(all)
        .into_iter()
        .filter(|&name| roles.get(name) == Some(&true))
        .collect::<Vec<_>>();
    if names.is_empty() {
        "none".into()
    } else {
        names.join(",")
    }
}

pub(super) fn draft_metadata(path: &Path) -> io::Result<fs::Metadata> {
    let info = path.symlink_metadata()?;
    require(
        info.is_file()
            && info.nlink() == 1
            && info.uid() == fs::metadata("/proc/self")?.uid()
            && info.mode() & 0o022 == 0,
        "expected a user-owned single regular profile.nith",
    )?;
    Ok(info)
}

fn check_draft(path: &Path, snapshot: &Path, before: &fs::Metadata) -> io::Result<()> {
    let same = |info: &fs::Metadata| {
        info.dev() == before.dev()
            && info.ino() == before.ino()
            && info.len() == before.len()
            && info.ctime() == before.ctime()
            && info.ctime_nsec() == before.ctime_nsec()
    };
    require(
        same(&draft_metadata(path)?)
            && bytes(path)? == bytes(snapshot)?
            && same(&draft_metadata(path)?),
        "personal draft changed, try again",
    )
}

// The caller holds the session lock until publication or cancellation.
// Keep the original file and selected pair separate from the proposed edits.
struct Baseline {
    snapshot: Draft,
    original: fs::Metadata,
    journal: journal::Journal,
    selected: journal::Target,
}

impl Baseline {
    fn read(journal: journal::Journal) -> io::Result<Self> {
        require_idle(&journal)?;
        let selected = saved(journal.history.selected)?;
        let source = Path::new(PROJECT).join(ENTRY);
        let original = draft_metadata(&source)?;
        let snapshot = Draft::snapshot(false)?;
        check_draft(&source, &snapshot.0.join(ENTRY), &original)?;
        Ok(Self {
            snapshot,
            original,
            journal,
            selected,
        })
    }

    fn verify(&self) -> io::Result<()> {
        require(managed(), GUARD)?;
        context::check_session()?;
        let journal = journal::Journal::read(Path::new(ROOT))?;
        require_idle(&journal)?;
        require(
            journal == self.journal && saved(journal.history.selected)? == self.selected,
            "personal session changed, try again",
        )?;
        self.snapshot.check_catalog()?;
        check_draft(
            &Path::new(PROJECT).join(ENTRY),
            &self.snapshot.0.join(ENTRY),
            &self.original,
        )
    }
}

pub(super) struct ExportDraft {
    base: Baseline,
    pub(super) selection: String,
}

impl ExportDraft {
    pub(super) fn prepare(all: bool) -> io::Result<Self> {
        require(managed(), GUARD)?;
        context::check_session()?;
        let root = Path::new(ROOT);
        lock_profile(root)?;
        let base = Baseline::read(journal::Journal::read(root)?)?;
        let selection = extras(&role_table(&base.snapshot.path(ENTRY), false)?, all);
        context::compile_output(&base.snapshot, false)?;
        base.snapshot.plan_output(false)?;
        Ok(Self { base, selection })
    }

    pub(super) fn verify(&self) -> io::Result<()> {
        self.base.verify()
    }
}

fn rewrite(file: &str, change: &Change<'_>, diagnostics: bool) -> io::Result<()> {
    for (action, names) in [("add", &change.add), ("remove", &change.remove)] {
        if names.is_empty() {
            continue;
        }
        let mut args = vec!["packages", "--user", file, action];
        args.extend_from_slice(names);
        let rewritten = command_output("/bin/nith", &args, diagnostics)?;
        require(
            !rewritten.is_empty() && rewritten.len() <= journal::MAX,
            "invalid Nith rewrite",
        )?;
        fs::write(file, rewritten)?;
    }
    require(
        role_table(file, diagnostics)? == change.after,
        "unexpected change to package roles",
    )?;
    Ok(())
}

pub(super) fn merge(selection: &str, mode: Mode) -> io::Result<()> {
    let all = match mode {
        Mode::Draft | Mode::Stage => false,
        Mode::DraftAll | Mode::StageAll => true,
        Mode::Preset => return Err(io::Error::other("expected a personal draft operation")),
    };
    let draft = Draft::snapshot(false)?;
    let file = draft.path(ENTRY);
    let source_path = Path::new(PROJECT).join(ENTRY);
    let original = bytes(Path::new(&file))?;
    let change = changes(role_table(&file, true)?, selection, all)?;
    rewrite(&file, &change, true)?;
    let proposed = bytes(Path::new(&file))?;
    context::compile(&draft)?;
    reportln!("Draft extras  {selection}");
    for (sign, names) in [("+", &change.add), ("-", &change.remove)] {
        for name in names {
            reportln!("  {sign} {name}");
        }
    }
    if change.add.is_empty() && change.remove.is_empty() {
        reportln!("  No package edits needed.");
    }
    reportln!("Full draft vs active session (includes your pending edits)");
    draft.plan()?;
    draft.check_catalog()?;
    if matches!(mode, Mode::Draft | Mode::DraftAll) {
        require(
            bytes(&source_path)? == original,
            "personal draft changed during preview, try again",
        )?;
        reportln!("Preview only. System and personal profile unchanged.");
    } else {
        if source::replace(&source_path, &original, &proposed)? {
            reportln!("Updated ~/profile.nith only. Active session unchanged.");
        } else {
            reportln!("Draft unchanged. Active session unchanged.");
        }
        reportln!("Review with nixith plan. nixith apply activates the full draft.");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_presets_preserve_custom_packages_and_converge() {
        for previous in defaults::PERSONAL {
            for target in defaults::PERSONAL {
                let mut initial =
                    roles("hello\trequired\nwhich\trequired\nmicro\toptional\n").unwrap();
                for name in EXTRAS {
                    initial.insert(name.into(), previous.split(',').any(|v| v == name));
                }
                let diff = changes(initial.clone(), target, false).unwrap();
                for name in EXTRAS {
                    let wanted = target.split(',').any(|v| v == name);
                    assert_eq!(diff.after[name], wanted);
                    assert_eq!(diff.add.contains(&name), wanted && !initial[name]);
                    assert_eq!(diff.remove.contains(&name), !wanted && initial[name]);
                }
                for name in ["hello", "which", "micro"] {
                    assert_eq!(diff.after[name], initial[name]);
                }
                let again = changes(diff.after.clone(), target, false).unwrap();
                assert!(again.add.is_empty() && again.remove.is_empty());
                assert_eq!(again.after, diff.after);
            }
        }
    }

    #[test]
    fn export_uses_only_required_extras_in_the_installer_order() {
        for selection in defaults::PERSONAL {
            let mut rows = String::from("which\trequired\nhello\trequired\n");
            for name in EXTRAS.into_iter().rev() {
                let role = if selection.split(',').any(|entry| entry == name) {
                    "required"
                } else {
                    "optional"
                };
                rows.push_str(&format!("{name}\t{role}\n"));
            }
            assert_eq!(extras(&roles(&rows).unwrap(), false), selection);
        }
        assert_eq!(extras(&roles("hello\trequired\n").unwrap(), false), "none");
    }

    #[test]
    fn export_snapshot_rejects_replaced_sources_and_links() {
        use std::os::unix::fs::symlink;

        let dir = Draft::create(&std::env::temp_dir()).unwrap();
        let file = dir.0.join("profile.nith");
        let copy = dir.0.join("copy");
        fs::write(&file, "draft").unwrap();
        fs::write(&copy, "draft").unwrap();
        let original = draft_metadata(&file).unwrap();
        check_draft(&file, &copy, &original).unwrap();

        let alias = dir.0.join("alias");
        fs::hard_link(&file, &alias).unwrap();
        assert!(draft_metadata(&file).is_err());
        fs::remove_file(&alias).unwrap();
        fs::rename(&file, &alias).unwrap();
        symlink(&alias, &file).unwrap();
        assert!(draft_metadata(&file).is_err());
        fs::remove_file(&file).unwrap();
        assert!(draft_metadata(&file).is_err());
        fs::write(&file, "draft").unwrap();
        assert!(check_draft(&file, &copy, &original).is_err());
        let next = draft_metadata(&file).unwrap();
        fs::write(&file, "other").unwrap();
        assert!(check_draft(&file, &copy, &next).is_err());
    }

    #[test]
    fn full_catalog_roundtrips_all_choices_without_changing_unrelated_roles() {
        let base =
            roles("hello\trequired\nripgrep\trequired\nextra\trequired\nuserapp\toptional\n")
                .unwrap();
        for mask in 0..=u8::MAX {
            let value = defaults::personal(mask);
            let opposite = defaults::personal(!mask);
            let initial = changes(base.clone(), &opposite, true).unwrap().after;
            assert_eq!(changes(initial.clone(), &value, false).is_ok(), mask < 8);
            let change = changes(initial, &value, true).unwrap();
            assert_eq!(change.add.len() + change.remove.len(), 8);
            assert_eq!(extras(&change.after, true), value);
            assert_eq!(extras(&change.after, false), defaults::personal(mask & 7));
            for (name, role) in &base {
                assert_eq!(&change.after[name], role);
            }
            let again = changes(change.after, &value, true).unwrap();
            assert!(again.add.is_empty() && again.remove.is_empty());
        }
    }

    #[test]
    fn omitted_packages_stay_omitted_and_bad_data_is_refused() {
        let base = roles("hello\trequired\njq\toptional\n").unwrap();
        let same = changes(base.clone(), "none", false).unwrap();
        assert_eq!(same.after, base);
        assert!(same.add.is_empty() && same.remove.is_empty());
        let next = changes(base.clone(), "fd,jq", false).unwrap();
        assert_eq!(next.add, ["fd", "jq"]);
        assert!(!next.after.contains_key("tree"));
        for value in ["(wizard)", "", "jq,fd", "jq,jq", "hello", "--stage"] {
            assert!(changes(base.clone(), value, false).is_err());
        }
        for row in [
            "",
            "fd",
            "fd\toptional\n",
            "\trequired\n",
            "a\tx\n",
            "a\trequired\na\toptional\n",
            "a\trequired\tmore\n",
        ] {
            assert!(roles(row).is_err());
        }
    }
}
