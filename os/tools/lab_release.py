"""Publish a fixed set of verified lab files as a private directory and reproducible tarball."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import tarfile
import tempfile

import personal


def checksum(files):
    return "".join(f"{hashlib.sha256(files[n]).hexdigest()}  {n}\n" for n in sorted(files)).encode("ascii")


def publish(output, title, launcher, files):
    output = output.absolute()
    parent = output.parent.resolve(strict=True)
    if os.path.lexists(output) or output.name in ("", ".", ".."):
        raise ValueError("choose a new directory")
    if not title or Path(title).name != title or title in (".", "..") or launcher not in files:
        raise ValueError("invalid lab title or missing launcher")
    reserved = {"archive.sha256", "SHA256SUMS", title + ".tar.gz"}
    for key in files:
        if (key in reserved or not key or Path(key).is_absolute() or key != Path(key).as_posix()
                or key == "." or ".." in Path(key).parts or not key.isascii() or not key.isprintable()):
            raise ValueError("invalid lab entry")
    files = dict(files)
    files["SHA256SUMS"] = checksum(files)
    with tempfile.TemporaryDirectory(prefix=".lab-kit-", dir=parent) as tmp:
        stage = Path(tmp) / title
        stage.mkdir(mode=0o700)
        name = title + ".tar.gz"
        with (stage / name).open("xb") as stream:
            with gzip.GzipFile(filename="", fileobj=stream, mode="wb", compresslevel=1, mtime=0) as gz, \
                    tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as tar:
                for key in sorted(files):
                    target = stage / key
                    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                    target.write_bytes(files[key])
                    item = tarfile.TarInfo(title + "/" + key)
                    item.size = len(files[key])
                    item.mode = 0o500 if key == launcher else 0o400
                    target.chmod(item.mode)
                    tar.addfile(item, io.BytesIO(files[key]))
            stream.flush()
            os.fsync(stream.fileno())
        (stage / name).chmod(0o400)
        with (stage / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (stage / "archive.sha256").write_text(f"{digest}  {name}\n", encoding="ascii")
        (stage / "archive.sha256").chmod(0o400)
        personal.publish(stage, parent / output.name)
    print(f"{hashlib.sha256(files[launcher]).hexdigest()}  {launcher}")
    print(f"{digest}  {name}")
