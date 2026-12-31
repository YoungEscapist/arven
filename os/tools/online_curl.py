"""Stage the host store curl and a pinned nixpkgs CA bundle for the installed guest."""
from hashlib import sha256
from pathlib import Path

if __package__:
    from . import image
else:
    import image


CURL = Path("/run/current-system/sw/bin/curl")
CA_BUNDLE = Path("/etc/ssl/certs/ca-certificates.crt")
# nixpkgs cacert with the default empty blocklist and no extra certificates.
CACERT = Path("/nix/store/j8kb3zn9kvx1f4ny1jlf21w8gd4zh2k8-nss-cacert-3.131.1"
              "/etc/ssl/certs/ca-bundle.crt")
CACERT_SHA256 = "81ffe9877138a9e9bee56e067479a5abd59c65cdbb310d830b13108e1afe4e33"


def stage(root: Path) -> None:
    ca = CACERT.read_bytes()
    if sha256(ca).hexdigest() != CACERT_SHA256:
        raise ValueError(f"CA bundle digest mismatch: {CACERT}")
    binary = CURL.resolve(strict=True)
    if not binary.is_relative_to("/nix/store"):
        raise ValueError(f"expected the system curl in the Nix store: {binary}")

    image.trusted_program(root, binary, "libexec/curl", runtime="curl")
    # The executable's RPATH also supplies dependencies of the bundled libraries.
    for lib in sorted((root / "lib/curl").iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)

    cert = root / CA_BUNDLE.relative_to("/")
    cert.parent.mkdir(parents=True, exist_ok=True)
    cert.write_bytes(ca)
    cert.chmod(0o644)
    command = root / "bin/curl"
    command.parent.mkdir(parents=True, exist_ok=True)
    command.write_text("#!/bin/sh\n"
                       f"export SSL_CERT_FILE=\"${{SSL_CERT_FILE:-{CA_BUNDLE}}}\"\n"
                       "exec /libexec/curl \"$@\"\n")
    command.chmod(0o755)
