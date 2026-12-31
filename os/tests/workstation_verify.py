#!/usr/bin/env python3
"""Build a verification-only service for an offline disposable Workstation.

The setup client, simulator and policy are unchanged. Only the installed
test graph has the extra ninit service and its dedicated PAM directory.
"""
from pathlib import Path
import argparse
import dataclasses
import os
import shutil
import stat
import subprocess as sp
import sys
import tempfile

import workstation_login as auth
from workstation_login import ROOT, SOURCE, require, image
import access_policy
import console_install
import workstation_system

VERIFIER = "doas-rs-verify"
SERVER = "nx-verify-service"
PROVIDER = "pam_nixith_verify.so"
CHANGE = "pam_nixith_stamp.so"
CHANGES = {"account-change": "-DNX_STAMP_ACCOUNT", "policy-change": "-DNX_STAMP_PLAN"}
VARIANTS = ("normal", "deny", *CHANGES)
PAIRED = "libnx_policy.so"
PAIRED_SHA = "f5a9f1da52f423d4cfd731a24b2d430e96045d14188cbf844d153fdef170f827"
CONFIG = "etc/nixith/pam-verify"
RUNTIME = "lib/verify-lib"
TOOLS = {VERIFIER, SERVER, PROVIDER, auth.DENY, PAIRED}
BASE = ROOT / "configs/console/next-r13.nith"
BRUSH_BASE = ROOT / "configs/console/next-r19.nith"
STOCK_PROFILE = "fd8fcca659cc4985cb3dcfe6e092898d022e47eff4b230c2f1eefd94186322a3"
STOCK_REV = "34ecd2e9c47cb32817e46672eb53f728554bdbde"
STOCK_NITH_REV = "2f9adb48512d29f53943431e7fb2e1703c68b55b"
STOCK_SHA = "08acfc3f1fdce163b86c6618778fac4db89b885c1f57f0e604bc18f077cb7db6"
SOURCES = {
    "libc.so.6": auth.GLIBC / "libc.so.6",
    auth.LOADER: auth.GLIBC / auth.LOADER,
    "libpthread.so.0": auth.GLIBC / "libpthread.so.0",
    "libpam.so.0": auth.LIBPAM,
    "libsodium.so.26": auth.SODIUM / "libsodium.so.26",
    "libgcc_s.so.1": auth.GCC / "libgcc_s.so.1",
    "libaudit.so.1": Path("/nix/store/b253wy7sgbblarhmxi37ndcv7vplharn-audit-4.2.1-lib/lib/libaudit.so.1"),
    "libcap-ng.so.0": Path("/nix/store/7m9w9ky019p9sbcbxjgygnx3n8rif52q-libcap-ng-0.9.6/lib/libcap-ng.so.0"),
    PAIRED: ROOT / "build" / PAIRED,
    auth.DENY: auth.REJECT,
}


def verify_pins():
    auth.pins()
    require(image.sha(SOURCES[PAIRED]) == PAIRED_SHA, "unexpected Rust/Rattle comparison library")


def stock_client(out, *, profile):
    """Keep the original verification experiment pinned across System releases."""
    pinned_client(out, revision=STOCK_REV, digest=STOCK_PROFILE if profile else STOCK_SHA,
                  release="r14", profile=profile)


def pinned_language(work, rust, *, revision):
    # A new language field changes the simulator even when access/ is
    # untouched. Recover the reviewed companion sources in the same private
    # staging directory. Never replace the current parser or host library.
    tree = Path(os.environ.get("NINIT_TREE", ROOT / "../ninit-next"))
    sources = work / "nith"
    sources.mkdir()
    raw = sp.check_output(["git", "archive", "--format=tar", revision, "--", "src", "ninit"],
                          cwd=tree, timeout=30)
    sp.run(["tar", "-xf", "-"], cwd=sources, input=raw, check=True, timeout=30)
    sp.run([*rust, "--remap-path-prefix", f"{sources}={ROOT}/../ninit-next",
            "--crate-name", "nith_lang", "--crate-type", "rlib", sources / "src/language.rs",
            "-o", "libnith_lang.rlib"], cwd=work, check=True, timeout=120)


