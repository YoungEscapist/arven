"""Opt-in, bounded Source Lab result cache for the two reviewed architectures."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat

import personal
from source_build_common import require
import source_console_results as results
from source_try import Destination, NAMES
import source_try as trial


def label(key):
    system, kind, choice = key
    return system + "-" + NAMES[kind, choice]


class Cache:
    """Each entry is a complete, independently importable Source Kit result."""

    def __init__(self, stack, path, rows, locks):
        self.path = path.absolute()
        self.fd = stack.enter_context(personal.directory(self.path))
        self.root = self.path.resolve(strict=True)
        system_path = any(self.root.is_relative_to(p) for p in ("/dev", "/sys", "/proc", "/nix"))
        require(not system_path or self.root.is_relative_to("/dev/shm"), "use a dedicated user cache directory")
        self.rows = rows
        self.locks = locks
        self.keys = {label(key): key for key in locks}
        self.refresh()

    def refresh(self):
        with self.locked(fcntl.LOCK_SH):
            self.entries = self.read_all()

    def pinned(self):
        info = os.fstat(self.fd)
        require(os.path.samestat(info, self.path.lstat()) and os.path.samestat(info, self.root.stat())
                and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "use your own private cache directory (mkdir -m 700)")
        return self.root

    @contextmanager
    def locked(self, mode):
        try:
            fcntl.flock(self.fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("the cache is busy") from None
        try:
            self.pinned()
            yield
        finally:
            fcntl.flock(self.fd, fcntl.LOCK_UN)

    def separate(self, fd):
        parent = Path(f"/proc/self/fd/{fd}").resolve(strict=True)
        require(not parent.is_relative_to(self.pinned()), "keep saved files outside the cache")

    def read_all(self):
        found = {}
        # Entry names never come from the request. Limit enumeration to the
        # reviewed catalog, even when passed an unrelated directory by mistake.
        # A long-lived directory handle may still see the previous end of
        # directory after a concurrent insert. Get a fresh file description
        # relative to the locked inode, never by reopening a caller pathname.
        with personal.directory(".", self.fd) as scan_fd, os.scandir(scan_fd) as entries:
            for entry in entries:
                key = self.keys.get(entry.name)
                require(key and key not in found, "unknown cache entry")
                with personal.directory(label(key), self.fd) as fd:
                    info = os.fstat(fd)
                    require(info.st_uid == os.getuid() and not info.st_mode & 0o022,
                            "unsafe cache entry directory")
                    expected = {"build.lock", *results.CONTROLS,
                                *(results.NAMES[n] for n in results.NODES[key[1:]])}
                    with os.scandir(fd) as files:
                        for item in files:
                            require(item.name in expected, "unknown cache file")
                            expected.remove(item.name)
                            item_info = item.stat(follow_symlinks=False)
                            require(stat.S_ISREG(item_info.st_mode) and item_info.st_nlink == 1
                                    and item_info.st_uid == os.getuid() and not item_info.st_mode & 0o022,
                                    "unsafe cached result")
                    require(not expected, "missing cache file")
                    actual, outputs = results.read_open(fd, self.rows, self.locks)
                    require(actual == key, "cached result does not match the entry name")
                    found[key] = outputs
        return found

    def available(self, key):
        selected = {}
        for case, outputs in self.entries.items():
            if case[0] == key[0]:
                for node in results.NODES[key[1:]]:
                    if node in outputs:
                        require(selected.setdefault(node, outputs[node]) == outputs[node],
                                "inconsistent cached output")
        return selected

    def store(self, key, outputs):
        # QEMU runs outside the directory lock. Recheck all entries before
        # publication, including a result another build may have just saved.
        with self.locked(fcntl.LOCK_EX):
            current = self.read_all()
            if key in current:
                return False
            Destination(self.fd, label(key), self.pinned()).publish(outputs)
            return True


# The include output is shared between three projects. Plan its standalone
# build first so that later variants can consume it from the verified cache.
ORDER = (("component", "off"), ("component", "on"), ("variant", "off"), ("variant", "on"))


def schedule(archive, rows, locks, platform, cache):
    """Check all four kits before any publication, without inventing cached bytes."""
    kits = trial.metadata(archive, rows)
    planned = set()
    jobs = []
    for selection in ORDER:
        key = (platform, *selection)
        found = cache.available(key)
        nodes = results.NODES[selection]
        missing = tuple(node for node in nodes if node not in found and node not in planned)
        partial = 0 < len(missing) < len(nodes)
        steps, data = trial.recipe(archive, rows, kits, key, locks[key], reuse=partial)
        for step in steps:
            if step.node in found:
                step.verify(found[step.node])
            if partial and step.node not in missing:
                # The reuse kit carries a pinned reference for this dependency.
                # Only a verified, published build can supply its actual bytes.
                require(step.archive in data, "missing dependency in the reuse kit")
                step.verify(data[step.archive])
                if step.node in found:
                    require(found[step.node] == data[step.archive], "wrong cached dependency")
        planned.update(missing)
        jobs.append((key, missing))
    return jobs


def fill(archive, rows, locks, platform, cache, *, plan, tcg):
    """Populate one architecture. Each project is an independent commit."""
    jobs = schedule(archive, rows, locks, platform, cache)
    print("Source Lab  /  cache  /  " + platform)
    for key, missing in jobs:
        action = "ready" if key in cache.entries else "build" if missing else "reuse"
        print(f"{action:5}  {label(key)}", *(results.NAMES[n] for n in missing))
    count = 2 * sum(len(missing) for _, missing in jobs)
    print(f"{count} disposable build VMs, no activation or session", flush=True)
    if plan:
        return
    stored = guests = 0
    for key, missing in jobs:
        # Never hold the cache lock while waiting for a VM. A concurrent
        # publisher may have saved more results since the plan was printed.
        cache.refresh()
        if key in cache.entries:
            continue
        build = trial.prepare(archive, rows, locks, key, None, cache)
        actual = {step.node for step in build.steps if step.node not in build.cached}
        require(actual.issubset(missing), "cache lost a planned dependency, please retry")
        outputs, _ = build.build(archive, rows, tcg)
        guests += build.build_count
        if cache.store(key, outputs):
            stored += 1
            print("Cached", label(key), flush=True)
    cache.refresh()
    require(all(key in cache.entries for key, _ in jobs), "cache changed during verification, please retry")
    print(f"Verified {len(jobs)} projects for {platform}, stored {stored}, started {guests} build VMs.")
