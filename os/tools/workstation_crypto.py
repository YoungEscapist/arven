"""Bundle the workstation guest's LUKS2 userspace and Linux 7.4.0 drivers."""
from pathlib import Path

if __package__:
    from . import diagnostic_input, image
else:
    import diagnostic_input
    import image


CRYPTSETUP = Path("/nix/store/qqj65mhi0amxf2xh16kw9gql47n0kbzc-cryptsetup-2.8.8-bin/bin/cryptsetup")
DIGEST = "5bffc4a2e0ac3ef14ee5bc90987756c55fd663a4cdf768bc9c070eed46b1ed80"

# ecb (the xts soft dependency) and libaes are built into this kernel.
# Register generic AES before the optional CPU-specific implementation.
MODULES = {
    "crypto/aead": (),
    "crypto/aes": ("aead",),
    "crypto/xts": (),
    "lib/crypto/gf128mul": (),
    "arch/x86/crypto/aesni-intel": ("aead", "gf128mul"),
    "drivers/tee/tee": (),
    "lib/asn1_encoder": (),
    "security/keys/trusted-keys/trusted": ("asn1_encoder", "tee"),
    "security/keys/encrypted-keys/encrypted-keys": ("trusted",),
    "drivers/md/dm-mod": (),
    "drivers/md/dm-crypt": ("dm_mod", "aead", "trusted", "encrypted_keys"),
}


def stage(root: Path, *, kernshuffle=False, modules=None) -> list[str]:
    if image.sha(CRYPTSETUP) != DIGEST:
        raise ValueError("unexpected workstation cryptsetup executable")
    # With the dedicated VM config AES does not import symbols from aead.
    required = MODULES | {"crypto/aes": ()} if kernshuffle else MODULES
    drivers = diagnostic_input.stage_modules(root, image.modules if modules is None else modules,
                                             "crypto", required, 2 << 20)
    # This build uses OpenSSL's built-in Argon2 implementation.
    image.trusted_program(root, CRYPTSETUP, "bin/cryptsetup", runtime="crypt")
    for library in sorted((root / "lib/crypt").iterdir()):
        if image.run("patchelf", "--print-rpath", library).strip():
            image.run("patchelf", "--remove-rpath", library)
    return drivers
