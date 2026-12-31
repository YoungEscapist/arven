"""Compare a personal Nith draft with both boot profiles in a portable VM, without executing the VM."""
from contextlib import ExitStack
import hashlib
import mmap
import os
import stat
import sys
from types import SimpleNamespace
import zipfile

import image
import local_index
import profile_runner
import universal_guest as guest
import user_pool
import vm_diff


AVAILABLE = b"etc/nit/available.lock"
TEMPLATE = b"etc/nixith/user/profile.nith"
SERVICES = b"etc/nixith/user/services.nith"
BOOT = (b".nit-origin.lock", b"profiles/1/nit.lock")
INDEX = {b"etc/nit/" + name.encode(): name for name in local_index.FILES}
BASE = frozenset((*INDEX, *BOOT, SERVICES))
PERSONAL = frozenset((AVAILABLE, TEMPLATE))
PARENTS = frozenset(name.rsplit(b"/", i)[0] for name in BASE | PERSONAL for i in range(1, name.count(b"/") + 1))


class Programs:
    """Index the final guest root without opening links or copying executable contents."""
    def __init__(self):
        self.modes = {}
        self.links = {}
        self.total = 0

    def record(self, name, mode, data, begin, end):
        # Entries can be overlaid by later layers, including the personal
        # client binaries. A regular file replaces an earlier symlink.
        path = "/" + os.fsdecode(name)
        self.total += len(name)
        if stat.S_ISLNK(mode):
            if not 0 < end - begin < 4096:
                raise ValueError("invalid guest link length")
            self.total += end - begin
            self.links[path] = os.fsdecode(data[begin:end])
        else:
            self.links.pop(path, None)
        self.modes[path] = mode
        if self.total > 32 << 20 or len(self.modes) > 131072:
            raise ValueError("too many guest file names to inspect")

    def check(self, target, output):
        deferred = []
        lines = output.split("\n")
        if lines.pop():
            raise ValueError("incomplete service command record from nith")
        for row in lines:
            fields = row.split("\t")
            if len(fields) != 3:
                raise ValueError("unexpected service command record from nith")
            unit, phase, command = fields
            if (phase not in ("exec", "stop_exec") or not unit or not command.startswith("/")
                    or any(ord(c) < 32 or ord(c) == 127 for c in unit + command)):
                raise ValueError("unexpected service command record from nith")
            # Mounts and the personal home appear only in the guest. The
            # offline reader must not open paths in the caller's home.
            if command.startswith(("/dev/", "/proc/", "/sys/", "/run/", "/tmp/", "/home/")):
                deferred.append(f"{unit} {phase}")
            elif not image.guest_executable(command, self.modes, self.links, personal=True):
                raise ValueError(f"{target} {unit} {phase}: missing or non-executable guest program {command}")
        return deferred


def collect(data, meta, lengths, *, programs=None, include_home=True):
    """Read only fixed regular inputs. No guest pathname becomes a host pathname."""
    offset = 0
    inputs = {}
    for part in (*image.parts, *lengths):
        start = offset
        for name, mode, begin, end in vm_diff.records(data, start):
            if name is None:
                offset = end
                break
            if programs is not None and (include_home or part not in ("home", "seed")):
                programs.record(name, mode, data, begin, end)
            if name in PARENTS and not stat.S_ISDIR(mode):
                raise ValueError("invalid parent of a personal profile input")
            if name not in BASE and name not in PERSONAL:
                continue
            misplaced = part not in image.parts if name in BASE else part != "profile"
            if misplaced or name in inputs or not stat.S_ISREG(mode) or not 0 < end - begin <= local_index.MAX:
                raise ValueError("invalid, duplicate or misplaced personal profile input")
            inputs[name] = data[begin:end]
        if part in image.parts:
            with memoryview(data)[start:offset] as chunk:
                if hashlib.sha256(chunk).hexdigest() != meta["objects"][part]:
                    raise ValueError(f"{part} component checksum mismatch")
        elif offset - start != lengths[part]:
            raise ValueError(f"unexpected contents in the {part} layer")
    if offset != len(data) or inputs.keys() != BASE | PERSONAL:
        raise ValueError("missing personal profile inputs or unexpected trailing data")
    return inputs


def read_target(stream, fingerprint, target, saved, programs):
    # The optional home transport is verified with an empty seed. Never send
    # the caller's saved home or draft into the archive loader.
    seed = SimpleNamespace(number=0, data=None) if saved else None
    with ExitStack() as stack:
        meta, (_, fd), _ = guest.load(stream, stack, target, expected=fingerprint, store=seed)
        return inspect_target(stream, target, meta, fd, programs, saved=saved)


