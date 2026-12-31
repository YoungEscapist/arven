"""Pin one authenticated source choice through planning and output verification."""
from dataclasses import dataclass
import os
from pathlib import Path
import tempfile

from source_case import field, require
import personal


LIMIT = 256 << 10
BINARY = ("--binary", "hello")


def options(parser):
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--save-build-lock", type=Path, action=personal.Once,
                        help="save a new build lock after a successful --plan")
    choice.add_argument("--require-build-lock", type=Path, action=personal.Once,
                        help="require the same recipe, platform and choice before proceeding")


def validate(parser, args):
    if args.save_build_lock and not args.plan:
        parser.error("--save-build-lock requires --plan")
    if (args.save_build_lock or args.require_build_lock) and (args.activate or getattr(args, "both", False)):
        parser.error("a build lock selects exactly one request")


@dataclass(frozen=True)
class Pin:
    path: Path
    destination: Path | None

    @property
    def args(self):
        return ("--require-build-lock", self.path, *BINARY)

    def publish(self):
        if self.destination is None:
            return
        target = self.destination
        # The completed plan has already been checked by nit against these
        # exact bytes in a private directory. Never overwrite an earlier pin.
        data = self.path.read_bytes()
        with tempfile.TemporaryDirectory(prefix=".nit-lock-", dir=target.parent) as tmp:
            stage = Path(tmp) / "build.lock"
            with stage.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fchmod(stream.fileno(), 0o400)
                os.fsync(stream.fileno())
            personal.publish(stage, target)
            with personal.directory(target.parent) as directory:
                os.fsync(directory)
        print("Saved build lock", target, field(data))


def bind(work, args, select, meta, inputs, request):
    destination = args.save_build_lock
    if destination:
        parent = destination.parent.resolve(strict=True)
        require(not any(parent.is_relative_to(name) for name in ("/dev", "/sys", "/proc", "/nix"))
                and not os.path.lexists(destination) and destination.suffix == ".lock",
                "choose a new .lock file in a private build directory")
        destination = parent / destination.name
    source = args.require_build_lock
    if source:
        with personal.directory(source.parent) as parent:
            data = personal.read(parent, source.name, LIMIT)
    else:
        data = select(args, meta, inputs, request, "--print-build-lock", *BINARY)
    require(0 < len(data) <= LIMIT, "invalid build lock length")
    path = work / "selection.build.lock"
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o400)
        stream.write(data)
    pin = Pin(path, destination)
    # nit regenerates the selection from the two signed inputs. The supplied
    # file never determines a program, pathname or argument passed to a VM.
    selected = select(args, meta, inputs, request, "--print-lock", *pin.args)
    if source:
        print("Verified build lock", field(data))
    return selected, pin
