//! Export a new editable Workstation project into the user's private home.
//! Only the packaged Nith sources, their account templates and the selected
//! wizard choices are allowed. Never read /state or the live account database.
use super::{
    bytes, defaults, personal::ExportDraft, require, text, Draft, Project, Values, ENTRY, SESSION,
};
use crate::source::{O_NOFOLLOW, O_NONBLOCK};
use std::collections::BTreeMap;
use std::ffi::{c_char, c_int, c_uint, CString};
use std::fs::{self, File};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::Path;

type Files = BTreeMap<&'static str, Vec<u8>>;
const ISO_TEMPLATE: &str = "/etc/nixith/first-profile.nith";
const RUNE: &str = "system.rune";
const LEGACY: &str = "next.nith";

// The historical command keeps the original export filename. No input
// chooses a filesystem path here, only one of two fixed file names.
fn export_name() -> &'static str {
    if std::env::args_os()
        .next()
        .is_some_and(|arg| Path::new(&arg).file_name() == Some(std::ffi::OsStr::new("nixith")))
    {
        LEGACY
    } else {
        RUNE
    }
}

fn entry_name(files: &Files) -> io::Result<&'static str> {
    match (files.contains_key(RUNE), files.contains_key(LEGACY)) {
        (true, false) => Ok(RUNE),
        (false, true) => Ok(LEGACY),
        _ => Err(io::Error::other("expected exactly one project entry")),
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Mode {
    Image,
    Installed,
    Draft,
    InstalledIpv4,
    DraftIpv4,
    DraftAll,
    DraftAllIpv4,
}

impl Mode {
    fn check_network(self, values: &Values) -> io::Result<()> {
        require(
            !values["network"].starts_with("static ")
                || matches!(self, Self::InstalledIpv4 | Self::DraftIpv4 | Self::DraftAllIpv4),
            "static IPv4 settings are private. Add --include-ipv4 before NAME to copy them, or use arven system save NAME to copy the image.",
        )
    }
}

fn name(value: &str) -> io::Result<CString> {
    require(
        value.len() <= 32
            && value.as_bytes().first().is_some_and(u8::is_ascii_lowercase)
            && value
                .bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-'),
        "choose a new name of 1..32 lowercase letters, digits or hyphens, starting with a letter",
    )?;
    Ok(CString::new(value)?)
}

// The builder always writes this exact prefix. Keep the rest of the original
// document byte-for-byte, including all arguments and imported services.
fn prefix(values: &Values) -> String {
    let mut result = format!(
        "system {{\n    hostname = \"{}\"\n    init = ninit\n    desktop = {}\n",
        values["hostname"], values["desktop"]
    );
    let mut setup = String::new();
    for key in defaults::KEYS {
        let value = &values[key];
        if value == "(wizard)" {
            continue;
        }
        let token = if key == "personal" {
            if value == "none" {
                "[]".into()
            } else {
                format!("[{}]", value.replace(',', ", "))
            }
        } else if let ("network", Some(address)) = (key, defaults::static_address(value)) {
            format!("[\"{}\"]", address.replace(' ', "\", \""))
        } else if matches!(key, "language" | "network" | "utilities" | "shell") {
            value.clone()
        } else {
            format!("\"{value}\"")
        };
        setup.push_str(&format!("        {key} = {token}\n"));
    }
    if !setup.is_empty() {
        result.push_str("    setup = {\n");
        result.push_str(&setup);
        result.push_str("    }\n");
    }
    result
}

fn validate_settings(current: &Values, zones: &[String]) -> io::Result<()> {
    require(current["desktop"] != "auto",
            "automatic desktop cannot be saved as a default. Use arven system save NAME to copy the image.")?;
    require(
        current["personal"] != "iso",
        "the separate ISO profile cannot be exported. Use arven system save NAME to copy the image.",
    )?;
    let mut header = format!(
        "nith-system-2\nhostname\t{}\ninit\tninit\ndesktop\t{}\n",
        current["hostname"], current["desktop"]
    );
    for key in defaults::KEYS {
        if matches!(key, "personal" | "shell") && current[key] == "(wizard)" {
            continue;
        }
        header.push_str(&format!("setup\t{key}\t{}\n", current[key]));
    }
    require(
        &super::choices(&header, zones)? == current,
        "cannot export these session settings",
    )
}

fn customize(source: &str, old: &Values, current: &Values, zones: &[String]) -> io::Result<String> {
    validate_settings(current, zones)?;
    let tail = source
        .strip_prefix(&prefix(old))
        .ok_or_else(|| io::Error::other("expected the normalized system project"))?;
    Ok(prefix(current) + tail)
}

fn check_template(values: &Values, template: &Path) -> io::Result<()> {
    // Older projects may omit the public first-login setting. If a separate
    // template is present, we cannot prove that the wizard skipped it.
    if values["personal"] == "(wizard)" {
        match template.symlink_metadata() {
            Ok(_) => {
                return Err(io::Error::other(
                    "the separate ISO profile cannot be exported",
                ))
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => (),
            Err(error) => return Err(error),
        }
    }
    Ok(())
}

fn private_directory(path: &Path) -> io::Result<File> {
    let dir = File::options()
        .read(true)
        .custom_flags(O_NOFOLLOW | O_NONBLOCK)
        .open(path)?;
    let metadata = dir.metadata()?;
    require(
        metadata.is_dir()
            && metadata.uid() == fs::metadata("/proc/self")?.uid()
            && metadata.mode() & 0o077 == 0,
        "expected a private home directory",
    )?;
    Ok(dir)
}

extern "C" {
    fn renameat2(
        oldfd: c_int,
        old: *const c_char,
        newfd: c_int,
        new: *const c_char,
        flags: c_uint,
    ) -> c_int;
}

fn publish(
    home: &Path,
    label: &str,
    files: &Files,
    validate: impl FnOnce(&Path) -> io::Result<()>,
    before_publish: impl FnOnce() -> io::Result<()>,
) -> io::Result<()> {
    let entry = entry_name(files)?;
    let dest = name(label)?;
    let root = private_directory(home)?;
    let stage = Draft::create(home)?;
    let parent = private_directory(&stage.0)?;
    let folder = stage.0.join("project");
    fs::DirBuilder::new().mode(0o700).create(&folder)?;
    let bundle = private_directory(&folder)?;
    let nested = files.keys().any(|key| key.starts_with("etc/"));
    if nested {
        fs::DirBuilder::new()
            .mode(0o700)
            .create(folder.join("etc"))?;
    }
    for (&key, data) in files {
        require(
            matches!(
                key,
                RUNE | LEGACY | "workstation.nith" | "etc/passwd" | "etc/group"
            ),
            "unexpected system project file",
        )?;
        let mut output = File::options()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(folder.join(key))?;
        output.write_all(data)?;
        output.sync_all()?;
    }
    validate(&folder.join(entry))?;
    super::only(&folder, &[entry, "workstation.nith", "etc"])?;
    if nested {
        super::only(&folder.join("etc"), &["passwd", "group"])?;
        private_directory(&folder.join("etc"))?.sync_all()?;
    }
    for (&key, data) in files {
        require(
            bytes(&folder.join(key))? == *data,
            "staged project changed during verification",
        )?;
    }
    bundle.sync_all()?;
    parent.sync_all()?;
    before_publish()?;
    // SAFETY: two open directories and single, NUL-terminated names. An
    // existing destination (including a dangling symlink) always wins.
    const RENAME_NOREPLACE: c_uint = 1;
    let status = unsafe {
        renameat2(
            parent.as_raw_fd(),
            c"project".as_ptr(),
            root.as_raw_fd(),
            dest.as_ptr(),
            RENAME_NOREPLACE,
        )
    };
    if status != 0 {
        return Err(io::Error::last_os_error());
    }
    parent.sync_all()?;
    drop(stage);
    root.sync_all()
}

// An older export may have different installer settings and a shorter list
// of applets. Regenerate the new entry from the installed template. Require
// the old export to be identical except for those two fields. This avoids
// carrying arbitrary comments, imports or unrelated edits into a new copy.
fn applet_tail(project: &Project) -> io::Result<String> {
    require(
        project.tools_declared && !project.tools.is_empty(),
        "both projects need an explicit nonempty system.uutils list",
    )?;
    let list = project.tools.iter().cloned().collect::<Vec<_>>().join(", ");
    Ok(format!(
        "    uutils = [{list}]\n}}\n\nimport \"workstation.nith\"\n"
    ))
}

fn replace_tools(
    base: &Project,
    prior: &Project,
    template: &str,
    input: &str,
    zones: &[String],
) -> io::Result<(String, Project)> {
    let candidate = customize(template, &base.values, &prior.values, zones)?;
    let head = candidate
        .strip_suffix(&applet_tail(base)?)
        .ok_or_else(|| io::Error::other("expected a normalized image selection"))?;
    let mut expected = prior.clone();
    expected.tools = base.tools.clone();
    expected.tools_declared = true;
    require(
        input == format!("{head}{}", applet_tail(prior)?)
            && expected
                == (Project {
                    values: prior.values.clone(),
                    ..base.clone()
                }),
        "expected an exported project with the same service graph, access rules and templates",
    )?;
    Ok((candidate, expected))
}

fn project_files(base: &Project, entry: String) -> io::Result<Files> {
    let origin = Path::new(ENTRY).parent().unwrap();
    let mut files = Files::from([
        (export_name(), entry.into_bytes()),
        ("workstation.nith", bytes(&origin.join("workstation.nith"))?),
    ]);
    for (account, key) in [("passwd", "etc/passwd"), ("group", "etc/group")] {
        if base.accounts.contains(account) {
            files.insert(key, bytes(&origin.join(key))?);
        }
    }
    Ok(files)
}

fn check_saved(entry: &Path, draft: &Draft, expected: &Project) -> io::Result<()> {
    let file = entry
        .to_str()
        .ok_or_else(|| io::Error::other("invalid project path"))?;
    let exported = Project::load(file, &draft.0.join("check"), &draft.0.join("units"), false)?;
    require(
        &exported == expected,
        "saved project would change other system settings",
    )
}

pub(super) fn tools(
    base: &Project,
    file: &str,
    dest: Option<(&str, bool)>,
    draft: &Draft,
) -> io::Result<()> {
    if let Some((label, _)) = dest {
        name(label)?;
    }
    let path = Path::new(file);
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::other("missing project directory"))?;
    let input = text(path)?;
    let graph = draft.0.join("units");
    let prior = Project::load(file, &draft.0.join("prior"), &graph, false)?;
    let (entry, expected) = replace_tools(
        base,
        &prior,
        &text(Path::new(ENTRY))?,
        &input,
        &super::zones()?,
    )?;
    let files = project_files(base, entry)?;
    let unchanged = || {
        require(text(path)? == input, "source project changed")?;
        for (key, data) in &files {
            if *key != export_name() {
                require(
                    bytes(&parent.join(key))? == *data,
                    "project templates differ from the image",
                )?;
            }
        }
        Ok(())
    };
    unchanged()?;
    reportln!(
        "uutils  {} -> {} commands",
        prior.tools.len(),
        expected.tools.len()
    );
    let changes = prior.changes(&expected);
    if changes.is_empty() {
        reportln!("Already matches the image selection.");
    }
    for line in changes {
        reportln!("{line}");
    }
    let Some((label, consent)) = dest else {
        reportln!("Preview only. System and personal profile unchanged.");
        return Ok(());
    };
    if !consent {
        Mode::Installed.check_network(&prior.values)?;
    }
    publish(
        Path::new(crate::PROJECT),
        label,
        &files,
        |entry| check_saved(entry, draft, &expected),
        unchanged,
    )?;
    reportln!("Saved ~/{label}/{}", export_name());
    reportln!("Only the uutils list was selected from the image.");
    Ok(())
}

pub(super) fn project(base: &Project, label: &str, mode: Mode, draft: &Draft) -> io::Result<()> {
    name(label)?;
    let mut entry = text(Path::new(ENTRY))?;
    let session = Path::new(SESSION);
    let installer = (mode != Mode::Image)
        .then(|| base.installed(session))
        .transpose()?;
    let mut expected = installer.as_ref().unwrap_or(base).clone();
    if let Some(installed) = &installer {
        mode.check_network(&installed.values)?;
    }
    let all = matches!(mode, Mode::DraftAll | Mode::DraftAllIpv4);
    let personal = if all || matches!(mode, Mode::Draft | Mode::DraftIpv4) {
        validate_settings(&expected.values, &super::zones()?)?;
        check_template(&expected.values, Path::new(ISO_TEMPLATE))?;
        require(
            base.accounts.len() == 2,
            "draft export requires both standard account templates",
        )?;
        let personal = ExportDraft::prepare(all)?;
        expected
            .values
            .insert("personal", personal.selection.clone());
        Some(personal)
    } else {
        None
    };
    if installer.is_some() {
        entry = customize(&entry, &base.values, &expected.values, &super::zones()?)?;
    }
    let files = project_files(base, entry)?;
    publish(
        Path::new(crate::PROJECT),
        label,
        &files,
        |entry| check_saved(entry, draft, &expected),
        || {
            if let Some(reference) = &installer {
                let current = base.installed(session)?;
                require(
                    reference == &current,
                    "installer settings changed during export, try again",
                )?;
                if let Some(personal) = &personal {
                    check_template(&current.values, Path::new(ISO_TEMPLATE))?;
                    personal.verify()?;
                }
            }
            Ok(())
        },
    )?;
    if let Some(personal) = personal {
        reportln!("Draft extras  {}", personal.selection);
        reportln!("Personal services and other packages are not exported.");
    }
    let entry = export_name();
    let tool = if entry == RUNE { "arven" } else { "nixith" };
    reportln!("Saved ~/{label}/{entry}");
    reportln!("Review with {tool} system plan ~/{label}/{entry}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    #[test]
    fn exports_require_one_unambiguous_entry() {
        let mut files = data();
        assert_eq!(entry_name(&files).unwrap(), LEGACY);
        files.insert(RUNE, b"duplicate".to_vec());
        assert!(entry_name(&files).is_err());
        files.remove(LEGACY);
        assert_eq!(entry_name(&files).unwrap(), RUNE);
        files.remove(RUNE);
        assert!(entry_name(&files).is_err());
    }

    fn data() -> Files {
        Files::from([
            ("next.nith", b"setup\n".to_vec()),
            ("workstation.nith", b"service\n".to_vec()),
            ("etc/passwd", b"template\n".to_vec()),
        ])
    }

    #[test]
    fn only_a_new_private_directory_under_home() {
        let home = Draft::create(&std::env::temp_dir()).unwrap();
        let root = &home.0;
        for bad in [
            "", ".", "..", ".files", "99", "UPPER", "sub/name", "../other", "а", "a\n",
        ] {
            assert!(name(bad).is_err());
        }
        assert!(name(&"n".repeat(32)).is_ok());
        assert!(name(&"n".repeat(33)).is_err());
        fs::create_dir(root.join("existing")).unwrap();
        fs::write(root.join("file"), b"keep").unwrap();
        symlink("missing", root.join("alias")).unwrap();
        for occupied in ["existing", "file", "alias"] {
            assert_eq!(
                publish(root, occupied, &data(), |_| Ok(()), || Ok(()))
                    .unwrap_err()
                    .kind(),
                io::ErrorKind::AlreadyExists
            );
        }
        assert_eq!(fs::read(root.join("file")).unwrap(), b"keep");
        assert_eq!(
            fs::read_link(root.join("alias")).unwrap(),
            Path::new("missing")
        );
        assert!(!root.join("missing").exists());
        assert_eq!(fs::read_dir(root.join("existing")).unwrap().count(), 0);
        publish(
            root,
            "first-copy",
            &data(),
            |path| {
                assert_eq!(bytes(path)?, b"setup\n");
                assert!(!root.join("first-copy").exists());
                Ok(())
            },
            || Ok(()),
        )
        .unwrap();
        let saved = root.join("first-copy");
        for (key, value) in data() {
            assert_eq!(bytes(&saved.join(key)).unwrap(), value);
            assert_eq!(fs::metadata(saved.join(key)).unwrap().mode() & 0o777, 0o600);
        }
        for directory in [&saved, &saved.join("etc")] {
            assert_eq!(fs::metadata(directory).unwrap().mode() & 0o777, 0o700);
        }
        assert_eq!(fs::read_dir(root).unwrap().count(), 4);
    }

    #[test]
    fn rejected_or_changed_candidate_is_never_published() {
        let home = Draft::create(&std::env::temp_dir()).unwrap();
        let root = &home.0;
        assert!(publish(
            root,
            "draft",
            &data(),
            |_| Err(io::Error::other("rejected")),
            || Ok(())
        )
        .is_err());
        assert!(publish(
            root,
            "draft",
            &data(),
            |path| fs::write(path, b"changed"),
            || Ok(())
        )
        .is_err());
        assert!(publish(
            root,
            "draft",
            &data(),
            |path| fs::write(path.with_file_name("unexpected"), b"x"),
            || Ok(())
        )
        .is_err());
        assert!(publish(
            root,
            "draft",
            &data(),
            |_| Ok(()),
            || Err(io::Error::other("stale draft"))
        )
        .is_err());
        assert_eq!(fs::read_dir(root).unwrap().count(), 0);
    }

    #[test]
    fn separate_template_is_refused_when_the_installer_choice_is_unknown() {
        let home = Draft::create(&std::env::temp_dir()).unwrap();
        let template = home.0.join("first-profile.nith");
        let mut values = Values::from([("personal", "(wizard)".into())]);
        check_template(&values, &template).unwrap();
        fs::write(&template, "ISO preset").unwrap();
        assert!(check_template(&values, &template).is_err());
        values.insert("personal", "fd,jq".into());
        check_template(&values, &template).unwrap();
    }

    #[test]
    fn simultaneous_publishers_cannot_replace_the_winner() {
        let home = Draft::create(&std::env::temp_dir()).unwrap();
        let root = &home.0;
        let winners = std::thread::scope(|scope| {
            let publish_copy = |tag: u8| {
                let mut files = data();
                files.insert("next.nith", vec![tag]);
                publish(root, "same", &files, |_| Ok(()), || Ok(()))
                    .ok()
                    .map(|_| tag)
            };
            let a = scope.spawn(move || publish_copy(1));
            let b = scope.spawn(move || publish_copy(2));
            [a.join().unwrap(), b.join().unwrap()]
        });
        let winners = winners.into_iter().flatten().collect::<Vec<_>>();
        assert_eq!(winners.len(), 1);
        assert_eq!(bytes(&root.join("same/next.nith")).unwrap(), winners);
        assert_eq!(fs::read_dir(root).unwrap().count(), 1);
    }

    #[test]
    fn tools_upgrade_keeps_the_chosen_account_profile_and_settings() {
        let zones = ["UTC".into(), "Europe/Moscow".into()];
        let values = super::super::choices("nith-system-2\nhostname\tlanding\ninit\tninit\ndesktop\tiwc\nsetup\tlanguage\tru\nsetup\tlocale\tru_RU.UTF-8\nsetup\ttimezone\tEurope/Moscow\nsetup\tkeyboard\tus,de\nsetup\tnetwork\tmanual\nsetup\tutilities\tbusybox\nsetup\tpersonal\tfd,file,fzf,hyperfine,jq,micro,tree,which\n", &zones).unwrap();
        let base = Project {
            values,
            tools: ["cat".into(), "yes".into(), "stty".into()].into(),
            tools_declared: true,
            accounts: ["group", "passwd"].into(),
            ..Default::default()
        };
        let mut old = base.clone();
        old.values.insert("hostname", "keepme".into());
        old.values
            .insert("network", "static 10.0.2.33/24 10.0.2.2 10.0.2.3".into());
        old.tools = ["cat".into(), "uptime".into()].into();
        let fixed = "    etc = [\"group\", \"passwd\"]\n";
        let template = prefix(&base.values) + fixed + &applet_tail(&base).unwrap();
        let input = prefix(&old.values) + fixed + &applet_tail(&old).unwrap();
        let (output, updated) = replace_tools(&base, &old, &template, &input, &zones).unwrap();
        assert_eq!(
            output,
            prefix(&old.values) + fixed + &applet_tail(&base).unwrap()
        );
        assert_eq!(updated.values, old.values);
        assert_eq!(updated.tools, base.tools);
        assert_eq!(
            old.changes(&updated),
            ["- uutils  uptime", "+ uutils  stty", "+ uutils  yes"]
        );
        assert!(replace_tools(
            &base,
            &old,
            &template,
            &(input.clone() + "# comment\n"),
            &zones
        )
        .is_err());
        assert!(replace_tools(
            &base,
            &old,
            &template,
            &input.replace("group", "wheel"),
            &zones
        )
        .is_err());
        assert!(replace_tools(
            &base,
            &old,
            &template,
            &input.replace("cat, uptime", "cat"),
            &zones
        )
        .is_err());
        assert!(replace_tools(&base, &old, &input, &template, &zones).is_err());
        old.access_declared = true;
        assert!(replace_tools(&base, &old, &template, &input, &zones).is_err());
        old.access_declared = false;
        old.accounts.clear();
        assert!(replace_tools(&base, &old, &template, &input, &zones).is_err());
        old.tools.clear();
        assert!(applet_tail(&old).is_err());
        old.tools = ["cat".into()].into();
        old.tools_declared = false;
        assert!(applet_tail(&old).is_err());
    }

    #[test]
    fn edit_wizard_fields_preserve_the_rest_or_reject() {
        let zones = ["UTC".into(), "Europe/Moscow".into()];
        let old = super::super::choices(
            "nith-system-1\nhostname\twork\ninit\tninit\ndesktop\tconsole\n",
            &zones,
        )
        .unwrap();
        let new = super::super::choices("nith-system-2\nhostname\tlanding\ninit\tninit\ndesktop\tiwc\nsetup\tlanguage\tru\nsetup\tlocale\tru_RU.UTF-8\nsetup\ttimezone\tEurope/Moscow\nsetup\tkeyboard\tus,de\nsetup\tnetwork\tmanual\nsetup\tutilities\tbusybox\n", &zones).unwrap();
        let tail = "    uutils = [cat, od]\n}\n\nimport \"workstation.nith\"\n";
        let initial = prefix(&old) + tail;
        let output = customize(&initial, &old, &new, &zones).unwrap();
        assert_eq!(output, prefix(&new) + tail);
        assert!(output.contains("        utilities = busybox\n"));
        let mut switched = new.clone();
        switched.insert("utilities", "uutils".into());
        let next = customize(&output, &new, &switched, &zones).unwrap();
        assert!(next.contains("        utilities = uutils\n"));
        assert_eq!(customize(&next, &switched, &new, &zones).unwrap(), output);
        assert_eq!(customize(&output, &new, &new, &zones).unwrap(), output);
        assert!(customize("unexpected", &old, &new, &zones).is_err());
        for choice in ["brush", "busybox"] {
            let mut selected = new.clone();
            selected.insert("shell", choice.into());
            let saved = customize(&initial, &old, &selected, &zones).unwrap();
            assert!(saved.contains(&format!("        shell = {choice}\n")));
            assert_eq!(customize(&saved, &selected, &new, &zones).unwrap(), output);
        }
        let mut addressed = new.clone();
        addressed.insert("network", "static 10.0.2.33/24 10.0.2.2 10.0.2.3".into());
        for mode in [Mode::Installed, Mode::Draft, Mode::DraftAll] {
            mode.check_network(&new).unwrap();
            assert!(mode.check_network(&addressed).is_err());
        }
        for mode in [Mode::InstalledIpv4, Mode::DraftIpv4, Mode::DraftAllIpv4] {
            mode.check_network(&addressed).unwrap();
        }
        let fixed = customize(&output, &new, &addressed, &zones).unwrap();
        assert!(fixed.contains(r#"network = ["10.0.2.33/24", "10.0.2.2", "10.0.2.3"]"#));
        assert_eq!(customize(&fixed, &addressed, &new, &zones).unwrap(), output);
        let mut personal = new.clone();
        for (value, array) in [("none", "[]"), ("fd,tree", "[fd, tree]"), ("jq", "[jq]")] {
            personal.insert("personal", value.into());
            let saved = customize(&output, &new, &personal, &zones).unwrap();
            assert!(saved.contains(&format!("        personal = {array}\n")));
            assert_eq!(customize(&saved, &personal, &new, &zones).unwrap(), output);
        }
        for (key, value) in [
            ("network", "static"),
            ("personal", "iso"),
            ("personal", "tree,tree"),
            ("personal", "jq,fd"),
            ("utilities", "coreutils"),
            ("shell", "/bin/brush"),
            ("shell", "brush -c"),
            ("desktop", "auto"),
            ("keyboard", "us,xx"),
            ("hostname", "invalid\ninit\tdinit"),
            ("locale", "private"),
            ("language", "xx"),
            ("timezone", "../outside"),
        ] {
            let mut bad = new.clone();
            bad.insert(key, value.into());
            assert!(customize(&initial, &old, &bad, &zones).is_err());
        }
    }
}
