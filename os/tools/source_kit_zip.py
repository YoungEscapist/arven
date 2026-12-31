"""A Source Kit ZIP contains only named regular data files, with no executable modes."""
from io import BytesIO
import re
import stat
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_STORED


def encode(files):
    stream = BytesIO()
    with ZipFile(stream, "w", allowZip64=False) as archive:
        for name, data in sorted(files.items()):
            item = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | 0o400) << 16
            archive.writestr(item, data)
    return stream.getvalue()


def decode(payload, fixed, pattern):
    # This is deliberately a small deterministic subset of ZIP. Do not
    # extract arbitrary paths, open links, or use a decompressor from input.
    files = {}
    try:
        with ZipFile(BytesIO(payload)) as archive:
            rows = archive.infolist()
            if not len(fixed) < len(rows) <= len(fixed) + 8:
                raise ValueError("unexpected ZIP entry count")
            total = 0
            for item in rows:
                name = item.filename
                if name in fixed:
                    limit = 256 << 10
                elif re.fullmatch(pattern, name):
                    limit = 2 << 20
                else:
                    raise ValueError("unexpected ZIP member")
                total += item.file_size
                if (name in files or not 0 < item.file_size <= limit or total > 6 << 20
                        or item.compress_type != ZIP_STORED or item.compress_size != item.file_size
                        or item.flag_bits or item.orig_filename != name):
                    raise ValueError("invalid ZIP member")
                files[name] = archive.read(item)
    except (BadZipFile, NotImplementedError, EOFError, RuntimeError) as error:
        raise ValueError("invalid Source Kit ZIP") from error
    if not fixed.issubset(files) or encode(files) != payload:
        raise ValueError("noncanonical Source Kit ZIP")
    return files
