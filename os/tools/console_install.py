#!/usr/bin/env python3
"""Build a self-contained offline UEFI installer and its installed console."""
import argparse
from contextlib import ExitStack
import hashlib
import mmap
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import zipfile

import console_drivers
import console_efi as console
import diagnostic_input
import image
import installer_profile
import installer_settings
import make_uefi as efi
from personal import Once
import uefi_runtime as vm
import universal_guest as lab


ROOT = console.ROOT
BOOT = ROOT / "boot/console-install"
PROFILE = "c77af29dbdc63de6077fd492e1284c1a11135589163463bddfbebd3dbbd947c6"
ESP_SIZE = 128 << 20


def base(source, stack, *, draft=None, compiler=None, extras=None, workstation=False):
    """Use only the tested terminal archive. Never execute its Python program."""
    info = source.lstat()
    if not 0 < info.st_size <= 256 << 20:
        raise ValueError("unexpected terminal archive size")
    with vm.regular(source, info.st_size) as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != PROFILE:
            raise ValueError("expected the pinned Linux 7.4 terminal profile")
        src.seek(0)
        with zipfile.ZipFile(src) as archive:
            expected = archive.comment
            if not expected.startswith(lab.PROFILES):
                raise ValueError("expected a verified personal package profile")
        src.seek(0)
        meta, (_, fd), (kernel, initrd) = lab.load(src, stack, vm.SYSTEM, expected=expected)
        if extras is not None:
            extras.update(installer_profile.verify(compiler, src, meta, fd, workstation=workstation))
        first = None
        if draft is not None:
            import console_initial
            first = console_initial.verify(draft, compiler, src, meta, fd)
        if (image.sha(kernel) != meta["objects"]["kernel"] or image.sha(image.kernel) != image.sha(kernel)
                or os.fstat(src.fileno()).st_ctime_ns != info.st_ctime_ns
                or not os.path.samestat(info, source.lstat())):
            raise ValueError("kernel mismatch or changed console base")
        return initrd, first


def bundle(root, binary, dest, runtime):
    image.trusted_program(root, binary, dest, runtime=runtime)
    # The loader does not inherit the executable's RPATH for a library
    # declaring its own RUNPATH. Discard build-host search paths in the
    # private copies, including the transitive dependencies of mkfs.
    for lib in sorted((root / "lib" / runtime).iterdir()):
        if image.run("patchelf", "--print-rpath", lib).strip():
            image.run("patchelf", "--remove-rpath", lib)


HOOKS = {
    "start": ("start",),
    "final": ("close", "saved"),
    "prepare-user": ("seat",),
    "console": ("hints", "desktop"),
    "interactive": ("help",),
}


def hooks(text, name, workstation):
    """Require each slot on its own line, exactly once, in lifecycle order."""
    expected = HOOKS.get(name, ())
    markers = [f"@WORKSTATION_{slot.upper()}@\n" for slot in expected]
    if [line for line in text.splitlines(keepends=True) if "@WORKSTATION_" in line] != markers:
        raise ValueError(f"unexpected workstation slots in {name}")
    for slot, marker in zip(expected, markers):
        content = ""
        if workstation:
            content = (ROOT / "boot/workstation/hooks" / slot).read_text()
            if not content.strip() or not content.endswith("\n") or "@WORKSTATION_" in content:
                raise ValueError(f"invalid workstation hook: {slot}")
        text = text.replace(marker, content)
    return text


def script(root, name, dest, serial, *, first=False, workstation=False):
    """Select one fixed terminal for setup, authentication and the user shell."""
    text = (BOOT / name).read_text()
    if name in ("console", "start", "prepare-user"):
        if text.count("@CONSOLE_DEVICE@") != 2:
            raise ValueError(f"unexpected terminal references in {name}")
        text = text.replace("@CONSOLE_DEVICE@", "/dev/ttyS0" if serial else "/dev/tty1")
    if name == "start":
        guard = (BOOT / "serial-guard").read_text() if serial else ""
        if text.count("@SERIAL_GUARD@\n") != 1:
            raise ValueError("missing serial guard slot")
        text = text.replace("@SERIAL_GUARD@\n", guard)
    if name in ("prepare-user", "console"):
        marker = "@FIRST_PROFILE@\n"
        if text.count(marker) != 1:
            raise ValueError("missing first profile slot")
        snippet = ""
        if first and name == "prepare-user":
            snippet = (BOOT / "first-copy").read_text()
        elif first:
            snippet = ('if test "$profile_ready" = yes && test -d /run/first-profile && ! test -f /run/safe-profile; then\n'
                       "    /bin/first-review || echo 'Review stopped. Check arven status and arven recover.'\n"
                       "fi\n")
        text = text.replace(marker, snippet)
    target = root / dest
    target.write_text(hooks(text, name, workstation))
    target.chmod(0o755)


