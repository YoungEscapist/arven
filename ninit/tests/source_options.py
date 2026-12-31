"""Standalone Nith options for the signed, read-only nit planner."""
import os
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

NITH = Path(__file__).resolve().parents[1] / "build/nith"
BASE = '''# параметры сборки
source "plan-demo" {
    system = "aarch64-linux"
    flags = { strict = false # deliberately not in canonical order
              checks = true }
    build_system = "x86_64-linux"
}
'''
HEADER = b"nith-source-options-1\tplan-demo\tx86_64-linux\taarch64-linux\t"


def run(*words, ok=False):
    result = sp.run([NITH, *words], input=b"", capture_output=True, timeout=5)
    assert result.returncode == (0 if ok else 1), result
    if ok:
        assert not result.stderr, result
        return result.stdout
    assert result.stderr and not result.stdout, result
    return result.stderr


with TemporaryDirectory() as directory:
    work = Path(directory)
    source = work / "выбор пакета.nith"

    def compile_text(text, ok=False):
        source.write_text(text)
        result = run("source-options", source, ok=ok)
        assert source.read_text() == text
        return result

    assert compile_text(BASE, True) == HEADER + b"2\nflag\tchecks\t1\nflag\tstrict\t0\n"
    for cmd in (("check", source), ("requests", source), ("requests", "--user", source),
                ("compile", source, work / "plan"), ("system", source, work / "image")):
        run(*cmd)
    assert list(work.iterdir()) == [source]

    empty = BASE.replace("strict = false", "").replace("checks = true", "")
    assert compile_text(empty, True) == HEADER + b"0\n"
    first = "a" * 128
    long = empty.replace("plan-demo", first).replace("flags = {", "flags = { " + first + " = false ")
    assert compile_text(long, True).endswith(f"flag\t{first}\t0\n".encode())
    compile_text(long.replace(first, first + "a"))
    flags = " ".join(f"option-{n:02}=true" for n in range(16))
    valid = empty.replace("flags = {", "flags = { " + flags + " ")
    assert compile_text(valid, True).startswith(HEADER + b"16\n")
    assert b"at most 16" in compile_text(valid.replace(flags, flags + " extra=false"))
    duplicate = BASE.replace("checks = true", "strict = true")
    assert b"repeated source flag strict" in compile_text(duplicate)

    for before, after in (
        ("plan-demo", ""), ("plan-demo", "plan.demo"), ("plan-demo", "../test"),
        ("plan-demo", "_test"), ("plan-demo", "a" * 129),
        ("strict", "s.strict"), ("strict", "_bad"), ("strict", "f" * 129),
        ("false", "0"), ("false", "truefalse"), ("true", '"true"'),
        ("false", "false,"), ("false", "false=1"), ("true", "true extra"),
        ('system = "aarch64-linux"', ""), ('build_system = "x86_64-linux"', ""),
        ("flags = {", 'system = "x86_64-linux" flags = {'),
        ("flags = {", "flags = {} flags = {"), ("flags = {", "flags = ["),
        ('"aarch64-linux"', '"aarch64-linux"other="x"'),
        ("aarch64-linux", "riscv64-linux"), ("x86_64-linux", "../platform"),
        ("flags", "recipe"), ("flags", "index_key"), ("source ", "source"),
    ):
        compile_text(BASE.replace(before, after, 1))
    for text in ("", "# comment", "source", "target boot {}", 'import "other.nith"',
                 BASE + BASE, BASE + 'target boot {}', BASE + "# bad\0",
                 'source "package" { system = "x86_64-linux" build_system = "x86_64-linux" }',
                 "#" * ((1 << 20) + 1)):
        compile_text(text)
    source.write_bytes(b"\xff")
    run("source-options", source)
    source.write_text(BASE)
    (work / "link").symlink_to(source)
    os.mkfifo(work / "pipe")
    for path in (work / "link", work / "pipe", work / "missing", work):
        run("source-options", path)
    run("source-options", source, "extra")
print("PASS standalone source selection and rejection by ordinary Nith entry points")
