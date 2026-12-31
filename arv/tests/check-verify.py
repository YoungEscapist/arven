"""Check an installed generation 1 containing ripgrep, on private copies only."""
import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory

nit = Path(os.environ.get("NIT", "target/release/nit")).absolute()


def snapshot(root):
    # lstat includes symlinks themselves, inode and ctime catch transient writes.
    def entry(path):
        st = path.lstat()
        return st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    return {path: entry(path) for path in [root, *root.rglob("*")]}


@contextmanager
def moved(path, backup):
    path.rename(backup)
    try:
        yield backup
    finally:
        path.unlink(missing_ok=True)
        backup.rename(path)


def exercise(args, temp):
    root, config, metadata = temp / "image", temp / "config", temp / "metadata"
    for src, dst in [(args.root, root), (args.config, config), (args.metadata, metadata)]:
        shutil.copytree(src, dst, symlinks=True)
    env = {"PATH": "", "NIT_OFFLINE_ROOT": str(temp / "unused")}

    def invoke(*cmd, success=False):
        before = snapshot(root)
        result = subprocess.run([nit, *cmd], capture_output=True, text=True, env=env, timeout=60)
        assert before == snapshot(root), result
        assert result.returncode == (0 if success else 2), result
        if success:
            assert not result.stderr, result
            return result.stdout
        assert not result.stdout and result.stderr, result
        return result.stderr

    def verify(image=root, system=args.system, success=False):
        return invoke("verify", "--metadata", metadata, "--system", system, "--root", image,
                      "--config", config, success=success)

    first = root / "profiles/1"
    result = verify(success=True)
    paths = (first / "paths").read_text().splitlines()
    expected = f"generation 1 verified, {len(paths)} store paths\n"
    assert result == expected, result
    other = "aarch64-linux" if args.system == "x86_64-linux" else "x86_64-linux"
    verify(system=other)
    alias = temp / "alias"
    alias.symlink_to(root)
    verify(image=alias)
    fd = os.open(root, os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert "cannot lock image" in verify()
    finally:
        os.close(fd)

    backup = temp / "saved"
    for file in [config / "index.pub", config / "index.sig", config / "index.tsv",
                 root / ".nit-image", root / ".nit-origin.lock", first / "nit.lock",
                 first / "paths", first / "parent"]:
        with moved(file, backup):
            file.symlink_to(backup)
            verify()
            file.unlink()
            file.write_bytes(bytes(backup.stat().st_size))
            verify()
    for link in [root / "profile", first / "bin/rg"]:
        with moved(link, backup):
            link.symlink_to("./" + str(backup.readlink()))
            verify()
    extra = first / "bin/extra"
    extra.symlink_to("/nix/store/unexpected")
    verify()
    extra.unlink()

    roots = {line.split("\t")[-1] for line in (first / "nit.lock").read_text().splitlines()[1:]}
    dependency = next(path for path in paths if path not in roots)
    record = metadata / (Path(dependency).name[:32] + ".narinfo")
    with moved(record, backup):
        assert "dependency" in verify()
        record.write_bytes(backup.read_bytes().replace(b"NarSize: ", b"NarSize: 1"))
        assert "invalid Ed25519 signature" in verify()
    with moved(root / dependency.lstrip("/"), backup) as held:
        verify()
        (root / dependency.lstrip("/")).symlink_to(held)
        verify()
    binary = root / (first / "bin/rg").readlink().relative_to("/")
    assert not binary.is_symlink() and binary.is_file()
    leaf = next(path for path in (root / dependency.lstrip("/")).rglob("*")
                if not path.is_symlink() and path.is_file() and path.stat().st_size)
    for file in [binary, leaf]:
        with moved(file, backup):
            shutil.copy2(backup, file)
            with file.open("r+b") as output:
                byte = output.read(1)[0]
                output.seek(0)
                output.write(bytes([byte ^ 1]))
            assert "hash mismatch" in verify()
    assert verify(success=True) == expected

    # In the offline build the zero-argument command retains its own root and
    # native platform. The explicit interface must reject a managed image.
    if args.system == platform.machine() + "-linux" and "Offline VM" in invoke("--help", success=True):
        media = shutil.copytree(config, root / ".nit-offline")
        shutil.copytree(metadata, media / "metadata")
        shutil.copy2(first / "nit.lock", media / "available.lock")
        env["NIT_OFFLINE_ROOT"] = str(root)
        assert invoke("verify", success=True) == expected
        # A plain list follows the private selection, including in a managed
        # session. Reject damage before emitting even one package name.
        (media / "managed").touch()
        explicit = ("list", "--config", config, "--lock", first / "nit.lock", "--system", args.system)
        packages = invoke(*explicit, success=True)
        assert packages and invoke("list", success=True) == packages
        second = shutil.copytree(first, root / "profiles/2", symlinks=True)
        (second / "parent").write_text("1\n")
        with moved(root / "profile", backup):
            (root / "profile").symlink_to("profiles/2")
            assert invoke("list", success=True) == packages
            for file in [second / "nit.lock", second / "paths", second / "parent",
                         media / "index.sig", media / "available.lock", media / "metadata" / record.name]:
                with moved(file, temp / "original") as original:
                    file.write_bytes(original.read_bytes() + b"bad")
                    invoke("list")
                    assert invoke(*explicit, success=True) == packages
            with moved(second / "bin/rg", temp / "original"):
                (second / "bin/rg").symlink_to("/nix/store/unexpected")
                invoke("list")
        assert invoke("list", success=True) == packages
        assert "dedicated interface" in verify()
    print(args.system, result.strip(), "read-only and refusal checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "config", "metadata"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--system", choices=("aarch64-linux", "x86_64-linux"), required=True)
    options = parser.parse_args()
    with TemporaryDirectory(prefix="nit-verify-") as directory:
        exercise(options, Path(directory))