def live_shell(root):
    """Build the offline shell without loading an installed user's startup files."""
    import workstation_brush

    workstation_brush.stage_runtime(root)
    (root / "root").mkdir(mode=0o700)
    (root / "etc/arven").mkdir()
    (root / "etc/passwd").write_text("root:x:0:0:Arven live:/root:/bin/brush\n")
    (root / "etc/group").write_text("root:x:0:\n")
    shutil.copyfile(ROOT / "configs/console/etc/os-release", root / "etc/os-release")
    shutil.copyfile(ROOT / "configs/console/install.rune", root / "etc/arven/install.rune")
    for name in ("arven-live", "guide"):
        console.script(root, BOOT / name, "bin/" + name)
    for name in ("guide.en", "guide.ru", "live.rc"):
        shutil.copyfile(BOOT / name, root / "etc/arven" / name)
    applets = ("awk blkid cat chmod clear cp cut date df du env find free grep head "
               "hexdump hostname id less ls mkdir more mount mv ps readlink reset sed "
               "sha256sum sleep stty sync tail touch tr uname vi whoami")
    for name in applets.split():
        (root / "bin" / name).symlink_to("busybox")


def common(root, role, args):
    for name in ("bin", "etc/nixith", "state"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "state").chmod(0o700)
    (root / "etc/nixith/role").write_text(role + "\n")
    installer_settings.stage(root, role)
    for name, dest in (("init", "init"), ("start", "bin/start-console"), ("final", "bin/final")):
        script(root, name, dest, args.serial, workstation=args.workstation)
    # A test may supply a separate installed login program. The outer
    # installer always runs the ordinary, independent setup binary.
    setup = args.setup
    if role == "system" and getattr(args, "installed_setup", None) is not None:
        setup = args.installed_setup(root, args)
    elif role == "system" and args.shell == "brush" and not args.manual:
        setup = ROOT / "build/workstation-setup-brush"
    bundle(root, setup, "bin/console-setup", "setup-lib")
    if args.workstation:
        import workstation_build
        workstation_build.encrypted(root, kernshuffle=args.kernshuffle is not None)
    if args.manual:
        import workstation_fastfetch
        workstation_fastfetch.stage(root)
    if role == "install":
        if args.manual:
            live_shell(root)
        (root / "bin/arven-install").symlink_to("console-setup")
    target = root / "etc/nixith/console-units"
    if args.system_project:
        args.system_project.install(root, role)
    if role != "system" or not args.system_project:
        services = "installed" if role == "system" else "install"
        if role == "system" and args.workstation:
            services = "workstation"
        config = ROOT / f"configs/console/{services}.nith"
        image.run(args.nith, "compile", config, target)
        shutil.copyfile(config, root / "etc/nixith/console.nith")
    image.run(args.ninit, "--check", target)
    return console_drivers.stage(root, image.modules, status_port=args.workstation)


