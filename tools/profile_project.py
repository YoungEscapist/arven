"""Build a portable personal package pool without embedding the caller's Nith file."""
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

import cache
import home_vm
import image
import local_index
import universal_guest as guest
import user_image
import user_pool
import vm_pack


@dataclass(frozen=True)
class Selection:
    names: tuple[str, ...]
    boot: dict[str, Path]


def tool(name, default):
    return Path(os.environ.get(name, default)).absolute()


def read_requests(work, config, packages, host):
    """Snapshot one draft only once, then use Nith to parse its actual package declaration."""
    if (config is None) == (packages is None):
        raise ValueError("use either --config FILE.nith or --packages NAME...")
    draft = home_vm.read_draft(config)
    if draft is not None:
        source = work / "profile.nith"
        source.write_bytes(draft)
        source.chmod(0o600)
        packages = image.run(host, "requests", "--user", source).splitlines()
        if not packages or packages != sorted(set(packages)):
            raise ValueError("unexpected personal package names from nith")
    if not packages:
        raise ValueError("please supply one or more package names")
    return tuple(sorted(local_index.pool_for(packages))), draft


def check_draft(folder, compiler, draft, target, files):
    """Compile the private copy against the native lock. Never execute a service."""
    source = folder / "profile.nith"
    source.write_bytes(draft)
    source.chmod(0o600)
    output = folder / "export"
    image.run(compiler, "profile", "--system", target, source, output)
    chosen = (output / "nit.lock").read_bytes()
    names = guest.selection(chosen, target)[2]
    if not set(user_pool.INITIAL).issubset(names):
        raise ValueError("personal profiles must keep hello and ripgrep selected at boot")
    if chosen != local_index.lock_for(image.nit_cli, files, names, target=target):
        raise ValueError(f"{target} personal lock differs from the signed records")


def prepare(work, config, packages, host, compiler, *, no_nix, fetch):
    """Choose one trusted index. Both native projections must agree before any fetch."""
    if any(v in os.environ for v in local_index.OVERRIDES):
        raise ValueError("unset explicit catalogue overrides for a portable profile")
    names, draft = read_requests(work, config, packages, host)
    if names == user_pool.PROGRAMS:
        files = next(local_index.catalogues(image))[1]
    else:
        pin = work / "signed.lock"
        pin.write_bytes(local_index.generate(image, names, no_nix=no_nix))
        files = image.catalogue(pin)
    available, boot = {}, {}
    first = None
    for target in local_index.TARGETS:
        folder = work / target
        folder.mkdir(mode=0o700)
        full = local_index.lock_for(image.nit_cli, files, names, target=target)
        revision, identity, selected = guest.selection(full, target)
        if tuple(selected) != names or first not in (None, (revision, identity)):
            raise ValueError("both targets need the same signed catalogue and package names")
        first = revision, identity
        available[target] = folder / "catalog.lock"
        available[target].write_bytes(full)
        available[target].chmod(0o600)
        boot[target] = folder / "boot.lock"
        boot[target].write_bytes(local_index.lock_for(image.nit_cli, files, user_pool.INITIAL, target=target))
        if draft is not None:
            check_draft(folder, compiler, draft, target, files)
    print("Available on x86-64 and ARM64: " + ", ".join(names), flush=True)
    if fetch:
        for target, lock in available.items():
            cache.check(True, lock=lock, target=target)
    # Neither the source nor the exported private services are passed to the packer.
    return Selection(names, boot)


def build(args):
    build = image.source / "build"
    state = args.state.absolute()
    out = vm_pack.destination(state, args.output)
    if out.suffix != ".pyz":
        raise ValueError("choose a new .pyz filename for the portable profile")
    x86 = tool("NIXITH_USER", build / "user")
    arm = tool("NIXITH_USER_ARM64", build / "user-arm64")
    programs = tool("NIXITH_PROFILE_BIN", build / "profile-bin")
    arm_programs = tool("NIXITH_PROFILE_ARM_BIN", build / "arm-profile-bin")
    nit = tool("NIXITH_PROFILE_NIT", image.nit / "target/user-profile/release/nit")
    arm_nit = tool("NIXITH_PROFILE_ARM_NIT", build / "arm-profile-nit/nit")
    clients = (tool("NIXITH_HOME_BIN", build / "home-bin/home"),
               tool("NIXITH_ARM_HOME_BIN", build / "arm-home-bin/home"))
    tools = tool("NIXITH_ARM_TOOLS", build / "arm-toolchain")
    host = build / "nith-profile-host"
    host = tool("NITH_PROFILE_HOST", host if host.is_file() else programs / "nith")
    previous, mask = image.nith, os.umask(0o022)
    try:
        # Keep the actual guest compiler in the profile. A newer host parser
        # can inspect names without modifying either existing VM.
        image.nith = programs / "nith"
        with tempfile.TemporaryDirectory(prefix="nixith-profile-") as tmp:
            selection = prepare(Path(tmp).resolve(), args.config, args.packages, host, image.nith,
                                no_nix=args.no_nix, fetch=args.fetch)
            user_image.pack(out, x86, arm, clients=clients, tools=tools, state=state,
                            profile=(programs, arm_programs, nit, arm_nit), selection=selection)
    finally:
        image.nith = previous
        os.umask(mask)
    if args.config is not None:
        print("The private draft stays outside the archive. Pass it separately with --config FILE.nith.")
    return 0
