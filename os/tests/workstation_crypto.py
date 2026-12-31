#!/usr/bin/env python3
"""Check the staged workstation runtime in an empty namespace without devices."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import diagnostic_input
import image
import workstation_crypto


def test(root):
    order = workstation_crypto.stage(root)
    drivers = root / "lib/crypto"
    assert (drivers / "order").read_text().splitlines() == order
    assert order == ["aead", "aes", "xts", "gf128mul", "aesni_intel", "tee", "asn1_encoder",
                     "trusted", "encrypted_keys", "dm_mod", "dm_crypt"]
    raw = (drivers / "dm_mod.ko").read_bytes()
    for extra in (b"name=dm_mod", b"name=other", b"name=%s"):
        try:
            diagnostic_input._module(raw + b"\0" + extra + b"\0", "dm-mod.ko", (), 2 << 20)
        except ValueError as error:
            assert "repeated driver metadata" in str(error)
        else:
            raise AssertionError("accepted a duplicate module name")

    sandbox = ["bwrap", "--unshare-all", "--clearenv", "--ro-bind", root, "/"]
    binary = "/bin/cryptsetup"
    loader = "/lib/crypt/ld-linux-x86-64.so.2"
    assert image.run("patchelf", "--print-interpreter", root / "bin/cryptsetup").strip() == loader
    assert image.run("patchelf", "--print-rpath", root / "bin/cryptsetup").strip() == "/lib/crypt"
    for library in (root / "lib/crypt").iterdir():
        assert not image.run("patchelf", "--print-rpath", library).strip()
    dependencies = image.run(*sandbox, loader, "--list", binary)
    for line in dependencies.splitlines():
        if "linux-vdso." not in line:
            assert line.split(" => ")[-1].strip().startswith("/lib/crypt/")
    assert image.run(*sandbox, binary, "--version").startswith("cryptsetup 2.8.8 ")
    assert "argon2id" in image.run(*sandbox, binary, "--help")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir="/dev/shm") as work:
        test(Path(work))
    print("PASS workstation cryptsetup runtime and Linux 7.4.0 driver closure")
