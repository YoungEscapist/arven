#!/usr/bin/env python3
"""Compare the binaries in both Workstation initramfs layers to the developer build.

Never execute a file from the medium. Archive paths are only dictionary keys.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import mmap
import os
from pathlib import Path
import shutil
import stat
import subprocess as sp
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import console_iso as iso
import image
import vm_diff
import installer_profile
import workstation_uutils
import workstation_system
import access_policy

POLICY = b"etc/nixith/access.plan"
CHECKER = b"libexec/nixith/access-rattle"
ESP = b"etc/nixith/esp.img"
STAMP = b"etc/nixith/nit.sha256"
COMMANDS = b"etc/nixith/coreutils"
# The pinned terminal archive starts with a package cpio. Layer 2 supplies
# the executable used for early boot and the recovery shell.
BASE_SHELL = {b"bin/sh", b"bin/busybox"}
BUSYBOX_DIGEST = "f8155068994d1fd504e8bbdaa7fd4ad5eacc2b69fb52dd5ba5b2a3d8100214eb"
BRUSH_LIB = b"lib/brush"
DENY = {b"bin/sudo", b"bin/su", b"bin/verdict-probe", b"bin/login-probe",
        b"bin/doas-rs-test", b"bin/console-local", b"bin/run-user", b"bin/check-access", b"etc/nixith/ask", b"etc/nixith/console-input",
        b"etc/nixith/interrupt-action", b"etc/nixith/revision-action", b"etc/nixith/alternate",
        b"etc/nixith/update-action", b"etc/nixith/.access.next", b"fixed/ask", b"fixed/access.plan",
        b"root/first", b"root/second", b"root/volume", b"fixed/volume", b"fixed/crypto-drivers",
        b"lib/auth/libnx_policy.so", b"lib/clock/libnx_policy.so", b"bin/measure-rules",
        b"bin/measure-auth", b"bin/measure-action", b"bin/access-menu", b"etc/nixith/timing-input", b"root/paired-token", b"root/paired-record", b"root/samples",
        b"libexec/nixith/identity", b"libexec/nixith/unix_chkpwd", b"etc/shadow",
        b"etc/sudoers", b"etc/sudoers-rs"}
LIMIT = 768 << 20


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(block):
    return hashlib.sha256(block).hexdigest()


def installer_ramfs(media, digest):
    offset = 0
    for _ in range(128):
        pos = media.find(b"INITRD\0", offset)
        if pos < 0:
            break
        offset = pos + 7
        try:
            item = tarfile.TarInfo.frombuf(media[pos:pos + 512], "ascii", "strict")
        except (tarfile.HeaderError, UnicodeError):
            continue
        if not item.isreg() or item.name != "INITRD" or not 0 < item.size <= 96 << 20:
            continue
        blob = media[pos + 512:pos + 512 + item.size]
        if len(blob) == item.size and sha(blob) == digest:
            return blob
    raise ValueError("checked installer initramfs missing from GRUB memdisk")


@contextmanager
def decompress(blob):
    with tempfile.TemporaryFile() as source, tempfile.TemporaryFile() as output:
        source.write(blob)
        source.seek(0)
        with sp.Popen(["zstd", "-qd", "-M64MB", "-c"], stdin=source, stdout=sp.PIPE) as unpack:
            try:
                while data := unpack.stdout.read(1 << 20):
                    require(output.tell() + len(data) <= LIMIT, "oversize initramfs")
                    output.write(data)
                require(unpack.wait() == 0 and output.tell() > 0, "could not decompress initramfs")
            finally:
                if unpack.poll() is None:
                    unpack.kill()
        output.flush()
        with mmap.mmap(output.fileno(), 0, access=mmap.ACCESS_READ) as data:
            yield data


def inventory(data, *, base_only=()):
    for marker in (b"nx-identity\0", b"NX-UNIT unavailable", b"NX-IDENTITY-ENTERED", b"/run/nx-verdict",
                   b"NX-SERVICE-COST ", b"NX-PAIRED 544 ok pid=", b"nx_access_vote\0",
                   b"NX-TIMING ", b"NX-COST ", b"NX-ACTION-COST ", b"/run/nx-timed-action",
                   b"/run/access-screen", b"nixith.access-console=1", b"NX-SERVICE ready pid=", b"nx-verifier\0"):
        require(data.find(marker) == -1, f"authentication lab content in initramfs: {marker!r}")
    return layer_files(data, base_only=base_only)


def layer_files(data, *, base_only=()):
    """Read the layer inventory with the regular permission and file checks."""
    files = {}
    offset = 0
    layers = 0
    while offset < len(data):
        layers += 1
        require(layers <= 32, "unexpected initramfs layer count")
        for name, mode, start, end in vm_diff.records(data, offset):
            if name is None:
                offset = end
                break
            require(not (mode & 0o6000) and name not in DENY and
                    not name.startswith((b"etc/pam.d/", b"lib/auth/")),
                    f"authentication fixture or set-ID file in layer {layers}: {name!r}")
            require(name not in base_only or (layers == 2 and name not in files),
                    f"base initramfs entry replaced in layer {layers}: {name!r}")
            files[name] = (mode, start, end)
    require(offset == len(data), "trailing initramfs data")
    return files


def content(data, files, name, mode):
    actual, start, end = files.get(name, (0, 0, 0))
    require(actual == mode, f"missing or incorrect mode: {name!r} {actual:o}")
    return data[start:end]


def release_paths(blob):
    """Check every layer, including entries superseded by a later cpio."""
    for marker in (b"/home/" + os.fsencode(Path.home().name) + b"/", b"/mnt/data/",
                   b"/root/.cargo/", os.fsencode(str(ROOT)) + b"/"):
        require(blob.find(marker) == -1, "developer build path in a release initramfs")


def release_login(blob, files):
    """The normal installer and system must never carry either PAM experiment."""
    require(not any(name.startswith((b"etc/nixith/pam-login", b"etc/nixith/pam-verify", b"lib/verify-lib/"))
                    or name in (b"bin/doas-rs-verify", b"libexec/nixith/nx-verify-service")
                    or name.rsplit(b"/", 1)[-1] in (b"pam_nixith_login.so", b"pam_nixith_verify.so",
                                                     b"pam_nixith_stamp.so", b"pam_deny.so", b"libpam.so.0",
                                                     b"libnx_policy.so")
                    for name in files), "unexpected test PAM login in release")
    for marker in (b"NX-PAM-LOGIN ", b"NixithLoginTest1", b"/etc/nixith/pam-login",
                   b"NixithVerifyTest1", b"NixithPairTest01", b"/run/nx-verify.sock", b"/etc/nixith/pam-verify"):
        require(blob.find(marker) == -1, "test login marker in release")


def runtime_digest(work, source, runtime):
    # This is a local compiler output. Repeat only the deterministic ELF edits.
    candidate = work / "program"
    shutil.copyfile(source, candidate)
    image.run("patchelf", "--set-interpreter", f"/lib/{runtime}/ld-linux-x86-64.so.2",
              "--force-rpath", "--set-rpath", f"/lib/{runtime}", candidate)
    return image.sha(candidate)


def check_init(blob, files):
    init = content(blob, files, b"init", stat.S_IFREG | 0o755)
    require(init == (ROOT / "boot/console-install/init").read_bytes(),
            "unexpected init program")
    required = (b'test "$$" = 1 || exit 1', b"busybox chmod 0755 /", b"exec /bin/ninit /bin/final")
    lines = init.splitlines()
    require(all(lines.count(step) == 1 for step in required)
            and [line for line in lines if line in required] == list(required),
            "root permission initialization must precede ninit")


def check_project(inner, files, project):
    source_dir = b"etc/nixith/system/"
    unit_dir = b"etc/nixith/console-units/"
    rune = {("system.rune" if name == "next.nith" else name): data
            for name, data in project.sources.items()}
    for stem, mapping in ((source_dir, project.sources), (unit_dir, project.units), (b"etc/arven/", rune)):
        expected = {stem + name.encode(): data for name, data in mapping.items()}
        actual = {name for name, (mode, _, _) in files.items() if name.startswith(stem) and not stat.S_ISDIR(mode)}
        require(actual == expected.keys(), f"unexpected project contents at {stem!r}")
        for path, data in expected.items():
            require(content(inner, files, path, stat.S_IFREG | 0o644) == data, f"changed file {path!r}")
    require(content(inner, files, b"etc/nixith/console.nith", stat.S_IFREG | 0o644)
            == project.sources["workstation.nith"], "different Nith service source")
    default = b"etc/nixith/personal.default"
    if project.personal is not None:
        require(content(inner, files, default, stat.S_IFREG | 0o644) == (project.personal + "\n").encode(),
                "unexpected personal package default")
        prefix = b"etc/nixith/first-extras/"
        catalog = os.environ.get("NIXITH_SYSTEM_R12") == "1" or prefix + b"255.nith" in files
        masks = installer_profile.ALL_MASKS if catalog else installer_profile.MASKS
        expected = {prefix + f"{mask}.nith".encode() for mask in masks}
        require({name for name in files if name.startswith(prefix)} == expected, "wrong draft inventory")
        services = (ROOT / "configs/user/services.nith").read_bytes()
        for mask in masks:
            item = content(inner, files, prefix + f"{mask}.nith".encode(), stat.S_IFREG | 0o444)
            packages, optional = ["hello", "ripgrep"], []
            names = ("jq", "fd", "tree")
            if mask > 7:
                names += ("file", "fzf", "hyperfine", "micro", "which")
            for bit, name in enumerate(names):
                (packages if mask & (1 << bit) else optional).append(name)
            line = 'packages "catalog.lock" "native" [' + ", ".join(packages) + "]"
            if optional:
                line += " optional [" + ", ".join(optional) + "]"
            require(item == line.encode() + b"\n\n" + services, f"wrong first-login draft {mask}")
        print(f"PASS installer package preset and all {len(masks)} read-only first-login drafts")
    else:
        require(default not in files, "package defaults added to a legacy project")
    catalog = "".join(name + "\n" for name in workstation_uutils.catalog(project.tools)).encode("ascii")
    require(content(inner, files, b"etc/nixith/uutils.available", stat.S_IFREG | 0o644) == catalog,
            "wrong Workstation applet catalog")
    print("PASS exact system project sources, ninit dispatch, command catalog and boot graph")


def check_picker(inner, files, font):
    """The display driver takes over from EFI after login, resetting VT glyphs."""
    require(content(inner, files, b"etc/nixith/setup.psf", stat.S_IFREG | 0o644) == font,
            "different VT fonts in installer and system")
    startup = content(inner, files, b"bin/start-console", stat.S_IFREG | 0o755)
    prepare = content(inner, files, b"bin/prepare-user", stat.S_IFREG | 0o755)
    require(b"console_font() {" in startup and b"setfont -C /dev/tty1 /etc/nixith/setup.psf" in startup,
            "missing VT font loader")
    require(0 <= prepare.find(b"/bin/desk-prepare ") < prepare.find(b"\nconsole_font\n"),
            "VT font must be set after preparing the display")
    require(b"arven packages [--list]" in content(inner, files, b"bin/nixith", stat.S_IFREG | 0o755),
            "missing package picker in installed client")
    if os.environ.get("NIXITH_SYSTEM_R16") == "1":
        require(b"arven system doctor [--ru]" in content(inner, files, b"bin/nixith", stat.S_IFREG | 0o755),
                "missing read-only diagnostics in installed client")
    print("PASS local picker and matching Terminus font after display setup")


def exclude_brush(files):
    require(b"bin/brush" not in files and BRUSH_LIB not in files
            and not any(name.startswith(BRUSH_LIB + b"/") for name in files),
            "unexpected Brush executable or runtime")


def check_program(inner, files, workspace, program):
    binary = program.name.encode()
    runtime = b"lib/" + binary
    artifacts = program.artifacts()
    for name, path in artifacts.items():
        program.verified(name, path)
    executable = content(inner, files, b"bin/" + binary, stat.S_IFREG | 0o755)
    require(sha(executable) == runtime_digest(workspace, artifacts[program.name], program.name),
            f"stale {program.label} executable")
    libraries = {
        runtime + b"/" + name.encode(): path
        for name, path in artifacts.items() if name != program.name
    }
    require({name for name in files if name.startswith(runtime + b"/")} == libraries.keys(),
            f"unexpected {program.label} libraries")
    for folder in (b"bin", b"lib", runtime):
        require(stat.S_ISDIR(files.get(folder, (0,))[0]), f"missing runtime directory: {folder!r}")
    for name, source in libraries.items():
        path = name
        if stat.S_ISLNK(files[path][0]):
            target = content(inner, files, path, stat.S_IFLNK | 0o777)
            parts = target.split(b"/")
            require(len(parts) == 3 and parts[0] == b".." and parts[1] not in (b"", b".", b"..")
                    and parts[2] == name.rsplit(b"/", 1)[-1],
                    f"unexpected {program.label} library link: {name!r}")
            directory = b"lib/" + parts[1]
            require(stat.S_ISDIR(files.get(directory, (0,))[0]), f"invalid library directory: {directory!r}")
            path = directory + b"/" + parts[2]
        library = content(inner, files, path, stat.S_IFREG | 0o755)
        require(sha(library) == image.sha(source), f"stale {program.label} library: {name!r}")


def check_fastfetch(inner, files, workspace):
    import workstation_fastfetch

    check_program(inner, files, workspace, workstation_fastfetch.PROGRAM)
    for name in ("config.jsonc", "arven.txt"):
        path = b"etc/xdg/fastfetch/" + name.encode()
        require(content(inner, files, path, stat.S_IFREG | 0o644)
                == (workstation_fastfetch.ASSETS / name).read_bytes(), f"stale Fastfetch asset {name}")
    print("PASS Fastfetch executable, libraries, configuration and Arven logo")


def check_brush(inner, files, workspace, *, live=False):
    import workstation_brush

    check_program(inner, files, workspace, workstation_brush.PROGRAM)
    require(content(inner, files, b"bin/sh", stat.S_IFLNK | 0o777) == b"busybox",
            "system /bin/sh must point to the base BusyBox")
    base = content(inner, files, b"bin/busybox", stat.S_IFREG | (0o755 if live else 0o555))
    require(sha(base) == BUSYBOX_DIGEST, "wrong BusyBox in the base initramfs")
    if live:
        for name in ("arven-live", "guide"):
            require(content(inner, files, b"bin/" + name.encode(), stat.S_IFREG | 0o755)
                    == (ROOT / "boot/console-install" / name).read_bytes(), f"unexpected live command {name}")
        for name in ("guide.ru", "guide.en", "live.rc", "install.rune"):
            folder = "configs/console" if name == "install.rune" else "boot/console-install"
            require(content(inner, files, b"etc/arven/" + name.encode(), stat.S_IFREG | 0o644)
                    == (ROOT / folder / name).read_bytes(), f"stale live guide or project {name}")
        require(b"bin/console" not in files and b"bin/user-session" not in files,
                "installed login script in live shell")
        require(b"Shortcuts" not in content(inner, files, b"bin/console-setup", stat.S_IFREG | 0o755),
                "unexpected installer UI")
        print("PASS manual installation shell, offline guides, exact Rune project and Brush runtime")
        return
    console = content(inner, files, b"bin/console", stat.S_IFREG | 0o755)
    session = content(inner, files, b"bin/user-session", stat.S_IFREG | 0o755)
    foot = content(inner, files, b"etc/xdg/foot/foot.ini", stat.S_IFREG | 0o644)
    require(all(b"/bin/brush" in item for item in (console, session, foot)),
            "Brush missing from the installed console, user session or foot config")
    require(any(line.strip() == b"exec /bin/sh -i" for line in console.splitlines()),
            "missing BusyBox command for the safe console")
    print("PASS Brush executable and runtime, interactive shell selection and base BusyBox")


def check(args):
    manual = args.system_profile is not None and args.system_profile.suffix == ".rune"
    picker = any(os.environ.get(key) == "1" for key in ("NIXITH_SYSTEM_R11", "NIXITH_SYSTEM_R12"))
    chosen = None
    project = None
    if args.system_profile:
        project = workstation_system.compile_project(args.system_profile, ROOT / "build/nith-host",
                                                     args.ninit, args.engine)
        chosen = project.tools
        applets = workstation_uutils.selected(chosen) if chosen else ()
    elif args.uutils_profile:
        chosen = workstation_uutils.compile_profile(ROOT / "build/nith-host", args.uutils_profile)
        applets = workstation_uutils.selected(chosen)
    else:
        applets = workstation_uutils.EXPANDED_COMMANDS if args.uutils_extra else workstation_uutils.COMMANDS
    declared = project.shell if project else None
    requested = args.shell if args.shell != "auto" else None
    require(not (declared and requested and requested != declared), "unexpected system.setup.shell")
    default = "brush" if args.shell == "auto" or os.environ.get("NIXITH_SYSTEM_R18") == "1" else "busybox"
    brush = (declared or requested or default) == "brush"
    extended_setup = args.uutils_extra or chosen is not None or project is not None
    with ExitStack() as stack:
        disk, details = iso.read_image(args.directory, stack, iso.WORKSTATION, complete=True)
        meta = json.loads((args.directory / "BUILD.json").read_bytes())["workstation"]
        workspace = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="access-elf-")))
        with mmap.mmap(disk, 0, access=mmap.ACCESS_READ) as media:
            blob = installer_ramfs(media, meta["sha256"]["initrd"])
        with decompress(blob) as outer:
            files = inventory(outer)
            release_login(outer, files)
            require(content(outer, files, b"bin/arven-install", stat.S_IFLNK | 0o777) == b"console-setup",
                    "missing Arven installer")
            if manual:
                release_paths(outer)
                require(brush and b"etc/arven/system.rune" not in files, "installed project in manual shell")
                check_brush(outer, files, workspace, live=True)
                check_fastfetch(outer, files, workspace)
            else:
                require(not any(name.startswith(b"etc/arven/") for name in files), "system project leaked")
                exclude_brush(files)
            if picker:
                import installer_font
                font = installer_font.stage(workspace).read_bytes()
                require(content(outer, files, b"etc/nixith/setup.psf", stat.S_IFREG | 0o644) == font,
                        "unexpected installer font")
            if args.access_audit:
                check_init(outer, files)
            require(b"bin/doas-rs" not in files and POLICY not in files and CHECKER not in files,
                    "unexpected installer policy or checker")
            require(b"etc/nixith/personal.default" not in files
                    and not any(name.startswith(b"etc/nixith/first-extras/") for name in files),
                    "installed package variants leaked into the installer")
            require(not any(name.startswith(b"etc/nixith/system/") for name in files), "project leaked to installer")
            if project:
                require(content(outer, files, b"etc/nixith/install.defaults", stat.S_IFREG | 0o644)
                        == project.defaults, "unexpected Nith setup defaults")
                require((b"etc/nixith/uutils" in files) == bool(applets), "uutils TUI availability differs")
            else:
                require(b"etc/nixith/install.defaults" not in files, "unexpected defaults in old installer")
            actual = content(outer, files, b"bin/ninit", stat.S_IFREG | 0o755)
            require(sha(actual) == runtime_digest(workspace, args.ninit, "nixith"), "stale installer ninit")
            if extended_setup or brush:
                tool = "arven-manual" if manual else "workstation-setup"
                setup = runtime_digest(workspace, args.tools / tool, "setup-lib")
                require(sha(content(outer, files, b"bin/console-setup", stat.S_IFREG | 0o755)) == setup,
                        "unexpected installer setup")
            esp = content(outer, files, ESP, stat.S_IFREG | 0o644)
            require(sha(esp) == details["esp"]["sha256"], "wrong installed ESP template")
            position = details["kernshuffle"]["initrd_offset"]
            size = details["kernshuffle"]["initrd_bytes"]
            blob = esp[position:position + size]
            require(len(blob) == size and sha(blob) == details["system_template"]["initrd"],
                    "wrong installed initramfs")
            del esp
        print("PASS installer ninit, clean modes and exact EFI template")
        with decompress(blob) as inner:
            files = inventory(inner, base_only=BASE_SHELL if brush else ())
            release_login(inner, files)
            if manual:
                release_paths(inner)
                check_fastfetch(inner, files, workspace)
            for name, target in ((b"arven", b"nixith"), (b"rune", b"nith"), (b"arv", b"nit")):
                require(content(inner, files, b"bin/" + name, stat.S_IFLNK | 0o777) == target,
                        "unexpected program destination")
            require(not {b"bin/arven-install", b"bin/arven-live", b"bin/guide"}.intersection(files),
                    "installation shell leaked into the installed system")
            require(content(inner, files, b"etc/os-release", stat.S_IFREG | 0o644) ==
                    (ROOT / "configs/console/etc/os-release").read_bytes(), "wrong distribution identity")
            print("PASS Arven release metadata, aliases and installer boundary")
            if brush:
                check_brush(inner, files, workspace)
            else:
                exclude_brush(files)
            if picker:
                check_picker(inner, files, font)
            if args.access_audit:
                check_init(inner, files)
            require(b"etc/nixith/install.defaults" not in files, "installer preferences in installed system")
            if project:
                check_project(inner, files, project)
            client = "console-nixith-brush" if brush else "console-nixith"
            programs = [
                ("ninit", args.ninit, "installed"), ("nith", args.tools / "nith-host", "installed"),
                ("nixith", args.tools / client, "installed"), ("nit", args.nit, "nixith"),
            ]
            simulator = project is None or (project.access and project.access.provider == "doas-rs")
            audited = bool(simulator and args.access_audit)
            require((CHECKER in files) == audited, "unexpected access audit deployment")
            if audited:
                checker = content(inner, files, CHECKER, stat.S_IFREG | 0o755)
                require(sha(checker) == runtime_digest(workspace, args.engine, "access"),
                        "unexpected Rattle audit binary")
                print("PASS access-rattle", sha(checker))
            if simulator:
                client = "doas-rs-system" if audited else "doas-rs"
                programs.append(("doas-rs", args.tools / client, "access"))
            else:
                require(b"bin/doas-rs" not in files and POLICY not in files, "simulator present when disabled")
            for name, source, runtime in programs:
                actual = content(inner, files, ("bin/" + name).encode(), stat.S_IFREG | 0o755)
                require(sha(actual) == runtime_digest(workspace, source, runtime), f"stale {name}")
                if name == "doas-rs":
                    require((b"audit-self" in actual) == audited, "unexpected audit client")
                    show_changes = os.environ.get("NIXITH_SYSTEM_R15") == "1"
                    if (show_changes or os.environ.get("NIXITH_SYSTEM_R14") == "1") and audited:
                        for marker in (b"audit-self --compare", b"audit-self --between-nith",
                                       b"engine-mismatches=", b"policy-changed="):
                            require(marker in actual, "missing paired audit support")
                    if show_changes and audited:
                        for marker in (b"audit-self --changes --compare", b"audit-self --changes --between-nith",
                                       b"Changed requests  listed=", b"other-denials="):
                            require(marker in actual, "missing explicit audit details")
                    require(b"run-self" not in actual and b"verify-self" not in actual,
                            "unexpected PAM test client")
                if name == "nit":
                    expected = f"{sha(actual)}  /bin/nit\n".encode()
                    require(content(inner, files, STAMP, stat.S_IFREG | 0o444) == expected, "wrong nit label")
                    require(b"Profile sync failed" in actual and b"source-image" not in actual,
                            "unexpected package client")
                print("PASS", name, sha(actual))
            if extended_setup or brush:
                if brush and not manual:
                    setup = runtime_digest(workspace, args.tools / "workstation-setup-brush", "setup-lib")
                actual = content(inner, files, b"bin/console-setup", stat.S_IFREG | 0o755)
                require(sha(actual) == setup, "stale bin/console-setup")
                print("PASS bin/console-setup", setup)
            if extended_setup:
                programs = [
                    ("bin/net", runtime_digest(workspace, args.tools / "workstation-net", "installed")),
                    ("bin/iwc", runtime_digest(workspace, args.tools / "workstation-iwc", "compositor")),
                ]
                if applets:
                    coreutils = Path(os.environ.get("UUTILS_COREUTILS", workstation_uutils.BINARY))
                    require(image.sha(coreutils) == workstation_uutils.DIGEST, "wrong local coreutils")
                    programs.append(("libexec/uutils/coreutils", runtime_digest(workspace, coreutils, "uutils")))
                for name, digest in programs:
                    actual = content(inner, files, name.encode(), stat.S_IFREG | 0o755)
                    require(sha(actual) == digest, f"stale {name}")
                    print("PASS", name, digest)
            if simulator:
                plan = sp.check_output([ROOT / "build/nith-host", "access", args.system_profile or args.profile])
                require(content(inner, files, POLICY, stat.S_IFREG | 0o444) == plan, "unexpected policy")
            if chosen is not None:
                for suffix, data in (("plan", chosen), ("nith", workstation_uutils.document(applets))):
                    name = f"etc/nixith/uutils.{suffix}".encode()
                    require(content(inner, files, name, stat.S_IFREG | 0o644) == data, "wrong Nith command selection")
            if applets:
                expected = ("uutils 0.13.0\n" + " ".join(applets) + "\n").encode()
                require(content(inner, files, COMMANDS, stat.S_IFREG | 0o644) == expected, "command list mismatch")
            else:
                require(COMMANDS not in files, "unexpected manifest for an empty selection")
            links = {f"libexec/uutils/{name}".encode() for name in applets}
            if applets:
                links.add(b"libexec/uutils/coreutils")
            require({key for key in files if key.startswith(b"libexec/uutils/")} == links,
                    "unexpected applet directory")
            for name in applets:
                path = ("libexec/uutils/" + name).encode()
                require(content(inner, files, path, stat.S_IFLNK | 0o777) == b"coreutils", f"wrong applet {name}")
            print(f"PASS system policy, {len(applets)} uutils links, no test unit, PAM fixture or set-ID files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--uutils-extra", action="store_true", help="require all 54 interactive commands")
    choice.add_argument("--uutils-profile", type=Path, help="verify the exact Nith selection in the image")
    choice.add_argument("--system-profile", type=Path, help="verify the full Nith system project and TUI defaults")
    parser.add_argument("--access-audit", action="store_true")
    parser.add_argument("--shell", choices=("brush", "busybox", "auto"),
                        help="verify the interactive shell selected for the installed system")
    parser.add_argument("--engine", type=Path, default=access_policy.ORACLE)
    parser.add_argument("--tools", type=Path, default=ROOT / "build",
                        help="trusted build outputs for this release (compared without execution)")
    parser.add_argument("--nit", required=True, type=Path)
    parser.add_argument("--ninit", required=True, type=Path)
    parser.add_argument("--profile", type=Path, default=ROOT / "configs/console/access.nith")
    if not os.getuid() or not os.geteuid():
        parser.error("use an ordinary build account")
    try:
        check(parser.parse_args())
    except (OSError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"workstation access: {error}")
