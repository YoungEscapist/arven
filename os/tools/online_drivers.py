"""Stage x86-64 network drivers for the Linux 7.4.0 console installer."""
from pathlib import Path
import stat
import tempfile

if __package__:
    from . import diagnostic_input, personal
else:
    import diagnostic_input
    import personal


# Include the full ELF dependency closure during validation. virtio and
# virtio_ring are removed from the network payload when console storage has
# already staged them, since its startup order loads them first.
NETWORK = {
    "drivers/virtio/virtio_ring": (),
    "drivers/virtio/virtio": ("virtio_ring",),
    "net/core/failover": (),
    "drivers/net/net_failover": ("failover",),
    "drivers/net/virtio_net": ("virtio_ring", "virtio", "net_failover"),
    "drivers/net/ethernet/intel/e1000/e1000": (),
    "net/packet/af_packet": (),
}
STORAGE_DEPENDENCIES = ("virtio", "virtio_ring")


def stage(root: Path, tree: Path) -> list[str]:
    """Validate module.dep and ELF metadata, then publish lib/network/order."""
    root = Path(root)
    lib = root / "lib"
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError("expected an existing initramfs directory")
    lib.mkdir(exist_ok=True)
    if not stat.S_ISDIR(lib.lstat().st_mode):
        raise ValueError("expected an initramfs lib directory")

    storage = lib / "storage"
    reused = False
    if storage.exists():
        if not stat.S_ISDIR(storage.lstat().st_mode):
            raise ValueError("expected an initramfs storage directory")
        try:
            reused = all(stat.S_ISREG((storage / (name + ".ko")).lstat().st_mode)
                         for name in STORAGE_DEPENDENCIES)
        except FileNotFoundError:
            reused = False

    with tempfile.TemporaryDirectory(dir=lib) as tmp:
        scratch = Path(tmp) / "root"
        scratch.mkdir()
        diagnostic_input.stage_modules(scratch, tree, "network", NETWORK, 4 << 20)
        output = scratch / "lib/network"
        names = [diagnostic_input._name(stem) for stem in NETWORK]
        if reused:
            for name in STORAGE_DEPENDENCIES:
                (output / (name + ".ko")).unlink()
            names = [name for name in names if name not in STORAGE_DEPENDENCIES]
            (output / "order").write_text("".join(name + "\n" for name in names), encoding="ascii")
        personal.publish(output, lib / "network")
    return names
