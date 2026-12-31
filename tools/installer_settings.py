"""Build the same offline time zone catalog for setup and the installed system."""
import os
from pathlib import Path
import shutil


def catalog():
    source = Path(os.environ.get("TZDATA_ROOT", "/etc/zoneinfo")).resolve(strict=True)
    zones = {"UTC"}
    for table in ("zone1970.tab", "zone.tab"):
        for line in (source / table).read_text().splitlines():
            if line and not line.startswith("#"):
                zones.add(line.split("\t")[2])
    return source, zones


def stage(root, role):
    if role not in ("install", "system"):
        raise ValueError("unexpected installer role")
    source, zones = catalog()
    target = root / "usr/share/zoneinfo"
    target.mkdir(parents=True, exist_ok=True)
    for name in sorted(zones):
        # Bound the zone field independently of the versioned settings record.
        if len(name.encode()) > 39:
            raise ValueError(f"zone name too long for installer settings: {name}")
        parts = name.split("/")
        if not all(part and part not in (".", "..") for part in parts):
            raise ValueError(f"invalid zone name: {name}")
        src = (source / name).resolve(strict=True)
        if not src.is_relative_to(source):
            raise ValueError(f"zone outside tzdata: {name}")
        with src.open("rb") as stream:
            if stream.read(4) != b"TZif":
                raise ValueError(f"invalid zone data: {name}")
        dest = target / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    (target / "zones").write_text("".join(name + "\n" for name in sorted(zones)))
