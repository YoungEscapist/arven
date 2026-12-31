//! Export a typed, self-contained selection for an offline image builder.
use crate::{dinit, language, plan};
use std::fmt::Write as _;
use std::fs;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

pub enum Packages {
    Required,
    Excluded,
}

pub fn export(file: &str, out: &Path, packages: Packages) -> Result<(), String> {
    let source: language::Configuration = language::load_project(file)?;
    let system = source
        .system
        .ok_or("expected a system declaration in entry file")?;
    match (packages, source.lock.is_some()) {
        (Packages::Required, false) => return Err("system export requires packages".into()),
        (Packages::Excluded, true) => {
            return Err("--no-packages cannot be combined with a packages declaration".into())
        }
        _ => {}
    }
    let version = if system.setup.is_some() { 2 } else { 1 };
    let mut info = format!(
        "nith-system-{version}\nhostname\t{}\ninit\t{}\ndesktop\t{}\n",
        system.hostname, system.init, system.desktop
    );
    if let Some(setup) = system.setup {
        for (key, value) in [
            ("language", setup.language),
            ("locale", setup.locale),
            ("timezone", setup.timezone),
            ("keyboard", setup.keyboard),
            ("network", setup.network),
            ("utilities", setup.utilities),
            ("shell", setup.shell),
        ] {
            if let Some(value) = value {
                writeln!(info, "setup\t{key}\t{value}").unwrap();
            }
        }
        if let Some(personal) = setup.personal {
            let value = if personal.is_empty() {
                "none".to_owned()
            } else {
                personal.join(",")
            };
            writeln!(info, "setup\tpersonal\t{value}").unwrap();
        }
    }
    for unit in &source.units {
        if let Some(argv) = &unit.exec {
            writeln!(info, "exec\t{}", argv[0]).unwrap();
        }
        if let Some(stop) = unit.stop_exec.first() {
            writeln!(info, "exec\t{stop}").unwrap();
        }
    }
    let error = |e| format!("{}: {e}", out.display());
    fs::DirBuilder::new()
        .mode(0o700)
        .create(out)
        .map_err(error)?;
    let result = (|| {
        let services = out.join("services");
        match system.init.as_str() {
            "ninit" => plan::write(&source.units, &services).map_err(error)?,
            "dinit" => dinit::write(&source.units, &services)?,
            _ => unreachable!(),
        }
        let etc = out.join("etc");
        fs::create_dir(&etc).map_err(error)?;
        for (name, data) in source.etc {
            let path = etc.join(name);
            fs::create_dir_all(path.parent().unwrap()).map_err(error)?;
            fs::write(&path, data).map_err(error)?;
        }
        fs::write(etc.join("hostname"), format!("{}\n", system.hostname)).map_err(error)?;
        if let Some(lock) = source.lock {
            fs::write(out.join("nit.lock"), lock).map_err(error)?;
        }
        fs::write(out.join("settings.tmp"), info).map_err(error)?;
        fs::rename(out.join("settings.tmp"), out.join("settings")).map_err(error)
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(out);
    }
    result
}
