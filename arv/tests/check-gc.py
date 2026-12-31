"""Race real offline writers and preview GC without running anything from the image."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import stat
import subprocess as sp
from tempfile import TemporaryDirectory
from threading import Barrier

source = Path(__file__).resolve().parents[1]
nit = Path(os.environ.get("NIT", source / "target/release/nit")).absolute()
archives = Path(os.environ.get("ARCHIVES", source / "target/archives")).absolute()


def invoke(*args):
    return sp.run([nit, *args], text=True, capture_output=True, timeout=60)


def run(*args, expected=0):
    p = invoke(*args)
    assert p.returncode == expected, p
    if expected:
        assert not p.stdout, p
        return p.stderr
    return p.stdout


def race(clients, *args):
    gate = Barrier(clients)

    def invoke_together(_):
        gate.wait(timeout=10)
        return invoke(*args)

    with ThreadPoolExecutor(max_workers=clients) as workers:
        calls = list(workers.map(invoke_together, range(clients)))
    assert sorted(p.returncode for p in calls) == [0] + [2] * (clients - 1), calls
    assert all(not p.stdout for p in calls if p.returncode), calls


def snapshot(root):
    # lstat avoids resolving image-specific absolute links on the host. Include
    # ctime and inode to detect rewrites even when final content is identical.
    def walk(path):
        m = path.lstat()
        yield (path, m.st_ino, m.st_mode, m.st_size, m.st_mtime_ns, m.st_ctime_ns)
        if stat.S_ISDIR(m.st_mode):
            for entry in sorted(path.iterdir()):
                yield from walk(entry)

    return list(walk(root))


def exercise(tmp):
    root, lock = tmp / "image", tmp / "nit.lock"
    fixtures = source / "tests/fixtures"
    signed = ["--index", source / "catalog/small.tsv", "--key", fixtures / "demo.pub",
              "--signature", fixtures / "demo.sig", "--system", "x86_64-linux", "ripgrep"]
    lock.write_text(run("lock", *signed))
    metadata = ["--lock", lock, "--metadata", fixtures / "ripgrep", *signed]
    paths = [line.split("\t")[0] for line in run("closure", *metadata).splitlines()]
    assert len(paths) == 8
    preview = ["gc", "--root", root, "--dry-run"]
    keep = "".join(f"keep\t{p}\n" for p in paths)
    candidate = "".join(f"candidate\t{p}\n" for p in paths)

    # The single successful publisher must not be overwritten by its competitor.
    race(2, "install", "--root", root, "--archives", archives, *metadata)
    assert not list(tmp.glob(".nit-install-*"))
    assert os.readlink(root / "profile") == "profiles/1"
    assert run(*preview) == keep
    # The same exclusive lock must govern dry runs, profile changes and reads.
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for args in [preview, ["remove", "--root", root, "ripgrep"],
                     ["generations", "--root", root]]:
            assert "cannot lock image" in run(*args, expected=2)
    finally:
        os.close(fd)

    race(8, "remove", "--root", root, "ripgrep")
    assert os.readlink(root / "profile") == "profiles/2"
    assert sorted(e.name for e in (root / "profiles").iterdir()) == ["1", "2"]
    assert run("generations", "--root", root) == "1\t0\tinactive\tripgrep\n2\t1\tactive\t\n"
    before = snapshot(root)
    assert run(*preview) == keep
    assert run(*preview, "--exclude", "1") == candidate
    assert run(*preview) == keep
    assert "active generation" in run(*preview, "--exclude", "2", expected=2)
    assert "unknown generation" in run(*preview, "--exclude", "7", expected=2)
    run("gc", "--root", root, expected=2)
    run("gc", "--root", root, "--guest-collect", "--drop", "1", expected=2)
    assert before == snapshot(root)
    run("rollback", "--root", root)
    assert os.readlink(root / "profile") == "profiles/1"
    assert run(*preview, "--exclude", "2") == keep
    assert (root / "profiles/1/bin/rg").is_symlink()


if __name__ == "__main__":
    with TemporaryDirectory() as work:
        exercise(Path(work))
    print("Atomic publication, concurrent removal, 8 preserved paths, 8 hypothetical candidates and rollback passed")
