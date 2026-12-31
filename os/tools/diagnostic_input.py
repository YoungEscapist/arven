"""Stage the x86-64 keyboard drivers for the Linux 7.4.0 diagnostic initramfs."""
import lzma
from pathlib import Path
import stat
import tempfile

if __package__:
    from . import personal
else:
    import personal


VERSION = "7.4.0"
MAX_MODULE = 2 << 20
MAX_TOTAL = 8 << 20

# Ordered allowlist for this kernel configuration. Register input handlers
# before the PCI controllers enumerate their USB devices. Keep PS/2 last so
# the absence of an i8042 controller does not delay a USB keyboard.
INPUT = {
    "input/evdev": (),
    "hid/hid": (),
    "hid/hid-generic": ("hid",),
    "hid/usbhid/usbhid": ("hid",),
    "usb/host/xhci-hcd": (),
    "usb/host/xhci-pci": ("xhci_hcd",),
    "input/serio/serio": (),
    "input/serio/i8042": ("serio",),
    "input/serio/libps2": (),
    "input/vivaldi-fmap": (),
    "input/keyboard/atkbd": ("serio", "libps2", "vivaldi_fmap"),
}


def _name(path):
    return path.rsplit("/", 1)[-1].partition(".ko")[0].replace("-", "_")


def _paths(data, modules):
    """Treat modules.dep as a cross-check, never as an authority for extra files."""
    allowed = {_name(stem): f"kernel/{stem}.ko" for stem in modules}
    if len(allowed) != len(modules):
        raise ValueError("ambiguous driver name in allowlist")
    rows = {}
    for line in data.decode("ascii").splitlines():
        path, colon, refs = line.partition(":")
        if not colon or not path or len(line) > 65536:
            raise ValueError("invalid modules.dep record")
        name = _name(path)
        if name not in allowed:
            continue
        if name in rows or path.removesuffix(".xz") != allowed[name]:
            raise ValueError(f"duplicate or unexpected kernel driver path: {name}")
        rows[name] = path, refs.split()

    paths, closure = {}, {}
    for stem, required in modules.items():
        name = _name(stem)
        if name not in rows:
            raise ValueError(f"missing Linux {VERSION} kernel driver: {name}")
        path, refs = rows[name]
        # ELF metadata lists direct dependencies. modules.dep includes the
        # transitive closure, with full paths and compression suffixes.
        if not all(dep in closure for dep in required):
            raise ValueError(f"unordered dependency in driver allowlist: {name}")
        needed = set().union(*(closure[dep] for dep in required))
        if sorted(refs) != sorted(needed):
            raise ValueError(f"unexpected modules.dep dependencies: {name}")
        closure[name] = needed | {path}
        paths[name] = path, required
    return paths


def _module(data, path, required, limit):
    if path.endswith(".xz"):
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=32 << 20)
        try:
            data = decoder.decompress(data, max_length=limit + 1)
        except lzma.LZMAError as error:
            raise ValueError(f"invalid compressed driver: {path}") from error
        if not decoder.eof or decoder.unused_data or len(data) > limit:
            raise ValueError(f"truncated, trailing or oversized driver: {path}")

    # ELF64, little-endian, ET_REL, EM_X86_64. Require the module's own
    # identity and dependency metadata to agree with the index as well.
    if not data.startswith(b"\x7fELF\x02\x01\x01") or data[16:20] != b"\x01\x00\x3e\x00":
        raise ValueError(f"expected a relocatable x86-64 driver: {path}")

    def field(key):
        marker = b"\0" + key + b"="
        # dm_mod also has a status format string outside .modinfo.
        status = b"\0name=%s,uuid=%s,major=%d,minor=%d,minor_count=%d,num_targets=%u;\0"
        metadata = data
        if key == b"name" and _name(path) == "dm_mod":
            metadata = data.replace(status, b"\0", 1)
        if metadata.count(marker) != 1:
            raise ValueError(f"missing or repeated driver metadata: {path}")
        start = metadata.index(marker) + len(marker)
        end = metadata.find(b"\0", start, start + 512)
        if end < 0:
            raise ValueError(f"invalid driver metadata: {path}")
        return metadata[start:end].decode("ascii")

    version = field(b"vermagic")
    if not version.startswith(VERSION + " ") or field(b"name") != _name(path):
        raise ValueError(f"wrong Linux driver name or version: {path}")
    dependencies = field(b"depends").replace("-", "_")
    if sorted(dependencies.split(",") if dependencies else []) != sorted(required):
        raise ValueError(f"wrong driver dependencies: {path}")
    return data, version


def stage_modules(root: Path, tree: Path, folder: str, modules: dict, limit: int) -> list[str]:
    """Validate a fixed set of drivers before publishing a new directory."""
    if folder not in ("input", "storage", "network", "display", "crypto"):
        raise ValueError("unknown driver set")
    lib = root / "lib"
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("expected an existing initramfs directory")
    lib.mkdir(exist_ok=True)
    if not stat.S_ISDIR(lib.lstat().st_mode):
        raise ValueError("expected an initramfs lib directory")
    with personal.directory(tree / VERSION) as base, tempfile.TemporaryDirectory(dir=lib) as tmp:
        paths = _paths(personal.read(base, "modules.dep", 4 << 20), modules)
        output = Path(tmp) / folder
        output.mkdir()
        total, version = 0, None
        for name, (path, required) in paths.items():
            raw, magic = _module(personal.read(base, path, limit), path, required, limit)
            total += len(raw)
            if total > MAX_TOTAL or version not in (None, magic):
                raise ValueError("oversized or inconsistent Linux driver set")
            version = magic
            (output / (name + ".ko")).write_bytes(raw)
        (output / "order").write_text("".join(name + "\n" for name in paths), encoding="ascii")
        personal.publish(output, lib / folder)
    return list(paths)


def stage(root: Path, tree: Path) -> list[str]:
    """Read trusted kernel inputs and publish a fresh lib/input in a private build tree."""
    modules = {"drivers/" + stem: deps for stem, deps in INPUT.items()}
    return stage_modules(root, tree, "input", modules, MAX_MODULE)
