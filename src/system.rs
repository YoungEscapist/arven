//! Export a typed, self-contained selection for an offline image builder.
use crate::{dinit, language, plan};
use std::fmt::Write as _;
use std::fs;
use std::os::unix::fs::DirBuilderExt;
use std::path::Path;

pub fn export(file: &str, out: &Path) -> Result<(), String> {
    let source: language::Configuration = language::load_project(file)?;
    let system = source
        .system
        .ok_or("expected a system declaration in entry file")?;
    let lock = source.lock.ok_or("system export requires packages")?;
    let mut info = format!(
        "nith-system-1\nhostname\t{}\ninit\t{}\ndesktop\t{}\n",
        system.hostname, system.init, system.desktop
    );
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
        fs::write(out.join("nit.lock"), lock).map_err(error)?;
        fs::write(out.join("settings.tmp"), info).map_err(error)?;
        fs::rename(out.join("settings.tmp"), out.join("settings")).map_err(error)
    })();
    if result.is_err() {
        let _ = fs::remove_dir_all(out);
    }
    result
}
