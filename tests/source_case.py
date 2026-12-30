"""The fixed xxd-include lab recipe. Never convert free-form plan text to commands."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess as sp
import sys

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "tests/source"
sys.path.insert(0, str(ROOT / "tools"))
from local_index import digest  # noqa: E402

SYSTEM = "x86_64-linux"
NAME = "xxd-include"
REV = "1fbe61b5b2777efca71359c92e61e1a638760997"
TREE = Path("/nix/store/f6m1z1j3pnf9kn1v4xdj7mp9q60zq99p-source")
SOURCE = "pkgs/by-name/li/libvmaf/xxd.nix"
SOURCE_SHA256 = "5cc0148ecd7253c11f71c91f0363854185a2fb60559b8cb5acb9461790e263b8"
TOOL = Path("/nix/store/skrwhysdaa4sbjf1k19rv94pdfnb096f-busybox-static-x86_64-unknown-linux-musl-1.37.0")
BUILDER = TOOL / "bin/busybox"
ARGS = ("sh", "/input/build", "/input/xxd")
FILES = ("index.tsv", "index.sig", "index.pub", "recipe.tsv", "recipe.sig", "recipe.pub")
NAR_SIZE = 1495048
NAR_SHA256 = "452982e2caa88ad65022688da3ae342895789b8626a12e7a4f1cbc595a5c2a77"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def field(data):
    return "sha256:" + digest(data)


def dump(path):
    return sp.check_output(["nix-store", "--store", "dummy://", "--dump", path], timeout=30)


def source():
    """Evaluate the exact reviewed Nix function with a non-building writeShellScriptBin."""
    raw = (TREE / SOURCE).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == SOURCE_SHA256, "unreviewed Nixpkgs script")
    expr = "((" + raw.decode() + ") { writeShellScriptBin = name: text: { inherit name text; }; })"
    value = json.loads(sp.check_output([
        "nix", "--extra-experimental-features", "nix-command", "--offline", "--store", "dummy://",
        "eval", "--json", "--expr", expr], timeout=20))
    require(value["name"] == "xxd", "expected xxd in the pinned source")
    return value["text"].encode()


def output_path(env):
    # Derive a local experimental store identity without creating a .drv or realising a path.
    attrs = dict(env, name=NAME + "-0.1", system=SYSTEM, builder=str(BUILDER), args=list(ARGS))
    encoded = json.dumps(attrs, sort_keys=True, separators=(",", ":"))
    expression = "(builtins.derivation (builtins.fromJSON " + json.dumps(encoded) + ")).outPath"
    path = json.loads(sp.check_output(["nix-instantiate", "--eval", "--readonly-mode", "--store",
                                       "dummy://", "-E", expression], timeout=20))
    require(Path(path).parent == Path("/nix/store") and path.endswith("-xxd-include-0.1"),
            "unexpected xxd output path")
    return path


def tsv(rows):
    return "".join("\t".join(map(str, row)) + "\n" for row in rows).encode("ascii")


@dataclass(frozen=True)
class Case:
    out: str
    builder: bytes
    body: bytes
    nar: bytes
    env: dict

    @classmethod
    def load(cls):
        builder = (LAB / "build").read_bytes()
        body = source()
        nar = dump(TOOL)
        require(len(nar) == NAR_SIZE and hashlib.sha256(nar).hexdigest() == NAR_SHA256,
                "unexpected BusyBox input")
        env = {
            "LC_ALL": "C", "PATH": str(TOOL / "bin"), "SOURCE_DATE_EPOCH": "1",
            "NIXITH_SCRIPT_SHA256": digest(builder), "NIXITH_BODY_SHA256": digest(body),
            "NIXITH_TOOL_NAR_SHA256": digest(nar),
        }
        out = output_path(env)
        return cls(out, builder, body, nar, dict(env, out=out))

    def inputs(self, path):
        path.mkdir()
        (path / (digest(self.nar) + ".nar")).write_bytes(self.nar)
        for data in (self.builder, self.body):
            (path / digest(data)).write_bytes(data)

    def metadata(self, expected, size):
        index = tsv([("nit-index-v1", REV, 1), (SYSTEM, NAME, "0.1", self.out)])
        recipe = tsv([
            ("nit-source-v1", REV, field(index), SYSTEM, SYSTEM, NAME, "xxd"),
            ("node", "tool", TOOL, field(self.nar), len(self.nar), "-", "-"),
            ("ref", TOOL),
            ("node", "xxd", self.out, expected, size, "tool", "bin/busybox"),
            ("dep", "tool", "-"),
            ("source", field(self.builder)), ("source", field(self.body)),
            *(("arg", "-", arg) for arg in ARGS),
            *(("env", key, value) for key, value in sorted(self.env.items())),
            ("ref", TOOL),
        ])
        return index, recipe

    def plan(self, expected, size):
        index, recipe = self.metadata(expected, size)
        return tsv([
            ("nit-source-plan-v1", REV, field(index), field(recipe), SYSTEM, SYSTEM, NAME),
            ("node", "tool", "cached-nar", TOOL, field(self.nar), len(self.nar)),
            ("ref", "tool", TOOL),
            ("node", "xxd", "plan-build", self.out, expected, size),
            ("ref", "xxd", TOOL),
            ("dep", "xxd", "tool"), ("builder", "xxd", BUILDER),
            ("source", "xxd", "verified", field(self.builder)),
            ("source", "xxd", "verified", field(self.body)),
            *(("arg", "xxd", arg) for arg in ARGS),
            *(("env", "xxd", key, value) for key, value in sorted(self.env.items())),
        ])


def cli(nit, meta, inputs):
    return [nit, "source-plan", "--index", meta / "index.tsv", "--index-key", meta / "index.pub",
            "--index-signature", meta / "index.sig", "--recipe", meta / "recipe.tsv",
            "--recipe-key", meta / "recipe.pub", "--recipe-signature", meta / "recipe.sig",
            "--build-system", SYSTEM, "--system", SYSTEM, "--package", NAME, "--inputs", inputs]