def system(work, args, init, first):
    root = work / "root"
    common(root, "system", args)
    (root / "etc/hostname").write_text("arven\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost arven\n::1 localhost arven\n")
    (root / "etc/os-release").write_bytes((ROOT / "configs/console/etc/os-release").read_bytes())
    diagnostic_input.stage(root, image.modules)
    for name in ("prepare-user", "user-session", "console", "end-session"):
        script(root, name, "bin/" + name, args.serial, first=True, workstation=args.workstation)
    installer_profile.stage(root, "system", first, extras=args.extras, workstation=args.workstation)
    prefix, sep, _ = (ROOT / "boot/user/interactive").read_bytes().partition(b"commands() {")
    if not sep or b"trap '/bin/off" not in prefix:
        raise ValueError("expected the supervised console logout script")
    guide = hooks((BOOT / "interactive").read_text(), "interactive", args.workstation).encode()
    if args.manual:
        line = b"System     uname -mr"
        if guide.count(line) != 1:
            raise ValueError("unexpected system command list")
        guide = guide.replace(line, b"System     fastfetch   uname -mr")
    if args.serial or args.workstation:
        warning = b"(a preview disk lives only until off)"
        if guide.count(warning) != 1:
            raise ValueError("unexpected console disk instructions")
        guide = guide.replace(warning, b"(off saves a named VM)")
    if args.workstation:
        import workstation_build
        if args.uutils:
            guide += (b'uutils() { /libexec/uutils/coreutils "$@"; }\n'
                      b"echo 'uutils    cat /etc/nixith/coreutils     uutils --list'\n")
        if args.system_project:
            if not args.serial:
                # The installed VT uses the same RU/EN palette and glyphs as the installer.
                import installer_font
                installer_font.stage(root)
            guide += b"echo 'Packages  arven packages   arven plan   arven apply'\n"
            guide += b"echo 'System    arven system    arven system save NAME    arven system plan FILE'\n"
        if args.uutils_plan is not None:
            guide += b"echo 'Rune      rune check /etc/arven/system.rune'\n"
        if args.access is not None:
            import access_policy
            engine = (args.access_engine or access_policy.ORACLE) if args.access_audit else None
            guide += access_policy.stage(root, args.access, audit=engine)
        prefix = workstation_build.add(root, args, guide) + prefix
    import installer_locales
    installer_locales.stage(root)
    (root / "bin/interactive").write_bytes(prefix + guide)
    if args.shell == "brush":
        import workstation_brush
        workstation_brush.stage(root)
    # The pinned base predates deferred user activation. Both boot stages
    # must run the same manager. The base's ninitctl symlink still targets it.
    for name, path in (("ninit", args.ninit), ("nith", args.nith), ("nixith", args.client)):
        image.trusted_program(root, path, "bin/" + name, runtime="installed")
    for name, program in (("arven", "nixith"), ("arv", "nit"), ("rune", "nith")):
        (root / "bin" / name).symlink_to(program)
    if args.access_nit is not None:
        # Keep the original signed catalog and package payloads. Stage only
        # the offline client over the one in the pinned terminal profile.
        import make_home
        make_home.program(args.access_nit, root, False, name="nit")
        client = root / "bin/nit"
        code = client.read_bytes()
        if (not all(m in code for m in (b"NIT_OFFLINE_ROOT", b"Profile sync failed", b"--exact NAME..."))
                or any(m in code for m in (b"source-image", b"source-profile", b"source-verify"))):
            raise ValueError("expected the current offline-profile nit without the source-image lab")
        digest = image.sha(client)
        stamp = root / "etc/nixith/nit.sha256"
        stamp.write_text(f"{digest}  /bin/nit\n")
        stamp.chmod(0o444)
        print(f"Installed offline nit: {digest}", flush=True)
    if b"run as demo on the installed Arven Linux console" not in (root / "bin/nixith").read_bytes():
        raise ValueError("compile the installed edition of the profile client")
    if args.workstation:
        initrd = workstation_build.compress(work, root, init)
    else:
        initrd = console.compress(work, root, prefix=(init,))
    kernel = args.kernshuffle / "bzImage" if args.kernshuffle else None
    hashes = console.build_app(work, initrd, "system", args.grub.absolute(),
                               serial=args.serial, shuffled=kernel)
    print(f"Installed EFI application: {(work / console.APP).stat().st_size} bytes", flush=True)
    esp = efi.fat_partition(work, ESP_SIZE, "ARVEN", hashes[console.APP][:8], (console.APP,))
    marker = console.ID_SLOT.encode("ascii")
    with esp.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        offset = data.find(marker)
        if offset < 0 or data.find(marker, offset + 1) != -1:
            raise ValueError("expected exactly one fixed-width EFI identifier slot")
        if args.kernshuffle:
            # The next relink reuses the exact installed initramfs. Locate it
            # in the uncompressed GRUB memdisk without parsing a guest FS.
            with initrd.open("rb") as stream:
                start = data.find(stream.read(4096))
            size = initrd.stat().st_size
            if start < 0 or hashlib.sha256(data[start:start+size]).hexdigest() != hashes["initrd"]:
                raise ValueError("could not locate the verified installed initrd")
            args.shuffle_meta.update(initrd_offset=start, initrd_bytes=size)
    return esp, offset + len("nixith.id="), hashes


