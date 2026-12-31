"""Storage and filesystem drivers for the x86-64 Linux 7.4.0 console installer."""
from pathlib import Path

if __package__:
    from . import diagnostic_input
else:
    import diagnostic_input


# Direct ELF dependencies, in insertion order. The shared validator checks
# the corresponding transitive sets in modules.dep. UEFI reads the medium
# before kernel startup. Linux needs neither USB mass storage nor UAS.
STORAGE = {
    "drivers/virtio/virtio_ring": (),
    "drivers/virtio/virtio": ("virtio_ring",),
    "drivers/virtio/virtio_pci_legacy_dev": (),
    "drivers/virtio/virtio_pci_modern_dev": (),
    "drivers/virtio/virtio_pci": ("virtio_ring", "virtio", "virtio_pci_legacy_dev", "virtio_pci_modern_dev"),
    "drivers/block/virtio_blk": ("virtio_ring", "virtio"),
    "drivers/scsi/scsi_common": (),
    "drivers/scsi/scsi_mod": ("scsi_common",),
    "drivers/scsi/sd_mod": ("scsi_mod", "scsi_common"),
    "drivers/ata/libata": ("scsi_common", "scsi_mod"),
    "drivers/ata/libahci": ("libata",),
    "drivers/ata/ahci": ("libata", "libahci"),
    "drivers/nvme/common/nvme-auth": (),
    "drivers/nvme/common/nvme-keyring": (),
    "drivers/nvme/host/nvme-core": ("nvme_auth", "nvme_keyring"),
    "drivers/nvme/host/nvme": ("nvme_core",),
    "fs/jbd2/jbd2": (),
    "fs/mbcache": (),
    "lib/crc/crc16": (),
    "fs/ext4/ext4": ("crc16", "jbd2", "mbcache"),
    "fs/nls/nls_cp437": (),
    "fs/nls/nls_iso8859-1": (),
    "fs/fat/fat": (),
    "fs/fat/vfat": ("fat",),
}


def stage(root: Path, tree: Path, *, status_port=False) -> list[str]:
    """Stage plain .ko files and lib/storage/order, independently of the keyboard."""
    # ext4.ko is 2.54 MiB on the reference kernel. Keep the 8 MiB set bound.
    modules = STORAGE
    if status_port:
        modules = STORAGE | {"drivers/char/virtio_console": ("virtio", "virtio_ring")}
    return diagnostic_input.stage_modules(root, tree, "storage", modules, 4 << 20)
