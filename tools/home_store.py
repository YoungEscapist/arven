"""Private, append-only snapshots of an opaque VM home. Never unpack guest paths here."""
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import tempfile

if __package__:
    from . import personal
else:
    import personal


MAX = 16 * 1024 * 1024
FORMAT = b"nixith-home-1\n"
NAME = re.compile(r"([0-9]{8})-([0-9a-f]{64})\.nxh")


def _pinned(fd):
    return Path(f"/proc/self/fd/{fd}")


def _identity(info):
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or
            stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        raise ValueError("expected a private, user-owned home file with mode 0600 and no links")
    return info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns


def _read(fd, name, identity, limit):
    with os.fdopen(os.open(name, personal.FLAGS, dir_fd=fd), "rb") as stream:
        info = os.fstat(stream.fileno())
        if _identity(info) != identity or info.st_size > limit:
            raise ValueError(f"changed or oversized home input: {name}")
        data = stream.read(limit + 1)
        if len(data) != info.st_size or _identity(os.fstat(stream.fileno())) != identity:
            raise ValueError(f"home input changed while reading: {name}")
    return data


def _index(fd):
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("expected a user-owned home store with mode 0700")
    entries = {}
    marker = None
    # Reopen the pinned directory for each scan to get an independent cursor.
    with os.scandir(_pinned(fd)) as files:
        for entry in files:
            meta = _identity(entry.stat(follow_symlinks=False))
            if entry.name == "format":
                marker = meta
                continue
            match = NAME.fullmatch(entry.name)
            if not match or int(match[1]) in entries:
                raise ValueError("unknown or duplicate home generation")
            entries[int(match[1])] = (entry.name, match[2], meta)
    if marker is None or _read(fd, "format", marker, len(FORMAT)) != FORMAT:
        raise ValueError("not a Nixith home store, choose a new directory")
    if not entries or min(entries) != 1 or max(entries) != len(entries):
        raise ValueError("incomplete home generation history")
    return entries


def _write(path, data):
    with path.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def publish_config(parent, dst, data, unchanged):
    """Publish a new private .nith file only while both endpoints are pinned."""
    if dst.suffix != ".nith" or not 0 < len(data) <= personal.MAX:
        raise ValueError("expected a bounded .nith draft")
    folder = _pinned(parent)

    def check_destination():
        unchanged()
        if (dst.parent.resolve(strict=True) != dst.parent or
                not os.path.samestat(dst.parent.lstat(), os.fstat(parent))):
            raise ValueError("the output directory changed")
        # A different store must also keep its exact set of generation files.
        try:
            info = os.stat("format", dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return
        if (stat.S_ISREG(info.st_mode) and info.st_size == len(FORMAT)
                and personal.read(parent, "format", len(FORMAT)) == FORMAT):
            raise ValueError("save your draft outside the home store")

    check_destination()
    if os.path.lexists(folder / dst.name):
        raise FileExistsError("choose a new .nith file")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".nixith-draft-") as tmp:
        stage = Path(tmp) / "draft"
        _write(stage, data)
        check_destination()
        personal.publish(stage, folder / dst.name)
        try:
            os.fsync(parent)
        except OSError as error:
            raise OSError(f"the draft was published but durability is unconfirmed: {error}") from error


