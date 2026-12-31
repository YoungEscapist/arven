"""Shared guest protocol and atomic publication for both Source Kit launchers."""
import os
from pathlib import Path
import re
import tempfile

import personal


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def answer(serial, step):
    lines = serial.decode("ascii", "replace").splitlines()
    markers = [row for row in lines if row.startswith(("NIT-SOURCE ", "NIT-VARIANT ", "NIT-COMPONENT "))]
    if step.node == "xxd":
        prefix, extra = "NIT-SOURCE ", ""
        detail = "xxd --include passed"
    elif step.node == "header":
        prefix, extra = "NIT-COMPONENT ", ""
        detail = "two verified outputs, C header checked"
    else:
        prefix, extra = "NIT-VARIANT ", f" c_array={int(step.node == 'c')}"
        detail = "selected implementation and alternate rejection verified"
    require(len(markers) == 5 and markers[:3] == [
        "NIT-SOURCE Linux 7.4.0 ninit",
        prefix + "builder uid=1000 gid=1000 nnp=1" + extra,
        prefix + "inspector uid=1001, " + detail,
    ] and markers[4] == prefix + "complete" and "NIXITH-SHUTDOWN" in lines
            and not any(line.startswith("ninit: ") and line.endswith(" failed") for line in lines),
            "incomplete disposable build for " + step.node)
    require(re.fullmatch(prefix + r"nar [0-9a-f]{%d}" % (step.size * 2), markers[3]),
            "malformed guest output for " + step.node)
    return bytes.fromhex(markers[3].split()[-1])


def diagnostic(serial):
    """Keep control codes and raw output payloads out of error reports."""
    lines = (serial or b"")[-8192:].decode("ascii", "replace").splitlines()
    return "\n".join("".join(c for c in row if c.isprintable())[:160]
                     for row in lines[-12:] if " nar " not in row)


def publish_files(target, files):
    with tempfile.TemporaryDirectory(prefix=".nit-results-", dir=target.parent) as tmp:
        stage = Path(tmp) / "results"
        stage.mkdir(mode=0o700)
        for name, data in files.items():
            require(name not in ("", ".", "..") and "/" not in name, "invalid result filename")
            with (stage / name).open("xb") as stream:
                os.fchmod(stream.fileno(), 0o400)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        with personal.directory(stage) as fd:
            os.fsync(fd)
        personal.publish(stage, target)
        with personal.directory(target.parent) as fd:
            os.fsync(fd)
