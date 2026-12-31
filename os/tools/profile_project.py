"""Build a portable personal package pool without embedding the caller's Nith file."""
from dataclasses import dataclass
import os
from pathlib import Path
import sys
import tempfile

import cache
import home_store
import home_vm
import home_wire
import image
import local_index
import name_snapshot
import profile_plan
from profile_plan import check_draft
import resolve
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


def saved_draft(home, restore):
    """Release the session lock and the rest of the snapshot before invoking any tools."""
    with home_store.Store(home, restore) as store:
        if not store.number:
            raise ValueError("no saved home generation")
        number = store.number
        draft = home_vm._draft_text(home_wire.profile(store.data))
    print(f"Reading home generation {number}. Use --restore {number} to select it again.", file=sys.stderr)
    return draft


def read_requests(work, config, packages, host, *, home=None, restore=None):
    """Snapshot one draft only once, then use Nith to parse its actual package declaration."""
    if sum(value is not None for value in (config, packages, home)) != 1:
        raise ValueError("choose one of --config FILE.nith, --packages NAME... or --home STORE")
    if restore is not None and (home is None or type(restore) is not int or restore < 1):
        raise ValueError("--restore requires --home and a positive generation number")
    draft = saved_draft(home, restore) if home is not None else home_vm.read_draft(config)
    roles = {}
    if draft is not None:
        source = work / "profile.nith"
        source.write_bytes(draft)
        source.chmod(0o600)
        previous = ""
        for row in image.run(host, "requests", "--user", "--roles", source).splitlines():
            name, _, role = row.partition("\t")
            if role not in ("required", "optional") or name <= previous:
                raise ValueError("unexpected personal package roles from nith")
            previous = name
            roles[name] = role
        if not all(roles.get(name) == "required" for name in user_pool.INITIAL):
            raise ValueError("personal profiles must keep hello and ripgrep selected at boot")
        packages = list(roles)
    if not packages:
        raise ValueError("please supply one or more package names")
    names = tuple(sorted(local_index.pool_for(packages)))
    return names, draft, roles


def requests(args):
    """Resolve names from one draft without issuing keys or fetching program archives."""
    if any(v in os.environ for v in local_index.OVERRIDES):
        raise ValueError("unset explicit catalogue overrides for a portable profile")
    build = image.source / "build"
    default = build / "nith-profile-host"
    archive = getattr(args, "archive", None)
    host = tool("NITH_PROFILE_HOST", default if archive is not None or default.is_file() else build / "discover-bin/nith")
    if archive is not None and not os.access(host, os.X_OK):
        raise ValueError("the archive plan needs the local nith compiler, run make profile-request-host")
    with tempfile.TemporaryDirectory(prefix="nixith-requests-") as tmp:
        work = Path(tmp).resolve()
        names, draft, roles = read_requests(work, args.config, None, host, home=args.home, restore=args.restore)
        if archive is not None:
            return profile_plan.report(work, host, archive, draft, roles, saved=args.home is not None)
    estimate = getattr(args, "estimate", False)
    if getattr(args, "total", False) or estimate:
        complete, lines = resolve.totals(image, names, None, no_nix=args.no_nix, personal=True, estimate=estimate)
        print("\n".join(lines))
        return 0 if complete else 1
    complete, rows = resolve.details(image, names, None, no_nix=args.no_nix, cache=args.cache, personal=True)
    header = ["ROLE", "NAME", "VERSION", "SYSTEM", "RECORD"]
    if args.cache:
        header.extend(("CACHE", "PATHS", "NAR_BYTES"))
    print(*header, sep="\t")
    for name, version, system, status, _path, *extra in rows:
        print(roles.get(name, "base"), name, version, system, status, *extra, sep="\t")
    return 0 if complete else 1


def prepare(work, config, packages, host, compiler, *, no_nix, fetch, home=None, restore=None):
    """Choose one trusted index. Both native projections must agree before any fetch."""
    if any(v in os.environ for v in local_index.OVERRIDES):
        raise ValueError("unset explicit catalogue overrides for a portable profile")
    names, draft, _ = read_requests(work, config, packages, host, home=home, restore=restore)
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


def publication_check(work, host, *, saved):
    """Review both sealed guests before publication. Keep the private graph outside the image."""
    def check(candidate, target, meta, fd):
        # The packer checks every layer with an empty home. A standalone login
        # without --home only sees the base and profile layers.
        programs = profile_plan.Programs()
        profile_plan.inspect_target(candidate, target, meta, fd, programs, saved=True, include_home=saved)
        # Read the canonical plan exported by the native guest compiler, even
        # when building an image with older clients. Never reopen the draft.
        records = image.run(host, "commands", "--compiled", work / target / "export/services/plan")
        for message in programs.check(target, records):
            print(f"{target} Check in the guest: {message}", file=sys.stderr)
    return check


def build(args):
    build = image.source / "build"
    state = args.state.absolute()
    out = vm_pack.destination(state, args.output)
    if out.suffix != ".pyz":
        raise ValueError("choose a new .pyz filename for the portable profile")
    x86 = tool("NIXITH_USER", build / "user")
    arm = tool("NIXITH_USER_ARM64", build / "user-arm64")
    home = getattr(args, "home", None)
    with_names = getattr(args, "nixpkgs", False)
    program_dir = "discover-bin" if with_names else "profile-bin"
    programs = tool("NIXITH_PROFILE_BIN", build / program_dir)
    arm_programs = tool("NIXITH_PROFILE_ARM_BIN", build / ("arm-" + program_dir))
    nit_dir = "discovery" if with_names else "user-profile"
    nit = tool("NIXITH_PROFILE_NIT", image.nit / "target" / nit_dir / "release/nit")
    arm_nit = tool("NIXITH_PROFILE_ARM_NIT", build / ("arm-discover-nit/nit" if with_names else "arm-profile-nit/nit"))
    candidates = name_snapshot.verified(local_index.names_path(image)) if with_names else None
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
            work = Path(tmp).resolve()
            selection = prepare(work, args.config, args.packages, host, image.nith,
                                no_nix=args.no_nix, fetch=args.fetch, home=home,
                                restore=getattr(args, "restore", None))
            check = publication_check(work, host, saved=home is not None) if args.packages is None else None
            user_image.pack(out, x86, arm, clients=clients, tools=tools, state=state, check_guest=check,
                            profile=(programs, arm_programs, nit, arm_nit), selection=selection,
                            candidates=candidates)
    finally:
        image.nith = previous
        os.umask(mask)
    if home is not None:
        print("The saved home stays outside the archive. Use the same --home and generation when booting.")
    elif args.config is not None:
        print("The private draft stays outside the archive. Use --config FILE.nith to review it")
        print("or --boot-profile FILE.nith to apply a trusted file at login in a fresh VM.")
    return 0
