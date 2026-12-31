"""Independent expected bytes for the xxd-header add-on. No key generation."""
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess as sp

from source_case import LAB, MIXED, NAME, REV, digest, dump, field, require, tsv

COMPONENTS = LAB / "components"
ATTRIBUTE = "xxd-header"
ARGS = ("sh", "/input/header")
REASON = "also expose xxd-header INPUT OUTPUT"
PINS = {
    "aarch64-linux": {
        "index": "0qcjbig1538d052gw4jiwfyd7zjwkmbgq8ahjp5rf03fpm5yzjg6",
        "recipe": "1c3785np46wscdybk90qhfdpi7wfv2jq34n76y6zdbz0vxd59v8x"
    },
    "x86_64-linux": {
        "index": "0mb2rxg3fr1zwnr19wbfarvnhpwcpza17jixmqmz433ng9ffzqgc",
        "recipe": "0z9pwc5lvkhxwf7p1xlnxh6l612qhhjwrxdff0xf0glf1kl5277v"
    }
}


@dataclass(frozen=True)
class Header:
    out: str
    builder: bytes
    body: bytes
    env: dict
    index: bytes
    recipe: bytes
    nar: bytes

    @classmethod
    def expected(cls, work: Path, system: str):
        # The input is the reviewed xxd-include output built previously.
        # It is checked against its original signed recipe again before use.
        target = MIXED[system]
        old = (target.fixture / "recipe.tsv").read_bytes()
        rows = [r.split("\t") for r in old.decode("ascii").splitlines()]
        require(rows[0][3:] == [system, system, NAME, "xxd"], "wrong base recipe")
        [node] = [row for row in rows if row[:2] == ["node", "xxd"]]
        base = node[2]
        require(node[3:5] == [target.expected, str(target.size)], "different base output")
        script = (COMPONENTS / "build").read_bytes()
        tool = target.tool
        env = {
            "LC_ALL": "C", "PATH": str(tool / "bin"), "SOURCE_DATE_EPOCH": "1",
            "NX_XXD": base, "NIXITH_SCRIPT_SHA256": digest(script),
            "NIXITH_BASE_NAR_SHA256": target.expected[7:],
        }
        attrs = dict(env, name=ATTRIBUTE + "-0.1", system=system,
                     builder=str(tool / "bin/busybox"), args=list(ARGS))
        encoded = json.dumps(attrs, sort_keys=True, separators=(",", ":"))
        expr = "(builtins.derivation (builtins.fromJSON " + json.dumps(encoded) + ")).outPath"
        out = json.loads(sp.check_output(["nix-instantiate", "--eval", "--readonly-mode", "--store",
                                          "dummy://", "-E", expr], timeout=20))
        require(Path(out).parent == Path("/nix/store") and out.endswith("-xxd-header-0.1"),
                "unexpected header output")
        env["out"] = out
        # Derive the reference independently. The build itself runs in ninit
        # guests. Neither an unverified NAR nor host-generated code gets installed.
        body = (f"#!{tool}/bin/sh\n" 'test "$#" = 2 || exit 2\n'
                f'exec {base}/bin/xxd --include "$@"\n').encode("ascii")
        tree = work / "reference"
        entry = tree / "bin/xxd-header"
        entry.parent.mkdir(parents=True)
        entry.write_bytes(body)
        entry.chmod(0o555)
        reference = dump(tree)
        index = tsv([("nit-index-v1", REV, 3), (system, *target.binary),
                     (system, ATTRIBUTE, "0.1", out), (system, NAME, "0.1", base)])
        recipe = tsv([
            ("nit-source-components-v1", REV, field(index), system, system, NAME, "xxd"),
            ("component", "header", ATTRIBUTE, "header", REASON),
            *rows[1:],
            ("node", "header", out, field(reference), len(reference), "tool", "bin/busybox"),
            ("dep", "tool", "-"), ("dep", "xxd", "-"), ("source", field(script)),
            *(("arg", "-", arg) for arg in ARGS),
            *(("env", key, value) for key, value in sorted(env.items())),
            *(("ref", path) for path in sorted([base, str(tool)])),
        ])
        return cls(out, script, body, env, index, recipe, reference)


def stage_base(root, case, component):
    """Only materialize the previously authenticated tool, never an arbitrary NAR."""
    (root / component.out.lstrip("/")).mkdir()
    (root / "etc/nixith/base").write_text(case.out + "\n")
    base = root / case.out.lstrip("/")
    entry = base / "bin/xxd"
    entry.parent.mkdir()
    folder = str(case.target.tool / "bin")
    entry.write_bytes(f"#!{folder}/sh\nexport PATH={folder}\n".encode() + case.body)
    entry.chmod(0o555)
    require(dump(base) == (root.parent / "result-0" / (case.target.expected[7:] + ".nar")).read_bytes(),
            "staged base does not match the previously verified NAR")


def install_manifest(meta, target, header):
    for kind in ("index", "recipe"):
        for suffix in ("tsv", "pub", "sig"):
            name = kind + "." + suffix
            content = (COMPONENTS / target.system / name).read_bytes()
            if suffix == "tsv":
                require(content == getattr(header, kind), "unexpected component " + kind)
            if suffix == "pub":
                require(digest(content) == PINS[target.system][kind], "untrusted fixture " + kind)
            (meta / name).write_bytes(content)