class _Session:
    def __init__(self, path, stack):
        self.path = Path(path).absolute()
        if not self.path.name or ".." in self.path.parts or not str(self.path).isprintable():
            raise ValueError("invalid home store path")
        self._stack = stack
        self._parent = stack.enter_context(personal.directory(self.path.parent))
        self._fd = None
        self._entries = {}
        self.data = None
        try:
            info = os.stat(self.path.name, dir_fd=self._parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("expected a real home store directory")
            self._fd = self._lock(self.path.name, self._parent)
            self._entries = _index(self._fd)
        self.latest = len(self._entries)
        self._check()

    def read(self, number):
        if self._parent is None:
            raise ValueError("the home session is closed")
        if type(number) is not int or number < 1 or number not in self._entries:
            raise ValueError("unknown home generation")
        name, digest, meta = self._entries[number]
        data = _read(self._fd, name, meta, MAX)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"checksum mismatch for home generation {number}")
        return data

    def _lock(self, path, parent=None):
        fd = self._stack.enter_context(personal.directory(path, parent))
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("this home store is already in use") from None
        return fd

    def _check(self):
        if (self.path.parent.resolve(strict=True) != self.path.parent or
                not os.path.samestat(self.path.parent.lstat(), os.fstat(self._parent))):
            raise ValueError("home store parent changed or contains a symlink")
        if self._fd is None:
            if os.path.lexists(_pinned(self._parent) / self.path.name):
                raise ValueError("home store appeared during the session")
        elif (not os.path.samestat(self.path.lstat(), os.fstat(self._fd)) or
              _index(self._fd) != self._entries):
            raise ValueError("home store changed during the session")

    def save_config(self, parent, dst, data):
        """Write one new private file, entirely outside the generation store."""
        if self._parent is None or self._fd is None:
            raise ValueError("no saved home generation")

        def unchanged():
            self._check()
            if os.path.samestat(os.fstat(parent), os.fstat(self._fd)):
                raise ValueError("save your draft outside the home store")

        publish_config(parent, dst, data, unchanged)

    def publish(self, data: bytes) -> int:
        if self._parent is None:
            raise ValueError("the home session is closed")
        if not isinstance(data, bytes) or len(data) > MAX:
            raise ValueError("expected at most 16 MiB of home data")
        number = self.latest + 1
        if number > 99999999:
            raise ValueError("home generation numbers exhausted")
        name = f"{number:08d}-{hashlib.sha256(data).hexdigest()}.nxh"
        self._check()
        # Stage a sibling, so even an interrupted write cannot leave a
        # partial file among the numbered generations. Never replace a target.
        parent = _pinned(self._parent)
        with tempfile.TemporaryDirectory(dir=parent, prefix=".nixith-home-") as tmp:
            stage = Path(tmp)
            if self._fd is None:
                staged = stage / "home"
                staged.mkdir(mode=0o700)
                new_fd = self._lock(staged)
                os.fchmod(new_fd, 0o700)
                _write(staged / "format", FORMAT)
                _write(staged / name, data)
                os.fsync(new_fd)
                self._check()
                personal.publish(staged, parent / self.path.name)
                self._fd = new_fd
                sync = self._parent
            else:
                _write(stage / name, data)
                self._check()
                personal.publish(stage / name, _pinned(self._fd) / name)
                sync = self._fd
            try:
                os.fsync(sync)
            except OSError as error:
                raise OSError(f"home generation {number} was published but durability is unconfirmed: {error}") from error
        self._entries = _index(self._fd)
        self.latest = self.number = number
        self.data = data
        return number


@contextmanager
def _locked(path):
    if not os.getuid() or not os.geteuid() or os.getuid() != os.geteuid():
        raise ValueError("run as an ordinary user")
    with ExitStack() as stack:
        session = _Session(path, stack)
        try:
            yield session
        finally:
            session._parent = None


@contextmanager
def Store(path: Path, generation: int | None = None):
    """Hold the store through VM shutdown. A new path stays absent until publish()."""
    with _locked(path) as session:
        session.number = session.latest if generation is None else generation
        if generation is not None or session.latest:
            session.data = session.read(session.number)
        yield session


def history(path, validate):
    """Verify each generation, including older ones if the latest was corrupted."""
    rows = []
    with _locked(path) as session:
        for number in range(1, session.latest + 1):
            try:
                data = session.read(number)
                count = validate(data)
            except ValueError:
                rows.append((number, None, None))
            else:
                rows.append((number, len(data), count))
        session._check()
    return rows