def pinned_client(out, *, revision, digest, release, profile=False, language=STOCK_NITH_REV):
    root = out.parent.resolve(strict=True)
    require(not os.path.lexists(out) and not any(root.is_relative_to(p)
            for p in ("/dev", "/sys", "/proc", "/nix")), "use a new private simulator path")
    if profile:
        current = ROOT / "build/console-nixith"
        files = ("system", "console_install", "configs/console/etc", "network/ipv4.rs")
        flags = ("--crate-name", "nixith", "--cfg", "user_profile", "--cfg", "installed", "system/main.rs")
    else:
        current = access_policy.SYSTEM_CLIENT
        files = ("access", "configs/console/next-personal.nith")
        flags = ("--cfg", "access_system_audit", "--crate-name", "doas_rs",
                 "--extern", "nith_lang=libnith_lang.rlib", "access/main.rs")
    with tempfile.TemporaryDirectory(dir=root, prefix=".verify-stock-") as tmp:
        work = Path(tmp)
        stage = work / current.name
        if not current.is_symlink() and current.is_file() and image.sha(current) == digest:
            shutil.copyfile(current, stage)
        else:
            # Do not modify the working tree or replace the current client.
            raw = sp.check_output(["git", "archive", "--format=tar", revision, "--",
                                   *files], cwd=ROOT, timeout=30)
            sp.run(["tar", "-xf", "-"], cwd=work, input=raw, check=True, timeout=30)
            rust = [os.environ.get("RUSTC", "rustc"), "--edition", "2021", "-O", "-C", "strip=symbols",
                    "-Dwarnings"]
            if not profile:
                pinned_language(work, rust, revision=language)
            sp.run([*rust, *flags, "-o", stage], cwd=work, check=True, timeout=120)
        require(image.sha(stage) == digest, f"expected the reviewed System {release} {current.name}")
        stage.chmod(0o500)
        os.link(stage, out)
    print("PASS exact System", release, current.name)


def compile_tools(out, *, paired=False, brush=False):
    require(not brush or paired, "unpaired Brush verifier")
    verify_pins()
    root = out.parent.resolve(strict=True)
    require(not os.path.lexists(out) and not any(root.is_relative_to(p)
            for p in ("/dev", "/sys", "/proc", "/nix")), "use a new private build directory")
    rust, cc, entry = auth.compilers()
    if paired:
        rust.extend(("--cfg", "nx_pair_test"))
    cc.append("-DNX_SESSION_VERIFY")
    with tempfile.TemporaryDirectory(dir=root, prefix=".verify-build-") as tmp:
        work = Path(tmp)
        stage = work / "tools"
        stage.mkdir(mode=0o700)
        flags = ["--cfg", "nx_session_verify"]
        if brush:
            flags.extend(("--cfg", "brush_shell"))
        obj = auth.build_provider(work, stage, rust, cc, entry, PROVIDER, flags=flags)
        peer = work / "peer.o"
        image.run(*cc, "-DNX_TEST_ACTION", "-DNX_TEST_SERVICE", "-c",
                  ROOT / "tests/access/peer.c", "-o", peer)
        common = [*rust, "--extern", f"nith_access={ROOT}/build/libnith_access.rlib"]
        image.run(*common, "--crate-name", "nx_verify_service", "-L", f"native={ROOT}/build",
                  "--cfg", "access_console_lab", "--cfg", "access_pam_lab", "--cfg", "access_paired",
                  "--cfg", "access_service", "-C", f"link-arg={obj}", "-C", f"link-arg={peer}",
                  "-C", "link-arg=-lpam", SOURCE / "session.rs", "-o", stage / SERVER)
        # The terminal receives neither the PAM adapter nor the service helpers.
        local = work / "terminal-peer.o"
        image.run(*cc, "-DNX_TEST_ACTION", "-c", ROOT / "tests/access/peer.c", "-o", local)
        image.run(*common, "--crate-name", "nx_verify_terminal", "--cfg", "access_console_lab",
                  "-C", f"link-arg={local}", SOURCE / "terminal.rs", "-o", stage / VERIFIER)
        # Nothing from the supplied directory will be executed on the host.
        for name in (SERVER, VERIFIER):
            image.run("patchelf", "--set-interpreter", f"/{RUNTIME}/{auth.LOADER}",
                      "--force-rpath", "--set-rpath", f"/{RUNTIME}", stage / name)
        for name in (PAIRED, auth.DENY):
            shutil.copyfile(SOURCES[name], stage / name)
        for item in stage.iterdir():
            if item.name not in (SERVER, VERIFIER):
                image.run("patchelf", "--remove-rpath", item)
            item.chmod(0o400)
            print(image.sha(item), item.name)
        verify_tools(stage, paired=paired, brush=brush)
        stage.rename(out)


