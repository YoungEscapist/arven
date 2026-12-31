#!/usr/bin/env python3
"""Build a test-only PAM login for an isolated installed Workstation.

These artifacts never enter the Workstation release builder. The service
only checks the local login before ninit starts the existing user session.
"""
from pathlib import Path
import argparse
import os
import shlex
import shutil
import stat
import subprocess as sp
import sys
import tempfile

from vm_access_pam import ROOT, PAM, PINS, SODIUM, SODIUM_SHA256
import console_install
import image

SOURCE = ROOT / "tests/login"
PROVIDER = "pam_nixith_login.so"
DENY = "pam_deny.so"
PROGRAM = "console-test-login"
LIBPAM = PAM / "lib/libpam.so.0"
REJECT = PAM / "lib/security/pam_deny.so"
FOLDER = "etc/nixith/pam-login"
RUNTIME = "lib/setup-lib"
GLIBC = Path("/nix/store/754mnxiiif3q5jm5qvczm0a0d50bp9zf-glibc-2.44-57/lib")
GCC = Path("/nix/store/4xqn7w1bzyqq6sbdwsa2kq6718vj9f6g-gcc-16.2.0-lib/lib")
LOADER = "ld-linux-x86-64.so.2"
NEEDED = {"libsodium.so.26", "libgcc_s.so.1", "libc.so.6", LOADER, "libpam.so.0"}
CLIENT_PATH = os.pathsep.join(map(str, (SODIUM, PAM / "lib", GLIBC, GCC)))
# SHA-256 after removing the Nix RUNPATH from the pinned denial module.
DENY_SHA256 = "10c0f10a950cd59d296caadbdc412020a1e293b42086a0465baab648ffd6d6f7"
CONFIG = ("auth requisite /lib/setup-lib/pam_nixith_login.so\n"
          "account requisite /lib/setup-lib/pam_nixith_login.so\n")
BLOCK = "account required /lib/setup-lib/pam_deny.so\n"
OTHER = "".join(f"{step} requisite /lib/setup-lib/pam_deny.so\n"
                for step in ("auth", "account", "session", "password"))


def require(cond, message):
    if not cond:
        raise ValueError(message)


def pins():
    for path, digest in ((LIBPAM, PINS[LIBPAM]), (REJECT, PINS[REJECT]),
                         (SODIUM / "libsodium.so.26", SODIUM_SHA256)):
        require(image.sha(path) == digest, f"unexpected login dependency: {path.name}")


def compilers():
    rust = [os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-Dwarnings", "-O",
            "--cfg", "workstation", "-C", "panic=abort", "-C", "relocation-model=pic",
            "-C", "strip=symbols", "-L", f"native={SODIUM}", "-L", f"native={PAM}/lib",
            *shlex.split(os.environ.get("RUSTFLAGS", ""))]
    entry = ROOT / "console_install/main.rs"
    cc = [os.environ.get("CC", "cc"), "-std=c11", "-O2", "-fPIC",
          "-Wall", "-Wextra", "-Werror", "-I", PAM / "include"]
    return rust, cc, entry


def build_provider(work, stage, rust, cc, entry, provider, *, flags=()):
    lib = work / "login.a"
    obj = work / "adapter.o"
    probe = work / "answer-test"
    image.run(*cc, SOURCE / "answer_test.c", "-L", PAM / "lib", "-lpam", "-o", probe)
    image.run(probe)
    print("PASS single hidden prompt, malformed and repeated conversations refused")
    # This build exports only the module's three private Rust callbacks.
    # The console installer main function is unreachable in a static library.
    image.run(*rust, "--crate-name", "nx_login", "--crate-type=staticlib",
              "--cfg", "nx_login_module", *flags, "-Adead_code", entry, "-o", lib)
    image.run(*cc, "-DNX_LOGIN_PROVIDER", "-shared", "-Wl,-z,defs",
              "-Wl,--exclude-libs,ALL", "-Wl,--gc-sections", SOURCE / "adapter.c", lib,
              "-L", SODIUM, "-L", PAM / "lib", "-Wl,--as-needed", "-lsodium", "-lpam",
              "-o", stage / provider)
    image.run(*cc, "-c", SOURCE / "adapter.c", "-o", obj)
    return obj


