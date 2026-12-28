//! Resolve each entry point in a fresh namespace before graph validation.
use super::{graph, packages, parser, Unit};
use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Path, PathBuf};

const MAX_DEPTH: usize = 64;

#[derive(Default)]
struct Project {
    root: PathBuf,
    stack: Vec<PathBuf>,
    seen: BTreeSet<PathBuf>,
    locations: BTreeMap<String, String>,
    packages: Option<(String, packages::Lock)>,
    units: Vec<Unit>,
}

impl Project {
    fn project_file(&self, path: &Path) -> Result<PathBuf, String> {
        let path = path
            .canonicalize()
            .map_err(|e| format!("{}: {e}", path.display()))?;
        if !path.starts_with(&self.root) {
            return Err(format!(
                "{} escapes project root {}",
                path.display(),
                self.root.display()
            ));
        }
        if !path.is_file() {
            return Err(format!("{}: expected a regular file", path.display()));
        }
        Ok(path)
    }

    fn visit(&mut self, path: &Path) -> Result<(), String> {
        let path = self.project_file(path)?;
        if let Some(i) = self.stack.iter().position(|p| p == &path) {
            let cycle = self.stack[i..]
                .iter()
                .chain([&path])
                .map(|p| p.display().to_string())
                .collect::<Vec<_>>()
                .join(" -> ");
            return Err(format!("import cycle: {cycle}"));
        }
        if !self.seen.insert(path.clone()) {
            return Ok(());
        }
        if self.stack.len() >= MAX_DEPTH {
            return Err(format!(
                "import depth exceeds {MAX_DEPTH} at {}",
                path.display()
            ));
        }
        self.stack.push(path.clone());
        self.read(&path)?;
        self.stack.pop();
        Ok(())
    }

    fn read(&mut self, path: &Path) -> Result<(), String> {
        let display = path.display();
        let source = fs::read_to_string(path).map_err(|e| format!("{display}: {e}"))?;
        let items = parser::parse(&source).map_err(|e| format!("{display}:{e}"))?;
        for item in items {
            let site = format!("{display}:{}:{}", item.line, item.column);
            match item.declaration {
                parser::Declaration::Import(name) => {
                    if self.stack.is_empty() {
                        return Err(format!("{site}: imports require a file entry point"));
                    }
                    if name.is_empty() || Path::new(&name).is_absolute() {
                        return Err(format!("{site}: expected a nonempty relative import path"));
                    }
                    let imported = path.with_file_name(&name);
                    self.visit(&imported).map_err(|e| format!("{site}: {e}"))?;
                }
                parser::Declaration::Packages { lock, system } => {
                    if self.stack.len() != 1 {
                        return Err(format!(
                            "{site}: packages is only allowed in a file entry point"
                        ));
                    }
                    if let Some((first, _)) = &self.packages {
                        return Err(format!(
                            "{site}: duplicate packages (first declared at {first})"
                        ));
                    }
                    if lock.is_empty() || Path::new(&lock).is_absolute() {
                        return Err(format!("{site}: expected a nonempty relative lock path"));
                    }
                    let file = self
                        .project_file(&path.with_file_name(lock))
                        .map_err(|e| format!("{site}: {e}"))?;
                    let packages = packages::Lock::read(&file, &system)
                        .map_err(|e| format!("{site}: {}: {e}", file.display()))?;
                    self.packages = Some((site, packages));
                }
                parser::Declaration::Unit(unit) => {
                    if let Some(first) = self.locations.get(&unit.name) {
                        return Err(format!(
                            "{site}: duplicate unit {} (first declared at {first})",
                            unit.name
                        ));
                    }
                    self.locations.insert(unit.name.clone(), site);
                    self.units.push(unit);
                }
            }
        }
        Ok(())
    }
}

/// Expand imports once per entry point and return its validated, ordered graph.
pub fn load(file: &str) -> Result<Vec<Unit>, String> {
    let path = Path::new(file);
    let mut project = Project::default();
    if path == Path::new("/dev/stdin") {
        project.read(path)?;
    } else {
        let parent = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or(Path::new("."));
        project.root = parent.canonicalize().map_err(|e| format!("{file}: {e}"))?;
        project.visit(path)?;
    }
    // Resolve only after all imports, regardless of declaration order.
    let lock = project.packages.as_ref().map(|(_, lock)| lock);
    for unit in &mut project.units {
        packages::resolve(unit, lock)
            .map_err(|e| format!("{}: {}: {e}", project.locations[&unit.name], unit.name))?;
    }
    graph::order(project.units).map_err(|e| format!("{file}: {e}"))
}