def installer(work, args, init, first):
    installed = work / "system"
    installed.mkdir()
    esp, offset, system_hashes = system(installed, args, init, first)
    root = work / "root"
    inputs = console.minimal(root, args.busybox, args.ninit)
    storage = common(root, "install", args)
    installer_profile.stage(root, "install", first, extras=args.extras, workstation=args.workstation)
    if args.serial:
        (root / "etc/nixith/serial").touch()
    else:
        import installer_font
        installer_font.stage(root)
    if args.uutils:
        (root / "etc/nixith/uutils").touch()
    console.script(root, BOOT / "setup", "bin/setup")
    bundle(root, args.mkfs.resolve(strict=True), "bin/mkfs.ext4", "ext-tools")
    shutil.copyfile(BOOT / "mke2fs.conf", root / "etc/mke2fs.conf")
    template = {"sha256": image.sha(esp), "offset": offset}
    esp.rename(root / "etc/nixith/esp.img")
    (root / "etc/nixith/esp.offset").write_text(str(offset) + "\n")
    print(f"Linux {vm.VERSION}, ninit + {len(inputs)} input and {len(storage)} storage drivers", flush=True)
    if args.workstation:
        import workstation_build
        initrd = workstation_build.compress(work, root)
    else:
        initrd = console.compress(work, root)
    kernel = args.kernshuffle / "bzImage" if args.kernshuffle else None
    hashes = console.build_app(work, initrd, "install", args.grub.absolute(),
                               serial=args.serial, shuffled=kernel)
    if args.kernshuffle and hashes["kernel"] != args.shuffle_meta["kernel"]:
        raise ValueError("KernShuffle kernel changed during image assembly")
    if hashes["kernel"] != system_hashes["kernel"]:
        raise ValueError("mismatched console kernels")
    return hashes, dict(profile=PROFILE, system_template=system_hashes, esp=template)


