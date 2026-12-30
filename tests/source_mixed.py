"""Stage the pinned Nixpkgs hello closure alongside the signed xxd-include NAR."""
from pathlib import Path
import os
import subprocess as sp

from source_case import HOST, NAME, ROOT, require
import cache
import image
import local_index
import personal


def stage(work, nit, case, meta, inputs):
    system = case.target.system
    binary, version, path = case.target.binary
    catalogue = ROOT / "configs" / ("console" if system == HOST.system else "arm64") / "catalog.lock"
    # Retain the independent Nixpkgs selection and require the combined
    # catalogue to identify this exact executable on the same architecture.
    original = image.catalogue(catalogue)
    pinned = local_index.lock_for(nit, original, [binary], target=system)
    names = {p.name: p for p in meta.iterdir()}
    single = local_index.lock_for(nit, names, [binary], target=system)
    require(pinned.splitlines()[1:] == single.splitlines()[1:]
            == [f"{binary}\t{version}\t{path}".encode()], "unexpected cached package")
    require(pinned.split(b"\t")[2:4] == single.split(b"\t")[2:4],
            "different catalogue revision or architecture")
    (meta / "binary.lock").write_bytes(single)
    (meta / "source.lock").write_bytes(local_index.lock_for(nit, names, [NAME], target=system))
    (meta / "mixed").write_bytes(b"hello\n")
    one = work / "binary.lock"
    one.write_bytes(pinned)
    options = image.selection(one, work, target=system)
    directory = Path(options[options.index("--metadata") + 1])
    closure = sp.check_output([nit, "closure", *options], text=True, timeout=30)
    archives = cache.archives_for(closure)
    require(len(closure.splitlines()) == 5 and len(archives) == 5,
            "unexpected binary dependency count")
    dest = inputs / "cache"
    (dest / "metadata").mkdir(parents=True)
    (dest / "nar").mkdir()
    with personal.directory(directory) as source:
        for record in closure.splitlines():
            item = Path(record.split("\t", 1)[0]).name
            name = item.split("-", 1)[0] + ".narinfo"
            data = personal.read(source, name, 65536)
            (dest / "metadata" / name).write_bytes(data)
    local = Path(os.environ.get("ARCHIVES", image.nit / "target/archives"))
    with personal.directory(local) as parent, personal.directory("nar", parent) as source:
        for file in archives:
            data = personal.read(source, file.name, 16 << 20)
            (dest / file).write_bytes(data)