def inspect_target(stream, target, meta, fd, programs, *, saved, include_home=True):
    """Inspect the already sealed initramfs while the archive loader owns its descriptor."""
    with zipfile.ZipFile(stream) as archive:
        boot = archive.read(f"{target}/nit.lock")
        base = archive.getinfo(f"{target}/initrd").file_size
        lengths = {}
        if saved:
            lengths["home"] = archive.getinfo(f"{target}/home.cpio").file_size
        lengths["profile"] = archive.getinfo(f"{target}/profile.cpio").file_size
    with mmap.mmap(fd, 0, access=mmap.ACCESS_READ) as data:
        if saved:
            lengths["seed"] = len(data) - base - sum(lengths.values())
        inputs = collect(data, meta, lengths, programs=programs, include_home=include_home)
    if any(inputs[name] != boot for name in BOOT):
        raise ValueError(f"{target} does not start from the declared personal lock")
    return inputs


def trusted_pool(work, target, inputs):
    """Only locally trusted public keys may vouch for a portable selection."""
    lock = work / "catalog.lock"
    lock.write_bytes(inputs[AVAILABLE])
    lock.chmod(0o600)
    names = guest.selection(inputs[AVAILABLE], target)[2]
    if sorted(local_index.pool_for(names)) != names:
        raise ValueError(f"{target} does not contain the base personal pool")
    try:
        files = image.catalogue(lock)
    except local_index.MissingCatalogue as error:
        raise ValueError(f"missing local catalogue {local_index.lock_id(lock)} for this archive, "
                         "set NIXITH_CATALOGS to the trusted registry used to build it") from error
    if any(inputs[key] != files[name].read_bytes() for key, name in INDEX.items()):
        raise ValueError(f"{target} embedded catalogue differs from the trusted local catalogue")
    for wanted, expected in ((names, inputs[AVAILABLE]), (user_pool.INITIAL, inputs[BOOT[0]])):
        if local_index.lock_for(image.nit_cli, files, wanted, target=target) != expected:
            raise ValueError(f"{target} lock differs from the signed records")
    return names, files


def check_draft(folder, compiler, draft, target, files, *, with_commands=False):
    """Compile the private copy against the native lock. Never execute a service."""
    source = folder / "profile.nith"
    source.write_bytes(draft)
    source.chmod(0o600)
    output = folder / "export"
    flags = ["--commands"] if with_commands else []
    commands = image.run(compiler, "profile", *flags, "--system", target, source, output)
    chosen = (output / "nit.lock").read_bytes()
    names = guest.selection(chosen, target)[2]
    if not set(user_pool.INITIAL).issubset(names):
        raise ValueError("personal profiles must keep hello and ripgrep selected at boot")
    if chosen != local_index.lock_for(image.nit_cli, files, names, target=target):
        raise ValueError(f"{target} personal lock differs from the signed records")
    return output, commands


def transition(work, host, target, inputs, files, draft, programs, *, require_programs=False):
    # The single-file profile compiler rejects imports and system settings.
    # Never run the general import-capable loader directly on a guest file.
    def compile_profile(name, body):
        source, export = work / (name + ".nith"), work / name
        source.write_bytes(body)
        source.chmod(0o600)
        image.run(host, "profile", "--system", target, source, export)
        return export

    before = compile_profile("before", inputs[TEMPLATE])
    boot = compile_profile("boot", b'packages "catalog.lock" "native" [hello, ripgrep]' + b"\n" + inputs[SERVICES])
    if (any((before / key).read_bytes() != (boot / key).read_bytes()
            for key in ("nit.lock", "services/plan", "services/dispatch"))
            or (before / "nit.lock").read_bytes() != inputs[BOOT[0]]):
        raise ValueError(f"{target} default personal profile differs from the initial services or programs")
    after, commands = check_draft(work, host, draft, target, files, with_commands=True)
    deferred = programs.check(target, commands)
    if require_programs and deferred:
        raise ValueError("first-login service executables must already be in the installer: "
                         + ", ".join(deferred))
    packages = list(vm_diff.package_changes(before, after))
    services = image.run(host, "plan", "--compiled", before / "services/plan", after / "services/plan").splitlines()
    changes = packages + services
    changes.extend(f"Check in the guest: {action}" for action in deferred)
    return [target, *("  " + item for item in changes or ["No changes"])]


def report(work, host, source, draft, roles, *, saved):
    targets = {}
    common = None
    with profile_runner.reader(source) as (stream, fingerprint):
        for target in guest.TARGETS:
            folder = work / target
            folder.mkdir(mode=0o700)
            programs = Programs()
            inputs = read_target(stream, fingerprint, target, saved, programs)
            names, files = trusted_pool(folder, target, inputs)
            if common is not None and names != common:
                raise ValueError("the two personal package pools disagree")
            common = names
            targets[target] = folder, inputs, files, programs
    missing = roles.keys() - set(common)
    if missing:
        detail = ", ".join(f"{name} ({roles[name]})" for name in sorted(missing))
        print(f"Missing from this archive: {detail}", file=sys.stderr)
        return 1
    # No partial results if either architecture fails validation.
    lines = ["Personal profile after a fresh boot (offline plan)"]
    for target, (folder, inputs, files, programs) in targets.items():
        lines.extend(transition(folder, host, target, inputs, files, draft, programs))
    print("\n".join(lines))
    return 0