def main(*, installed_setup=None, paired_brush_setup=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    console.common(parser, plan=True)
    parser.add_argument("--first-profile", action=Once, type=Path, metavar="FILE.nith",
                        help="include one verified personal Nith draft for review after the first login")
    parser.add_argument("--plan", action="store_true", help="check the first profile without making media")
    parser.add_argument("--serial", action="store_true", help="build the QEMU-only ttyS0 edition")
    parser.add_argument("--workstation", action="store_true", help="install the separate workstation edition")
    parser.add_argument("--kernshuffle", type=Path, action=Once, help="local Linux 7.4.0 relink kit")
    parser.add_argument("--uutils", action="store_true", help="include uutils in the workstation shell")
    parser.add_argument("--uutils-extra", action="store_true", help="include uutils plus encoding, checksum and formatting commands")
    parser.add_argument("--uutils-profile", type=Path, action=Once, help="Nith system.uutils for the interactive shell")
    parser.add_argument("--system-profile", type=Path, action=Once, help="Rune services, installation defaults, access and uutils")
    parser.add_argument("--access-profile", type=Path, action=Once, help="Nith system proposal for the simulator")
    parser.add_argument("--access-audit", action="store_true", help="install the unprivileged Rattle checker")
    parser.add_argument("--access-engine", type=Path, action=Once, help="trusted build-time Rattle oracle")
    parser.add_argument("--access-nit", type=Path, action=Once, help="trusted offline-profile nit for Workstation Access")
    parser.add_argument("--net", type=Path, default=ROOT / "build/workstation-net")
    parser.add_argument("--setup", type=Path)
    parser.add_argument("--client", type=Path)
    parser.add_argument("--shell", action=Once, choices=("busybox", "brush"))
    parser.add_argument("--mkfs", type=Path, default=Path(shutil.which("mkfs.ext4") or "/sbin/mkfs.ext4"))
    parser.add_argument("--profile", type=Path, default=ROOT / "build/nixith-terminal-7.4.pyz")
    args = parser.parse_args()
    # No CLI option installs a login callback. Only the paired guest harness
    # supplies the Brush-specific callback and an exact reviewed Nith profile.
    if installed_setup is not None and paired_brush_setup is not None:
        parser.error("choose one installed login harness")
    args.installed_setup = installed_setup if paired_brush_setup is None else paired_brush_setup
    if not os.getuid() or not os.geteuid():
        parser.error("build console media as a normal user")
    os.umask(0o022)
    if args.kernshuffle and not args.workstation:
        parser.error("--kernshuffle needs --workstation")
    if args.system_profile and (not args.workstation or args.access_profile or args.uutils_profile
                                or args.uutils or args.uutils_extra):
        parser.error("--system-profile requires --workstation and replaces access and uutils selections")
    if args.access_audit and not args.system_profile:
        parser.error("--access-audit requires --system-profile")
    if (args.access_nit or args.access_engine) and not (args.access_profile or args.system_profile):
        parser.error("--access-nit and --access-engine require --access-profile or --system-profile")
    if args.access_profile and not args.workstation:
        parser.error("--access-profile requires --workstation")
    args.uutils_plan = None
    if args.uutils_profile:
        if args.uutils or args.uutils_extra or not args.workstation:
            parser.error("--uutils-profile requires --workstation and replaces built-in command sets")
        import workstation_uutils
        args.uutils_plan = workstation_uutils.compile_profile(args.nith, args.uutils_profile)
        args.uutils = bool(workstation_uutils.selected(args.uutils_plan))
    args.uutils |= args.uutils_extra
    if args.uutils and not args.workstation:
        parser.error("--uutils needs --workstation")
    if args.workstation and (args.serial or args.plan):
        parser.error("workstation requires the video edition and a new output directory")
    if args.plan and (args.output is not None or not args.first_profile):
        parser.error("--plan needs --first-profile and no output directory")
    if not args.plan and args.output is None:
        parser.error("choose a new output directory")
    parent = None if args.plan else console.output_dir(args.output)
    args.access = None
    args.system_project = None
    if args.system_profile:
        import access_policy
        import workstation_system
        import workstation_uutils
        project = workstation_system.compile_project(args.system_profile, args.nith, args.ninit,
                                                     args.access_engine or access_policy.ORACLE)
        args.system_project = project
        args.access = project.access
        args.uutils_plan = project.tools
        args.uutils = bool(project.tools and workstation_uutils.selected(project.tools))
    elif args.access_profile:
        import access_policy
        args.access = access_policy.compile_policy(args.access_profile, args.nith,
                                                   args.access_engine or access_policy.ORACLE)
        if args.access.provider == "sudo-rs":
            parser.error("sudo-rs is limited to the separate authentication test VM")
    declared = args.system_project.shell if args.system_project else None
    if declared is not None:
        if args.shell is not None and args.shell != declared:
            parser.error("--shell conflicts with system.setup.shell")
        args.shell = declared
    if paired_brush_setup is not None and (declared != "brush" or not args.access_audit):
        parser.error("paired Brush login requires the declared Workstation shell and audit")
    # Legacy test callbacks and the separate console keep their original shells.
    if args.shell is None:
        args.shell = "brush" if args.workstation and installed_setup is None else "busybox"
    if args.shell == "brush":
        if not args.workstation or installed_setup or args.client or args.setup:
            parser.error("Brush needs the ordinary Workstation installer and matched client")
        args.client = ROOT / "build/console-nixith-brush"
    elif args.client is None:
        args.client = ROOT / "build/console-nixith"
    args.manual = args.system_profile is not None and args.system_profile.suffix == ".rune"
    if args.manual:
        if args.shell != "brush" or installed_setup is not None or paired_brush_setup is not None or args.first_profile:
            parser.error("manual Arven media require Brush and the standard login without a preset file")
        args.setup = ROOT / "build/arven-manual"
    elif args.setup is None:
        args.setup = ROOT / ("build/workstation-setup" if args.workstation else "build/console-setup")
    draft = None
    if args.first_profile:
        import console_initial
        draft = console_initial.read(args.first_profile)
    with ExitStack() as stack:
        args.extras = {}
        init, first = base(args.profile, stack, draft=draft, compiler=args.nith,
                           extras=None if args.plan else args.extras, workstation=args.workstation)
        args.shuffle_meta = None
        if args.kernshuffle:
            # Keep the original kernel and pinned terminal archive check intact.
            # Only replace the kernel and its companion drivers as a verified pair.
            import workstation_kernel
            args.shuffle_meta = workstation_kernel.check(args.kernshuffle)
            image.modules = args.kernshuffle / "modules"
        if first is not None:
            first.describe()
        if args.plan:
            return
        # Large scratch files can live on tmpfs. Publish only verified outputs,
        # atomically and without replacing an earlier candidate.
        work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="nx-setup-"))).resolve()
        dest = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=".publish-", dir=parent))).resolve()
        hashes, details = installer(work, args, init, first)
        shutil.copyfile(work / console.APP, dest / console.APP)
        console.publish(dest, args.output, "install", hashes, details, serial=args.serial,
                        first_profile=first.metadata if first is not None else None,
                        workstation=args.workstation, uutils=args.uutils,
                        kernshuffle=args.shuffle_meta)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.SubprocessError, zipfile.BadZipFile) as error:
        sys.exit(f"installer build: {error}")
