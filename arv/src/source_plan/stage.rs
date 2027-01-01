//! Prepare authenticated build inputs offline, without executing the recipe.
use super::{file_bytes, output, recipe::Node, CachedNodes, Inputs, Recipe, MAX_INPUTS};
use crate::{archive::O_NOFOLLOW, install, nar, sodium};
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File, OpenOptions, Permissions};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Component, Path, PathBuf};

#[cfg(test)]
mod tests;

unsafe extern "C" {
    fn geteuid() -> u32;
}

fn fd_path(dir: &File) -> PathBuf {
    PathBuf::from(format!("/proc/self/fd/{}", dir.as_raw_fd()))
}

fn open_parent(path: &Path) -> io::Result<File> {
    let mut dir = File::open("/")?;
    for component in path.components() {
        let name = match component {
            Component::RootDir => continue,
            Component::Normal(name) => name,
            _ => return Err(io::Error::other("expected a staging path without '..'")),
        };
        // Open a single component relative to an already pinned directory.
        // Linux O_PATH lets us inspect the entry without opening a device
        // or following a link substituted during the walk.
        const O_PATH: i32 = 0o10000000;
        dir = OpenOptions::new()
            .read(true)
            .custom_flags(O_PATH | O_NOFOLLOW)
            .open(fd_path(&dir).join(name))?;
        if !dir.metadata()?.is_dir() {
            return Err(io::Error::other("expected a real staging parent directory"));
        }
    }

    let stat = dir.metadata()?;
    // SAFETY: this libc function takes no arguments.
    let uid = unsafe { geteuid() };
    // Only the owner of the parent or root may replace our newly created
    // entry. Sticky directories such as /tmp also protect our entry.
    if (stat.uid() != uid && stat.uid() != 0)
        || (stat.mode() & 0o022 != 0 && stat.mode() & 0o1000 == 0)
    {
        return Err(io::Error::other("staging parent permits entry replacement"));
    }
    Ok(dir)
}

fn destination(requested: &Path) -> Result<(File, PathBuf), String> {
    let path_error = |e| format!("{}: {e}", requested.display());
    let absolute = std::path::absolute(requested).map_err(path_error)?;
    let name = absolute
        .file_name()
        .ok_or("expected a new staging directory")?;
    let parent = open_parent(absolute.parent().unwrap()).map_err(path_error)?;
    let path = fd_path(&parent).join(name);
    Ok((parent, path))
}

pub(super) fn extract(node: &Node<'_>, inputs: &Path, requested: &Path) -> Result<(), String> {
    let bytes = output::read_nar(node, inputs)?;
    let (_parent, dest) = destination(requested)?;
    // The pinned parent stays open through extraction and failure cleanup.
    // nar::extract claims the leaf with mkdir and cleans up only its own tree.
    nar::extract(bytes.as_slice(), &dest, node.size)
        .map(|_| ())
        .map_err(|e| format!("{}: {e}", requested.display()))
}

// The final name must never expose an incomplete tree. Keep the parent fd
// open through the exclusive rename and cleanup, including after a rename
// of one of the original path's ancestors.
fn publish(
    requested: &Path,
    populate: impl FnOnce(&Path) -> Result<(), String>,
) -> Result<(), String> {
    let (parent, dest) = destination(requested)?;
    let path_error = |e| format!("{}: {e}", requested.display());
    match dest.symlink_metadata() {
        Ok(_) => {
            return Err(format!(
                "staging directory already exists: {}",
                requested.display()
            ))
        }
        Err(e) if e.kind() == io::ErrorKind::NotFound => (),
        Err(e) => return Err(path_error(e)),
    }
    let tmp = fd_path(&parent).join(format!(".nit-stage-build-{}", std::process::id()));
    if tmp == dest {
        return Err("reserved staging directory name".into());
    }
    fs::DirBuilder::new()
        .mode(0o700)
        .create(&tmp)
        .map_err(path_error)?;
    let result = fs::set_permissions(&tmp, Permissions::from_mode(0o700))
        .map_err(path_error)
        .and_then(|_| populate(&tmp))
        .and_then(|_| install::publish(&tmp, &dest).map_err(path_error));
    if let Err(error) = &result {
        if let Err(cleanup) = fs::remove_dir_all(&tmp) {
            return Err(format!("{error}; staging cleanup: {cleanup}"));
        }
    }
    result
}

pub(super) fn build(
    recipe: &Recipe<'_>,
    id: &str,
    flags: &BTreeMap<&str, bool>,
    cached: &CachedNodes<'_>,
    inputs: &Inputs<'_>,
    dest: &Path,
) -> Result<(), String> {
    match cached.get(id) {
        None => return Err(format!("source build node {id} is not reached by the plan")),
        Some(true) => return Err(format!("source build node {id} is already cached")),
        Some(false) => (),
    }
    let node = &recipe.nodes[id];
    if node.builder.is_none() {
        return Err(format!("source node {id} has no builder"));
    }
    let mut dependencies = Vec::new();
    for (&dep, condition) in &node.deps {
        if condition.matches(flags) {
            if cached.get(dep) != Some(&true) {
                return Err(format!(
                    "source build {id} requires cached dependency {dep}"
                ));
            }
            dependencies.push(&recipe.nodes[dep]);
        }
    }
    inputs.require_complete()?;
    // The inventory counts distinct files. A recipe can assign one NAR
    // digest to several store names, so bound the staged copies as well.
    let mut remaining = MAX_INPUTS;
    let sources: BTreeSet<_> = node.sources.iter().chain(&node.patches).copied().collect();
    publish(dest, |root| {
        let disk = |e| format!("{}: {e}", dest.display());
        fs::create_dir_all(root.join("nix/store")).map_err(disk)?;
        fs::create_dir(root.join("inputs")).map_err(disk)?;
        let temp = root.join(".extract");
        for dep in dependencies {
            remaining = remaining
                .checked_sub(dep.size)
                .ok_or("staged input byte limit exceeded")?;
            // Use the very bytes checked against the signed digest and exact references.
            let bytes = output::read_nar(dep, inputs.directory)?;
            let item = nar::extract(bytes.as_slice(), &temp, dep.size).map_err(disk)?;
            fs::rename(item, install::store_item(root, dep.output)).map_err(disk)?;
            fs::remove_dir(&temp).map_err(disk)?;
        }
        for digest in sources {
            let name = &digest["sha256:".len()..];
            let size = inputs
                .checked
                .get(name)
                .copied()
                .flatten()
                .ok_or("missing source or patch")?;
            remaining = remaining
                .checked_sub(size)
                .ok_or("staged input byte limit exceeded")?;
            let data = file_bytes(inputs.directory.join(name), "build input", size as usize)?;
            if data.len() as u64 != size || sodium::sha256_nix32(&data)? != digest {
                return Err(format!("recipe input hash or length mismatch: {name}"));
            }
            let mut file = OpenOptions::new()
                .write(true)
                .create_new(true)
                .mode(0o400)
                .open(root.join("inputs").join(name))
                .map_err(disk)?;
            file.write_all(&data).map_err(disk)?;
        }
        Ok(())
    })
}
