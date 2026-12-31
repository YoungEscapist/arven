"""The fixed xxd-include lab recipe. Never convert free-form plan text to commands."""
from dataclasses import dataclass, replace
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


def output_path(env, system, tool):
    # Derive a local experimental store identity without creating a .drv or realising a path.
    attrs = dict(env, name=NAME + "-0.1", system=system, builder=str(tool / "bin/busybox"), args=list(ARGS))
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
class Target:
    system: str
    tool: Path
    fixture: Path
    expected: str
    size: int
    index_key: str
    recipe_key: str
    binary: tuple = ()


HOST = Target(SYSTEM, TOOL, LAB,
              "sha256:0l5d475x3610g4bjggwhg15v4ypapgm411fc79x3ipkh37zq7zxg", 1176,
              "1gin4v7qc0kaybvdi8frpasbg0fixzv932791ibd5jkf6wwsjyhr",
              "15gj6ygdhfhg17jyr0x9bl8c07k5l86s1xlx85imac3pnrz24f9g")
ARM_PIN = json.loads((ROOT / "kernel/arm64-inputs.json").read_text())["arm-busybox"]
ARM = Target("aarch64-linux", Path(ARM_PIN["path"]), LAB / "arm64",
             "sha256:1qz9xyrg3q2r8c4iv816gvfsjbgzdg858kx6vv88swsiab8wbgjs", 1176,
             "0g3gq858c7qyi8m15vfbkfgn6wz728423ca80j98xlbzg5r5rnw7",
             "17yrr0sydvrh1mfs240hhk847qwzc5wgv6m8p66x9y8lg0k8d7kj")


# Independent keys for the two-package catalogues. Each new recipe signature
# binds the extended catalogue without changing the existing builder or output.
MIXED = {
    HOST.system: replace(
        HOST, fixture=LAB / "mixed" / HOST.system,
        binary=("hello", "2.12.3", "/nix/store/s8pga4pj15p7yhx2ksgcy12rif9xqbrc-hello-2.12.3"),
        index_key="0m39d43d83w1sgx1qpilwiihhdwc6ya39ic6x9cjh0ayvxzi9f4p",
        recipe_key="0wd7r8y830clviqfwhlx4iavvhwpjp11xl9n6s72aw799ddx7hk9"),
    ARM.system: replace(
        ARM, fixture=LAB / "mixed" / ARM.system,
        binary=("hello", "2.12.3", "/nix/store/b318wvblm7d6g1w0srl85di4jx9w2an3-hello-2.12.3"),
        index_key="18apvvh53w018imw2v03akmjjwg69k8dm0358ww428ii6cknribf",
        recipe_key="0qdhdb497k38jy0708m8wvgi1wlslqy496x8niq9ysw6h5z6avgm"),
}


def tool_input(target, tree):
    nar = dump(tree)
    if target in (HOST, MIXED[HOST.system]):
        require(len(nar) == NAR_SIZE and hashlib.sha256(nar).hexdigest() == NAR_SHA256,
                "unexpected BusyBox input")
    else:
        require(target in (ARM, MIXED[ARM.system]) and len(nar) == 1741568
                and field(nar) == ARM_PIN["nar"],
                "unexpected aarch64-linux BusyBox input")
    return nar


@dataclass(frozen=True)
class Case:
    target: Target
    tree: Path
    out: str
    builder: bytes
    body: bytes
    nar: bytes
    env: dict

    @classmethod
    def load(cls, target=HOST, *, tree=TOOL):
        builder = (LAB / "build").read_bytes()
        body = source()
        nar = tool_input(target, tree)
        env = {
            "LC_ALL": "C", "PATH": str(target.tool / "bin"), "SOURCE_DATE_EPOCH": "1",
            "NIXITH_SCRIPT_SHA256": digest(builder), "NIXITH_BODY_SHA256": digest(body),
            "NIXITH_TOOL_NAR_SHA256": digest(nar),
        }
        out = output_path(env, target.system, target.tool)
        return cls(target, tree, out, builder, body, nar, dict(env, out=out))

    def inputs(self, path):
        path.mkdir()
        (path / (digest(self.nar) + ".nar")).write_bytes(self.nar)
        for data in (self.builder, self.body):
            (path / digest(data)).write_bytes(data)

    def metadata(self, expected, size):
        system, tool = self.target.system, self.target.tool
        packages = [(system, NAME, "0.1", self.out)]
        if self.target.binary:
            packages.insert(0, (system, *self.target.binary))
        index = tsv([("nit-index-v1", REV, len(packages)), *packages])
        recipe = tsv([
            ("nit-source-v1", REV, field(index), system, system, NAME, "xxd"),
            ("node", "tool", tool, field(self.nar), len(self.nar), "-", "-"),
            ("ref", tool),
            ("node", "xxd", self.out, expected, size, "tool", "bin/busybox"),
            ("dep", "tool", "-"),
            ("source", field(self.builder)), ("source", field(self.body)),
            *(("arg", "-", arg) for arg in ARGS),
            *(("env", key, value) for key, value in sorted(self.env.items())),
            ("ref", tool),
        ])
        return index, recipe

    def plan(self, expected, size):
        system, tool = self.target.system, self.target.tool
        index, recipe = self.metadata(expected, size)
        return tsv([
            ("nit-source-plan-v1", REV, field(index), field(recipe), system, system, NAME),
            ("node", "tool", "cached-nar", tool, field(self.nar), len(self.nar)),
            ("ref", "tool", tool),
            ("node", "xxd", "plan-build", self.out, expected, size),
            ("ref", "xxd", tool),
            ("dep", "xxd", "tool"), ("builder", "xxd", tool / "bin/busybox"),
            ("source", "xxd", "verified", field(self.builder)),
            ("source", "xxd", "verified", field(self.body)),
            *(("arg", "xxd", arg) for arg in ARGS),
            *(("env", "xxd", key, value) for key, value in sorted(self.env.items())),
        ])


def cli(nit, meta, inputs, system=SYSTEM, *, package=NAME):
    return [nit, "source-plan", "--index", meta / "index.tsv", "--index-key", meta / "index.pub",
            "--index-signature", meta / "index.sig", "--recipe", meta / "recipe.tsv",
            "--recipe-key", meta / "recipe.pub", "--recipe-signature", meta / "recipe.sig",
            "--build-system", system, "--system", system, "--package", package, "--inputs", inputs]
