"""NixithOS Next Source Lab. Offline user session on Linux 7.4.0 with ninit."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess as sp
import sys
import zipfile
import zlib

import arm64_runtime as arm
import personal
import portable
import source_cache
import source_console_results as results
import source_try as trial
import vm_runtime as x86

X86 = "x86_64-linux"
SYSTEMS = (X86, arm.TARGET)
EXAMPLES = ("variant", "component")
SELECTIONS = ("off", "on")
KERNEL = {X86: "bzImage", arm.TARGET: "Image"}
SCRIPTS = ("__main__.py", "arm64_runtime.py", "vm_runtime.py", "portable.py", "personal.py",
           "source_console_results.py", "source_cache.py", "source_choose.py", *trial.SCRIPTS)
MAX_CHOICE = 65536
MAX_LOCK = 256 << 10
LIMITS = {**dict.fromkeys(SCRIPTS, 65536), **trial.LIMITS}
for platform in SYSTEMS:
    LIMITS[f"{platform}/{KERNEL[platform]}"] = 64 << 20
    for node in results.NAMES:
        LIMITS[results.package(platform, node)] = results.MAX
    for example in EXAMPLES:
        LIMITS[f"{platform}/{example}.cpio"] = 128 << 20
        for flag in SELECTIONS:
            LIMITS[f"{platform}/{example}/{flag}.nxsrc"] = MAX_CHOICE
            LIMITS[f"{platform}/{example}/{flag}.lock"] = MAX_LOCK
            for control in results.CONTROLS:
                LIMITS[f"{platform}/{example}/{flag}.{control}"] = results.MAX
INDEX = "source-lab.json"
VERSION = "nixith-source-lab-5"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def manifest(rows):
    return (json.dumps({"format": VERSION, "kernel": "7.4.0", "user": 1000, "files": rows},
                       sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def validate(archive):
    items = archive.infolist()
    allowed = {**LIMITS, INDEX: 16384}
    check(len(items) == len(allowed) and {i.filename for i in items} == allowed.keys(),
          "unexpected Source Lab archive contents")
    for item in items:
        check(0 < item.file_size <= allowed[item.filename] and item.flag_bits & 1 == 0
              and item.compress_type in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED), "unsupported archive entry")
    raw = archive.read(INDEX)
    meta = json.loads(raw)
    check(isinstance(meta, dict) and isinstance(meta.get("files"), dict), "bad lab index")
    rows = meta["files"]
    check(rows.keys() == LIMITS.keys() and manifest(rows) == raw, "bad lab format or non-canonical index")
    for name, digest in rows.items():
        check(isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest), "bad checksum")
    projects, locks = {}, {}
    for name in LIMITS:
        if name.endswith((".cpio", "/bzImage", "/Image", ".nar", ".zip")):
            continue
        data = archive.read(name)
        check(hashlib.sha256(data).hexdigest() == rows[name], f"checksum mismatch for {name}")
        if not name.endswith((".nxsrc", ".lock")):
            continue
        platform, example, filename = name.split("/")
        choice, suffix = filename.split(".")
        key = platform, example, choice
        if suffix == "nxsrc":
            check(data.startswith(f"nixith-source-export-1\t{platform}\n".encode("ascii")),
                  "unexpected source export platform")
            projects[key] = data
        else:
            check_lock(data, *key)
            locks[key] = data
    check(projects.keys() == locks.keys() and len(set(projects.values())) == len(set(locks.values())) == 8,
          "expected eight distinct source choices and build locks")
    return rows, projects, locks


def check_lock(data, platform, example, choice):
    # Detect accidental substitution during packaging. The guest regenerates
    # the complete selection from signed inputs when a lock is required.
    package, flag = ("xxd-render", "c_array") if example == "variant" else ("xxd-include", "header")
    lines = data.decode("ascii").splitlines()
    header = lines[0].split("\t") if lines else []
    check(len(header) == 7 and header[0] == "nit-build-lock-v1"
          and header[4:] == [platform, platform, package] and data.endswith(b"\n")
          and [row for row in lines if row.startswith("flag\t")] == [f"flag\t{flag}\t{int(choice == 'on')}"]
          and [row for row in lines if row.startswith("binary\t")] == ["binary\thello"],
          "wrong build lock for the selected project")


def require_lock(path, expected):
    with personal.directory(path.parent) as parent:
        actual = personal.read(parent, path.name, MAX_LOCK)
    check(actual == expected, "build lock mismatch for the selected project")


def load(archive, rows, stack, platform, example, supplied=None):
    files = results.resolve(archive, rows, platform, example, supplied or {})
    boot = f"{platform}/{KERNEL[platform]}"
    base = f"{platform}/{example}.cpio"

    def extend(path, stream):
        check(x86.sha(path) == rows[base], f"checksum mismatch for {base}")
        results.overlay(stream, files)

    kernel_fd, kernel = portable.memory(archive, boot, stack)
    check(x86.sha(kernel) == rows[boot], f"checksum mismatch for {boot}")
    initrd_fd, initrd = portable.memory(archive, base, stack, extend=extend)
    if platform == arm.TARGET:
        arm.kernel_check(kernel)
    else:
        check(x86.kernel_version(kernel) == "7.4.0", "Linux 7.4.0 required")
    arm.initrd_check(initrd)
    return (kernel_fd, initrd_fd), kernel, initrd


def command(platform, kernel, initrd, software, saving, selected, imported=False, activate=False):
    if platform == arm.TARGET:
        cmd = arm.qemu(kernel, initrd, interactive=True, software=software)
    else:
        cmd = x86.qemu(kernel, initrd, interactive=True, software=software)
        cmd += ["-smbios", "type=1,product=NixithSourceLab1"]
    options = " nixith.source-test=1"
    if saving:
        options += " nixith.source-save=1"
    if selected:
        check(selected in SELECTIONS, "unsupported project")
        options += " nixith.choice=" + selected
    if imported:
        check(selected in SELECTIONS, "results must select a project")
        options += " nixith.source-results=1"
    if activate:
        check(imported, "a trial needs verified results")
        options += " nixith.source-try=1"
    cmd[cmd.index("-append") + 1] += options
    for option, value in (("-nic", "none"), ("-display", "none"), ("-serial", "chardev:tty"),
                          ("-chardev", "stdio,id=tty,signal=off")):
        check(cmd.count(option) == 1 and cmd[cmd.index(option) + 1] == value, "offline serial guest required")
    check(not set(cmd).intersection({"-drive", "-virtfs", "-fsdev", "-device", "-blockdev",
                                     "-netdev", "-hda", "-qmp", "-monitor"}), "unexpected QEMU device")
    return cmd


def choose(options, data):
    if options.load:
        path = options.load
        with personal.directory(path.parent) as parent:
            info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "expected a regular single-link project")
            raw = personal.read(parent, path.name, MAX_CHOICE)
        matches = [key for key, value in data.items() if raw == value]
        check(len(matches) == 1, "the project must match a verified choice from this lab")
        platform, example, selected = matches[0]
        check(options.system in (None, platform) and options.example in (None, example),
              "the project belongs to a different architecture or example")
        return platform, example, selected
    native = "aarch64-linux" if os.uname().machine == "aarch64" else X86
    return options.system or native, options.example or "variant", None


def vacant(parent, name):
    check(name not in ("", ".", "..") and "/" not in name, "choose a new filename")
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise FileExistsError("choose a new output file, existing names are never replaced")


def publish(parent, name, payload):
    """The guest can choose a verified template, never a path or arbitrary output."""
    vacant(parent, name)
    stage = ".nixith-choice-" + secrets.token_hex(16)
    fd = os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        folder = Path(f"/proc/self/fd/{parent}")
        personal.publish(folder / stage, folder / name)
    except BaseException:
        os.unlink(stage, dir_fd=parent)
        raise
    os.fsync(parent)


class Decision:
    """Observe bounded serial lines. Ignore user data and never evaluate it."""

    def __init__(self, *, trial=False):
        self.trial = trial
        self.activated = False
        self.ready = False
        self.rest = b""
        self.choice = None
        self.shutdown = False
        self.invalid = False

    def feed(self, chunk):
        lines = (self.rest + chunk).split(b"\n")
        # A long terminal line can never be a control record.
        self.rest = lines.pop()
        if len(self.rest) > 128:
            self.rest = b"!" * 129
        for line in lines:
            line = line.removesuffix(b"\r")
            if self.trial and not self.ready:
                if line.strip() == b"Source Kit  /  verified NARs  /  active in RAM":
                    self.invalid |= self.activated or self.shutdown
                    self.activated = True
                if line == b"NIXITH-SOURCE ready":
                    self.invalid |= not self.activated or self.shutdown
                    self.ready = True
            if line == b"NIXITH-SHUTDOWN":
                self.invalid |= self.shutdown
                self.shutdown = True
            if line.startswith(b"NIXITH-CHOICE"):
                self.invalid |= self.shutdown or self.choice is not None
                if line in (b"NIXITH-CHOICE on", b"NIXITH-CHOICE off"):
                    self.choice = line.split()[1].decode("ascii")
                else:
                    self.invalid = True

    def result(self):
        check(not self.trial or (self.activated and self.ready), "trial activation was not confirmed")
        check(self.shutdown and not self.invalid and not self.rest.startswith(b"NIXITH-CHOICE"),
              "no confirmed clean shutdown or ambiguous choice, no file saved")
        return self.choice


def watch(cmd, fds, *, trial=False):
    decision = Decision(trial=trial)
    with sp.Popen(cmd, pass_fds=fds, stdout=sp.PIPE) as process:
        try:
            while chunk := os.read(process.stdout.fileno(), 16384):
                decision.feed(chunk)
                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
        except BaseException:
            process.terminate()
            raise
        check(process.wait() == 0, "QEMU failed, no choice saved")
    return decision.result()


def options(archive, rows, platform, example, choice):
    name = f"{platform}/{example}/{choice}.options.nith"
    return results.verified(archive.read(name), rows, name)


def choices(archive, rows, locks, platform, cache):
    # Use the same signed input selection and dependency checks as --try.
    for example in EXAMPLES:
        for choice in SELECTIONS:
            key = platform, example, choice
            build = trial.prepare(archive, rows, locks, key, None, cache)
            steps = tuple((step.filename, step.node in build.cached) for step in build.steps)
            yield example, choice, build.build_count, steps


def choose_file(archive, rows, locks, platform, cache, path):
    import source_choose

    with personal.directory(path.parent) as parent:
        if cache:
            cache.separate(parent)
        vacant(parent, path.name)
        menu = tuple(choices(archive, rows, locks, platform, cache))
        selected = source_choose.select(platform, menu)
        if selected is None:
            print("Cancelled. No file saved.", file=sys.stderr)
            raise SystemExit(3)
        check(selected in tuple(item[:2] for item in menu), "unexpected selection")
        payload = options(archive, rows, platform, *selected)
        check(os.path.samestat(path.parent.lstat(), os.fstat(parent)), "destination directory changed")
        if cache:
            cache.separate(parent)
        publish(parent, path.name, payload)
    example, choice = selected
    print(f"Saved Nith project    {platform}    {example} {choice}")
    print("Use --try FILE --plan to check your selection.")


def cli():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="verify the lab, a result directory or a cache without running a VM")
    parser.add_argument("--system", action=personal.Once, choices=SYSTEMS)
    parser.add_argument("--example", action=personal.Once, choices=EXAMPLES)
    parser.add_argument("--tcg", action="store_true", help="use CPU emulation")
    parser.add_argument("--choose", type=Path, action=personal.Once, metavar="NEW.nith",
                        help="choose a Nith request interactively and save a new file without running QEMU")
    parser.add_argument("--print-options", action=personal.Once, choices=SELECTIONS,
                        help="write a template Nith request for --system and --example, without QEMU")
    parser.add_argument("--try", dest="trial", type=Path, action=personal.Once, metavar="FILE",
                        help="build a Nith request or exact .nxsrc and activate only in a fresh RAM session")
    parser.add_argument("--fill-cache", type=Path, action=personal.Once, metavar="DIR",
                        help="prepare all four choices for one architecture without activating a profile")
    parser.add_argument("--plan", action="store_true", help="inspect --try or --fill-cache without building")
    parser.add_argument("--build-only", action="store_true",
                        help="with --try, verify and store outputs without activating or opening a console")
    parser.add_argument("--cache", type=Path, action=personal.Once, metavar="DIR",
                        help="use checked builds with --try or --choose, or inspect them with --check")
    parser.add_argument("--reuse-from", type=Path, action=personal.Once, metavar="DIR",
                        help="reuse verified common outputs in --try")
    parser.add_argument("--save-results", type=Path, action=personal.Once, metavar="NEW_DIR",
                        help="publish verified trial outputs in a new directory")
    parser.add_argument("--load", type=Path, action=personal.Once, metavar="FILE", help="import as received, without applying")
    parser.add_argument("--results", type=Path, action=personal.Once, metavar="DIR",
                        help="use verified Source Kit outputs and import their project as received")
    parser.add_argument("--save", type=Path, action=personal.Once, metavar="NEW_FILE", help="allow keep NAME at clean shutdown")
    parser.add_argument("--print-build-lock", action="store_true", help="print the lock without building or applying")
    parser.add_argument("--require-build-lock", type=Path, action=personal.Once, metavar="FILE",
                        help="match the imported project before a build or interactive session")
    args = parser.parse_args()
    if args.fill_cache:
        if any(value for name, value in vars(args).items() if name not in ("fill_cache", "system", "tcg", "plan")):
            parser.error("--fill-cache accepts only --system, --tcg and --plan")
        args.cache = args.fill_cache
        return parser, args
    if args.build_only:
        if not args.trial or args.save or args.print_build_lock:
            parser.error("--build-only requires --try FILE and does not accept --save or --print-build-lock")
        if not (args.plan or args.cache or args.save_results):
            parser.error("--build-only needs --save-results NEW_DIR or --cache DIR, or use --plan")
    if args.choose:
        if args.choose.suffix != ".nith":
            parser.error("--choose requires a new .nith filename")
        if any(value for name, value in vars(args).items() if name not in ("choose", "system", "cache")):
            parser.error("--choose accepts only --system and --cache")
    if args.cache and (not (args.trial or args.check or args.choose) or args.results or args.load
                       or args.print_options or args.print_build_lock):
        parser.error("--cache requires --try FILE, --choose NEW.nith or --check")
    if args.print_options and any((args.save, args.load, args.results, args.print_build_lock, args.tcg,
                                  args.trial, args.require_build_lock, args.check, args.plan)):
        parser.error("--print-options accepts only --system and --example")
    if (args.plan or args.save_results or args.reuse_from) and not args.trial:
        parser.error("--plan, --reuse-from and --save-results require --try FILE")
    if args.trial and (args.load or args.results or args.check):
        parser.error("--try is separate from --load, --results and --check")
    if args.plan and (args.print_build_lock or args.save_results or args.save):
        parser.error("--plan does not save files or print the build lock")
    if (args.print_build_lock or args.require_build_lock) and not (args.load or args.results or args.trial):
        parser.error("build lock options require --load FILE, --results DIR or --try FILE")
    if args.print_build_lock and (args.save or args.save_results or args.reuse_from or (args.tcg and not args.trial)):
        parser.error("incompatible --print-build-lock options")
    if not sys.platform.startswith("linux") or sys.version_info < (3, 11) or not os.getuid() or not os.geteuid():
        parser.error("use Linux, Python 3.11+ and a regular account")
    if args.check and (args.save or args.tcg or args.print_build_lock
                       or (not args.results and any((args.system, args.example, args.load)))):
        parser.error("use --check alone, with --cache DIR, or with a result directory and its selectors")
    return parser, args


def main():
    parser, args = cli()
    with ExitStack() as stack:
        with zipfile.ZipFile(sys.argv[0]) as archive:
            rows, data, locks = validate(archive)
            cache = source_cache.Cache(stack, args.cache, rows, locks) if args.cache else None
            if args.check and cache:
                for key in sorted(cache.entries):
                    print(source_cache.label(key), *(results.NAMES[n] for n in cache.entries[key]))
                print(f"Verified {len(cache.entries)} of {len(locks)} possible cached builds")
                return
            if args.check and not args.results:
                for platform in SYSTEMS:
                    for example in EXAMPLES:
                        with ExitStack() as current:
                            load(archive, rows, current, platform, example)
                        print("Verified", platform, example, "Linux 7.4.0, ninit, UID 1000")
                trial.check_all(archive, rows, locks)
                print("Verified 14 build kits and both Nith compiler guests")
                return
            platform, example, selected = choose(args, data)
            if args.fill_cache:
                return source_cache.fill(archive, rows, locks, platform, cache, plan=args.plan, tcg=args.tcg)
            if args.choose:
                return choose_file(archive, rows, locks, platform, cache, args.choose)
            if args.print_options:
                sys.stdout.buffer.write(options(archive, rows, platform, example, args.print_options))
                return
            supplied = {}
            target = trial.Destination.open(stack, args.save_results) if args.save_results else None
            if cache and target:
                cache.separate(target.fd)
            if args.trial:
                key = trial.choose(archive, rows, data, args.trial, args.tcg)
                platform, example, selected = key
                check(args.system in (None, platform) and args.example in (None, example),
                      "trial belongs to a different architecture or example")
            if args.results:
                key, supplied = results.read(args.results, rows, locks)
                if selected:
                    check(key == (platform, example, selected), "project does not match the results")
                platform, example, selected = key
                check(args.system in (None, platform) and args.example in (None, example),
                      "results belong to a different architecture or example")
            if selected:
                lock = locks[platform, example, selected]
                if args.require_build_lock:
                    require_lock(args.require_build_lock, lock)
                if args.print_build_lock:
                    sys.stdout.buffer.write(lock)
                    sys.stdout.buffer.flush()
                    return
            parent = None
            if args.save:
                parent = stack.enter_context(personal.directory(args.save.parent))
                vacant(parent, args.save.name)
                if cache:
                    cache.separate(parent)
                check(target is None or target.name != args.save.name
                      or not os.path.samestat(os.fstat(target.fd), os.fstat(parent)),
                      "use separate paths for results and the saved project")
            if args.trial:
                build = trial.prepare(archive, rows, locks, key, args.reuse_from, cache)
                if not (args.plan or args.build_only):
                    preview = command(platform, "kernel", "initrd", args.tcg, False, selected, True, True)
                    check(shutil.which(preview[0]), "install QEMU for the selected architecture")
                print(build.plan(build_only=args.build_only), flush=True)
                if args.plan:
                    return
                outputs, supplied = build.build(archive, rows, args.tcg)
            if not args.build_only:
                fds, kernel, initrd = load(archive, rows, stack, platform, example, supplied)
            if args.check:
                print("Verified", platform, example, selected, *(results.NAMES[n] for n in supplied))
                return
        if cache:
            stored = cache.store(key, outputs)
            print("Cached verified results." if stored else "Verified results already cached.", flush=True)
        if target:
            target.publish(outputs)
            print("Saved verified build results.")
        if args.build_only:
            print("Build verified. No profile activated or session started.")
            return
        cmd = command(platform, kernel, initrd, args.tcg, parent is not None, selected,
                      bool(supplied), activate=bool(args.trial))
        if not shutil.which(cmd[0]):
            parser.error(f"install {cmd[0]} or select a local QEMU executable")
        print(f"NixithOS Next · Linux 7.4.0 · {platform} · {example} · {cmd[cmd.index('-accel') + 1]}")
        print("Offline VM. Type commands for help or off to exit. Temporary files disappear at shutdown.", flush=True)
        if parent is None and not args.trial:
            for fd in fds:
                os.set_inheritable(fd, True)
            os.execvp(cmd[0], cmd)
        flag = watch(cmd, fds, trial=bool(args.trial))
        if parent is None:
            return
        if flag:
            publish(parent, args.save.name, data[platform, example, flag])
            print("Saved one verified source project.")
        else:
            print("No project queued. Nothing saved.")


if __name__ == "__main__":
    try:
        main()
    except sp.SubprocessError:
        sys.exit("nixith-source: disposable build failed or timed out")
    except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error, KeyboardInterrupt) as error:
        sys.exit(f"nixith-source: {error}")
