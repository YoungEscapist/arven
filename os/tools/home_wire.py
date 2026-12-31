"""Validate demo home snapshots as bounded byte strings. Never extract guest paths."""
import hashlib
import re
import struct

if __package__:
    from .home_store import MAX
else:
    from home_store import MAX


MAGIC = b"NXHOME1\n"
DONE = b"NIXITH-HOME-DONE\n"
SKIPPED = b"NIXITH-HOME-SKIP\n" + DONE
HEADER = re.compile(rb"NIXITH-HOME-1\t([1-9][0-9]{0,7})\t([0-9a-f]{64})")
LIMIT = MAX + 128


def _scan(data, *, want_profile=False):
    """Check all records before returning the single optional, fixed-name draft."""
    draft = None
    if not 12 <= len(data) <= MAX or not data.startswith(MAGIC):
        raise ValueError("invalid home snapshot header or size")
    count, = struct.unpack_from(">I", data, 8)
    if count > 512:
        raise ValueError("home snapshot exceeds 512 entries")
    offset, previous = 12, b""
    folders = {b""}
    for _ in range(count):
        if offset + 7 > len(data):
            raise ValueError("truncated home entry")
        kind, length, size = struct.unpack_from(">BHI", data, offset)
        offset += 7
        if not 1 <= length <= 1024 or offset + length + size > len(data):
            raise ValueError("invalid home entry lengths")
        path = data[offset:offset + length]
        offset += length + size
        parts = path.split(b"/")
        if (len(parts) > 16 or any(p in (b"", b".", b"..") or len(p) > 255 for p in parts)
                or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in path.decode("utf-8"))
                or path <= previous or path.rpartition(b"/")[0] not in folders):
            raise ValueError("invalid, duplicate or unparented home entry")
        if kind not in (0, 1, 2) or (kind == 0 and size) or (
                path == b"services.nith" and (kind == 0 or size > 2 << 20)):
            raise ValueError("invalid home record type or length")
        if kind == 0:
            folders.add(path)
        elif want_profile and path == b"profile.nith":
            if size > 2 << 20:
                raise ValueError("the saved profile.nith exceeds 2 MiB")
            draft = data[offset - size:offset]
        previous = path
    if offset != len(data):
        raise ValueError("trailing bytes in home snapshot")
    return count, draft


def validate(data):
    return _scan(data)[0]


def profile(data):
    """Return only the top-level profile.nith bytes, never a guest filename."""
    _, draft = _scan(data, want_profile=True)
    if draft is None:
        raise ValueError("no regular profile.nith in this generation")
    return draft


def unpack(message):
    if message == SKIPPED:
        return None
    if not message or len(message) > LIMIT:
        raise ValueError("missing or oversized home transfer")
    header, separator, body = message.partition(b"\n")
    match = HEADER.fullmatch(header)
    if not separator or match is None:
        raise ValueError("invalid home transfer header")
    size = int(match[1])
    if size > MAX or body[size:] != DONE:
        raise ValueError("incomplete home transfer, use off to finish")
    payload = body[:size]
    if hashlib.sha256(payload).hexdigest().encode("ascii") != match[2]:
        raise ValueError("home transfer checksum mismatch")
    validate(payload)
    return payload


def receive(stream):
    message = bytearray()
    while chunk := stream.recv(65536):
        if len(message) + len(chunk) > LIMIT:
            raise ValueError("home transfer is too large")
        message.extend(chunk)
    return unpack(bytes(message))