def stripped(source, dest):
    shutil.copyfile(source, dest)
    # Use the same ELF normalization for both PAM modules, including
    # a deny module with an empty dynamic search path.
    if source == auth.REJECT or image.run("patchelf", "--print-rpath", dest).strip():
        image.run("patchelf", "--remove-rpath", dest)
    return dest.read_bytes()


def verify_tools(out, *, paired=False, brush=False):
    require(not brush or paired, "unpaired Brush verifier")
    verify_pins()
    product = b"NixithPairTest01" if paired else b"NixithVerifyTest1"
    unused = {b"NixithPairTest01", b"NixithLoginTest1", b"NixithVerifyTest1"} - {product}
    info = out.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0,
            "private verification build directory required")
    require({p.name for p in out.iterdir()} == TOOLS, "unexpected verification build contents")
    for p in out.iterdir():
        info = p.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and stat.S_IMODE(info.st_mode) == 0o400 and 0 < info.st_size < 8 << 20,
                "unexpected verification component")
        rpath = f"/{RUNTIME}" if p.name in (SERVER, VERIFIER) else ""
        require(image.run("patchelf", "--print-rpath", p).strip() == rpath, "unexpected library search path")
        needs = set(image.run("patchelf", "--print-needed", p).splitlines())
        require(needs <= set(SOURCES) - {auth.DENY}, f"unexpected dependencies {needs!r}")
        if p.name in (SERVER, VERIFIER):
            expected = auth.NEEDED | {PAIRED} if p.name == SERVER else auth.NEEDED - {"libpam.so.0"}
            require(needs == expected, f"unexpected {p.name} runtime {needs!r}")
            require(image.run("patchelf", "--print-interpreter", p).strip() == f"/{RUNTIME}/{auth.LOADER}",
                    "unexpected verification loader")
        if p.name == PROVIDER:
            require(needs == auth.NEEDED, "unexpected verification module linkage")
            require((b"/bin/brush" in p.read_bytes()) == brush, "verification module shell mismatch")
            exports = image.run("nm", "-D", "--defined-only", p)
            require({line.split()[-1] for line in exports.splitlines()} ==
                    {"pam_sm_authenticate", "pam_sm_acct_mgmt", "pam_sm_setcred"}, "unexpected PAM exports")
        if p.name in (SERVER, PROVIDER, VERIFIER):
            require(not any(marker in p.read_bytes() for marker in unused), "unexpected verification identity")
        if p.name == VERIFIER:
            data = p.read_bytes()
            require(all(key in data for key in (product, b"/run/nx-verify.sock",
                                                b"doas-rs test password:", b"Request ended. Input discarded."))
                    and not any(key in data for key in (b"/state/password", b"/state/identity",
                                b"/etc/nixith/pam-verify", b"Nixith verification only",
                                b"UNIT_SV_LISTEN_FD", b"pam_start_confdir", b"nx_access_vote")),
                    "unexpected service code in verification terminal")
        if p.name in (SERVER, PROVIDER):
            data = p.read_bytes()
            require(all(marker in data for marker in (product, b"nx-verify", b"Nixith verification only"))
                    and b"NX-PAM-LOGIN " not in data, "wrong verification build")
    with tempfile.TemporaryDirectory() as work:
        for name in (PAIRED, auth.DENY):
            require(stripped(SOURCES[name], Path(work) / name) == (out / name).read_bytes(),
                    "wrong Rattle or denial module")
    print("PASS isolated verifier, pinned Rattle library, PAM service and fixed guest loader")


def change_module(variant):
    """Compile the one negative fixture selected by this profile, with no user input."""
    with tempfile.TemporaryDirectory() as work:
        obj = Path(work) / CHANGE
        _, cc, _ = auth.compilers()
        image.run(*cc, CHANGES[variant], "-shared", "-Wl,-z,defs", "-Wl,--build-id=none",
                  SOURCE / "stamp.c", "-L", auth.PAM / "lib", "-lpam", "-o", obj)
        image.run("patchelf", "--remove-rpath", obj)
        exports = image.run("nm", "-D", "--defined-only", obj)
        require([line.split()[-1] for line in exports.splitlines()] == ["pam_sm_acct_mgmt"],
                "unexpected account fixture exports")
        needs = set(image.run("patchelf", "--print-needed", obj).splitlines())
        require(needs == {"libpam.so.0", "libc.so.6"}, f"unexpected account fixture runtime {needs}")
        return obj.read_bytes()


