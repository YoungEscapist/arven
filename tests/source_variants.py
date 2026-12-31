"""Independent reference for two signed outputs of the xxd-render command."""
from dataclasses import dataclass
from itertools import product
import json
from pathlib import Path
import subprocess as sp

from source_case import LAB, MIXED, REV, digest, dump, field, require, tsv

VARIANTS = LAB / "variants"
NAME = "xxd-render"
ALT = "xxd-render-c"
FLAG = "c_array"
REASON = "write a C array instead of a compact hex string"
ARGS = ("sh", "/input/render")
PINS = {
    "aarch64-linux": {
        "index": "0dkd642c7543ij34mf8gyai3gjxhd4702ny2sa4nq24il4ghapxb",
        "recipe": "0z6g6nhrjf424qqzcjrvnqchgkdfw0kr5vv16p59z0icdk4h50w8",
    },
    "x86_64-linux": {
        "index": "1nzbw0z2lcj580ajn9dkp1r1d7g1wpfqg7a3g2psm60sm38k72ic",
        "recipe": "0hqrq41v33997d4vvzvyf4f6zyl78qap6bgy7d1shgvbl6apfl1l",
    },
}


def oracle(binary):
    rows = sp.check_output([binary], stdin=sp.DEVNULL, timeout=10)
    expected = {(flag, base, alt): int(base == 1 - flag and alt == flag)
                for flag, base, alt in product((0, 1), repeat=3)}
    want = "".join(f"{f} {b} {a} {v}\n" for (f, b, a), v in expected.items()).encode("ascii")
    require(rows == want, "unexpected Rattle selection table")
    return {tuple(row[:3]): row[3] for row in (list(map(int, line.split())) for line in rows.splitlines())}


@dataclass(frozen=True)
class Output:
    enabled: bool
    attr: str
    node: str
    out: str
    builder: bytes
    env: dict
    nar: bytes

    @classmethod
    def expected(cls, work, target, base, enabled):
        attr, node = (ALT, "c") if enabled else (NAME, "hex")
        script = (VARIANTS / "build").read_bytes()
        folder = target.tool / "bin"
        env = {
            "LC_ALL": "C", "PATH": str(folder), "SOURCE_DATE_EPOCH": "1",
            "NIXITH_SCRIPT_SHA256": digest(script), "NX_C_ARRAY": str(int(enabled)),
        }
        if enabled:
            env.update(NX_XXD=base, NIXITH_BASE_NAR_SHA256=target.expected[7:])
        attrs = dict(env, name=attr + "-0.1", system=target.system,
                     builder=str(folder / "busybox"), args=list(ARGS))
        encoded = json.dumps(attrs, sort_keys=True, separators=(",", ":"))
        expr = "(builtins.derivation (builtins.fromJSON " + json.dumps(encoded) + ")).outPath"
        out = json.loads(sp.check_output(["nix-instantiate", "--eval", "--readonly-mode", "--store",
                                          "dummy://", "-E", expr], timeout=20))
        require(Path(out).parent == Path("/nix/store") and out.endswith("-" + attr + "-0.1"),
                "unexpected variant output")
        env["out"] = out
        # A local byte reference, never used as an installed executable.
        body = (f"#!{folder}/sh\n"
                'test "$#" = 2 || exit 2\n'
                'case "$1" in -*|*\\\\*) exit 2;; esac\n'
                'test -f "$1" && test -r "$1" || exit 1\n'
                'test ! "$1" -ef "$2" || exit 1\n')
        if enabled:
            body += f'exec {base}/bin/xxd --include "$@"\n'
        else:
            body += f"exec {folder}/hexdump -ve '1/1 \"%02x\"' <\"$1\" >\"$2\"\n"
        tree = work / ("reference-" + node)
        entry = tree / "bin" / NAME
        entry.parent.mkdir(parents=True)
        entry.write_bytes(body.encode("ascii"))
        entry.chmod(0o555)
        return cls(enabled, attr, node, out, script, env, dump(tree))

    def rows(self, tool, base):
        dependencies = ["tool", "xxd"] if self.enabled else ["tool"]
        references = [str(tool), base] if self.enabled else [str(tool)]
        return [
            ("node", self.node, self.out, field(self.nar), len(self.nar), "tool", "bin/busybox"),
            *(("dep", dep, "-") for dep in dependencies),
            ("source", field(self.builder)), *(("arg", "-", arg) for arg in ARGS),
            *(("env", key, value) for key, value in sorted(self.env.items())),
            *(("ref", path) for path in sorted(references)),
        ]


@dataclass(frozen=True)
class Pair:
    plain: Output
    array: Output
    index: bytes
    recipe: bytes

    @classmethod
    def expected(cls, work, system):
        target = MIXED[system]
        old = (target.fixture / "recipe.tsv").read_bytes()
        rows = [r.split("\t") for r in old.decode("ascii").splitlines()]
        require(rows[0][3:] == [system, system, "xxd-include", "xxd"], "wrong parent recipe")
        [node] = [row for row in rows if row[:2] == ["node", "xxd"]]
        base = node[2]
        require(node[3:5] == [target.expected, str(target.size)], "different parent output")
        plain, array = (Output.expected(work, target, base, flag) for flag in (False, True))
        index = tsv([("nit-index-v1", REV, 3), (system, *target.binary),
                     (system, NAME, "0.1", plain.out), (system, ALT, "0.1", array.out)])
        recipe = tsv([
            ("nit-source-variants-v1", REV, field(index), system, system, NAME, plain.node),
            ("variant", FLAG, ALT, array.node, REASON), *rows[1:],
            *plain.rows(target.tool, base), *array.rows(target.tool, base),
        ])
        return cls(plain, array, index, recipe)

    def install(self, meta, system):
        for kind in ("index", "recipe"):
            for suffix in ("tsv", "pub", "sig"):
                name = kind + "." + suffix
                data = (VARIANTS / system / name).read_bytes()
                if suffix == "tsv":
                    require(data == getattr(self, kind), "unexpected variant " + kind)
                if suffix == "pub":
                    require(digest(data) == PINS[system][kind], "untrusted fixture " + kind)
                (meta / name).write_bytes(data)