def build(out, *, paired=False, brush=False):
    """Compile both client variants and a shared Rust verifier as the developer."""
    require(not brush or paired, "Brush login is limited to the paired fixture")
    pins()
    rust, cc, entry = compilers()
    if paired:
        rust.extend(("--cfg", "nx_pair_test"))
    root = out.parent.resolve(strict=True)
    require(not os.path.lexists(out) and not any(root.is_relative_to(p)
            for p in ("/dev", "/sys", "/proc", "/nix")), "use a new private build directory")
    with tempfile.TemporaryDirectory(dir=root, prefix=".login-build-") as tmp:
        work = Path(tmp)
        stage = work / "compiled"
        stage.mkdir(mode=0o700)
        obj = build_provider(work, stage, rust, cc, entry, PROVIDER)
        for variant in ("normal", "deny"):
            image.run(*rust, "--cfg", "nx_login_client",
                      *(["--cfg", "brush_shell"] if brush else []),
                      *(["--cfg", "nx_login_deny"] if variant == "deny" else []),
                      "-C", f"link-arg={obj}", "-C", "link-arg=-lpam", entry,
                      "-o", stage / f"{PROGRAM}-{variant}")
        shutil.copyfile(REJECT, stage / DENY)
        for name in (PROVIDER, DENY):
            image.run("patchelf", "--remove-rpath", stage / name)
        for file in sorted(stage.iterdir()):
            file.chmod(0o500 if file.name.startswith(PROGRAM) else 0o400)
            print(image.sha(file), file.name)
        verify_tools(stage, paired=paired, brush=brush)
        stage.rename(out)


def verify_tools(out, *, paired=False, brush=False):
    require(not brush or paired, "unpaired Brush login")
    pins()
    product = b"NixithPairTest01" if paired else b"NixithLoginTest1"
    unused = {b"NixithPairTest01", b"NixithLoginTest1", b"NixithVerifyTest1"} - {product}
    info = out.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
            "private login build directory required")
    require({p.name for p in out.iterdir()} == {PROVIDER, DENY, PROGRAM+"-normal", PROGRAM+"-deny"},
            "unexpected login build contents")
    for p in out.iterdir():
        info = p.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and info.st_mode & 0o7022 == 0 and 0 < info.st_size < 8 << 20,
                "unexpected login component")
    require(image.sha(out / DENY) == DENY_SHA256, "unexpected account denial module")
    # Inspect the developer's ELF files statically. No program from the supplied
    # installation image is ever used to resolve the client dependencies.
    for variant in ("normal", "deny"):
        binary = out / (PROGRAM + "-" + variant)
        require(image.run("patchelf", "--print-interpreter", binary).strip() == str(GLIBC / LOADER)
                and image.run("patchelf", "--print-rpath", binary).strip() == CLIENT_PATH
                and set(image.run("patchelf", "--print-needed", binary).splitlines()) == NEEDED,
                "unexpected client linkage")
        blob = binary.read_bytes()
        require((b"/bin/brush" in blob) == brush, "login client shell does not match fixture")
        require(b"NX-PAM-LOGIN auth and account accepted" in blob and product in blob
                and not any(marker in blob for marker in unused)
                and (b"NX-PAM-LOGIN account refused" in blob) == (variant == "deny"),
                "wrong login variant")
    for name in (PROVIDER, DENY):
        require(not image.run("patchelf", "--print-rpath", out / name).strip(), "unexpected module search path")
        libraries = set(image.run("patchelf", "--print-needed", out / name).splitlines())
        require(libraries == (NEEDED if name == PROVIDER else set()),
                f"unexpected module dependencies: {sorted(libraries)}")
    module = (out / PROVIDER).read_bytes()
    require(product in module and not any(marker in module for marker in unused),
            "unexpected login provider test identity")
    symbols = image.run("nm", "-D", "--defined-only", out / PROVIDER)
    visible = {line.split()[-1] for line in symbols.splitlines()}
    require(visible == {"pam_sm_authenticate", "pam_sm_acct_mgmt", "pam_sm_setcred"},
            f"unexpected provider exports: {sorted(visible)}")
    print("PASS pinned libraries, two isolated login clients and a three-entry-point provider")


def fixture(tools, variant, *, paired=False, brush=False):
    require(variant in ("normal", "deny"), "bad login fixture")
    verify_tools(tools, paired=paired, brush=brush)

    def install(root, args):
        require(args.workstation and args.access_audit and args.system_project and
                args.kernshuffle and not args.serial and args.setup == ROOT / "build/workstation-setup",
                "expected the isolated graphical System guest and stock outer setup")
        config = root / FOLDER
        config.mkdir()
        (config / "nx-login").write_text(CONFIG + (BLOCK if variant == "deny" else ""))
        (config / "other").write_text(OTHER)
        for path in config.iterdir():
            path.chmod(0o444)
        target = root / RUNTIME
        target.mkdir(parents=True, exist_ok=True)
        for name in (PROVIDER, DENY):
            shutil.copyfile(tools / name, target / name)
            (target / name).chmod(0o555)
        return tools / (PROGRAM+"-"+variant)

    return install


def main():
    if not os.getuid() or not os.geteuid():
        raise ValueError("use an ordinary user for the login test")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("compile", "normal", "deny"))
    parser.add_argument("tools", type=Path)
    opt = parser.parse_args(sys.argv[1:3])
    if opt.operation == "compile":
        require(len(sys.argv) == 3, "compile expects only its output directory")
        build(opt.tools)
        return
    del sys.argv[1:3]
    console_install.main(installed_setup=fixture(opt.tools, opt.operation))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"login test: {error}")
