"""Read deterministic newc records produced by image.cpio without extraction."""
import re


def records(data, offset):
    """Yield names as bytes. Never use an archive member name as a host path."""
    while True:
        header = data[offset:offset + 110]
        if len(header) != 110 or not re.fullmatch(b"070701[0-9a-f]{104}", header):
            raise ValueError("invalid generation newc header")
        mode = int(header[14:22], 16)
        size = int(header[54:62], 16)
        length = int(header[94:102], 16)
        if not 2 <= length <= 4096:
            raise ValueError("invalid generation newc name length")
        offset += 110
        name = data[offset:offset + length]
        if (len(name) != length or name[-1] != 0 or b"\0" in name[:-1]
                or any(c in (b"", b".", b"..") for c in name[:-1].split(b"/"))):
            raise ValueError("invalid generation newc name")
        begin = (offset + length + 3) & ~3
        end = begin + size
        offset = (end + 3) & ~3
        if offset > len(data):
            raise ValueError("truncated generation newc record")
        if name == b"TRAILER!!!\0":
            if size or mode:
                raise ValueError("invalid generation newc trailer")
            offset = (offset + 511) & ~511
            if offset > len(data):
                raise ValueError("missing generation newc padding")
            yield None, 0, offset, offset
            return
        yield name[:-1], mode, begin, end