def policy(variant):
    require(variant in VARIANTS, "bad verification variant")
    unit = f"auth requisite /{RUNTIME}/{PROVIDER}\n"
    if variant in CHANGES:
        unit += f"account requisite /{RUNTIME}/{CHANGE}\n"
    unit += f"account requisite /{RUNTIME}/{PROVIDER}\n"
    if variant == "deny":
        unit += f"account required /{RUNTIME}/{auth.DENY}\n"
    return {"nx-verify": unit, "other": auth.OTHER.replace(auth.RUNTIME, RUNTIME)}


def project(original, compiler, ninit):
    # A test-local graph, assembled only after validating the exact stock
    # source. No custom service commands are read from the test user's files.
    graph = original.sources["workstation.nith"]
    require(graph == (workstation_system.BASE / "workstation.nith").read_bytes(),
            "unexpected service template")
    requires = b"requires = [logout, session]"
    require(graph.count(requires) == graph.count(b"target boot {") == 1, "unexpected graph")
    graph = graph.replace(requires, b"requires = [logout, session, nx-verify]")
    graph = graph.replace(b"target boot {", (SOURCE / "verify.nith").read_bytes()+b"\ntarget boot {")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "console.nith").write_bytes(graph)
        image.run(compiler, "compile", path / "console.nith", path / "units")
        image.run(ninit, "--check", path / "units")
        units = {name: (path / "units" / name).read_bytes() for name in ("plan", "dispatch")}
    return dataclasses.replace(original, sources={**original.sources, "workstation.nith": graph}, units=units)


def fixture(tools, variant, *, paired=False, brush=False):
    require(not brush or paired, "Brush login is limited to the paired fixture")
    verify_tools(tools, paired=paired, brush=brush)
    require(not paired or variant in ("normal", "deny"), "unsupported paired verifier policy")

    def install(root, args):
        if brush:
            require(args.shell == "brush" and args.client == ROOT / "build/console-nixith-brush",
                    "expected the reviewed Brush Workstation client")
        require(args.workstation and args.access_audit and args.system_profile is not None
                and args.system_profile.resolve() == (BRUSH_BASE if brush else BASE)
                and args.kernshuffle and not args.serial and args.setup == ROOT / "build/workstation-setup",
                "requires the isolated System test profile")
        args.system_project = project(args.system_project, args.nith, args.ninit)
        config = root / CONFIG
        config.mkdir()
        for name, body in policy(variant).items():
            (config / name).write_text(body)
            (config / name).chmod(0o444)
        target = root / RUNTIME
        target.mkdir(parents=True)
        for name, src in SOURCES.items():
            if name in TOOLS:
                shutil.copyfile(tools / name, target / name)
            else:
                stripped(src, target / name)
            (target / name).chmod(0o555)
        if variant in CHANGES:
            (target / CHANGE).write_bytes(change_module(variant))
            (target / CHANGE).chmod(0o555)
        shutil.copyfile(tools / PROVIDER, target / PROVIDER)
        (target / PROVIDER).chmod(0o555)
        server = root / "libexec/nixith" / SERVER
        server.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tools / SERVER, server)
        server.chmod(0o700)
        shutil.copyfile(tools / VERIFIER, root / "bin" / VERIFIER)
        (root / "bin" / VERIFIER).chmod(0o755)
        return args.setup
    return install


def main():
    if not os.getuid() or not os.geteuid():
        raise ValueError("use an ordinary user for the verification test")
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("operation", choices=("compile", "simulator", "profile", *VARIANTS))
    parser.add_argument("tools", type=Path)
    opt = parser.parse_args(sys.argv[1:3])
    if opt.operation in ("simulator", "profile"):
        require(len(sys.argv) == 3, "stock client expects only its output path")
        stock_client(opt.tools, profile=opt.operation == "profile")
        return
    if opt.operation == "compile":
        require(len(sys.argv) == 3, "compile expects only its output directory")
        compile_tools(opt.tools)
        return
    pinned = opt.tools.parent / "doas-rs-system"
    if pinned.exists():
        access_policy.SYSTEM_CLIENT = pinned
    require(image.sha(access_policy.SYSTEM_CLIENT) == STOCK_SHA, "expected the System r14 simulator")
    profile = opt.tools.parent / "console-nixith"
    if not profile.exists():
        profile = ROOT / "build/console-nixith"
    require(image.sha(profile) == STOCK_PROFILE, "expected the System r14 profile client")
    del sys.argv[1:3]
    sys.argv.extend(("--client", str(profile)))
    console_install.main(installed_setup=fixture(opt.tools, opt.operation))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"session verification test: {error}")
