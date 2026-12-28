"""Resolve a package lock into a canonical plan without running a job."""
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

build = Path(__file__).resolve().parents[1] / "build"
nith = build / "nith"
# The ripgrep selection emitted by nit lock for the small x86_64-linux index.
revision = "1fbe61b5b2777efca71359c92e61e1a638760997"
digest = "sha256:0kkpsq249agsm7gm2nswkshx9rsg9c2059prp6jwpnz14pqdljip"
store = "/nix/store/y6aiwsx3n0z6nnbg0bcmg3dz9va2sd5p-ripgrep-15.2.0"
header = f"nit-lock-v1\tnit-index-v1\t{revision}\tx86_64-linux\t{digest}\t"
row = f"ripgrep\t15.2.0\t{store}\n"
sample = header + "1\n" + row
packages = 'packages "nit.lock" "x86_64-linux"'
graph = 'import "parts/service.nith"\ntarget boot { requires = [probe] }\n'
service = '''service probe {
    type = oneshot
    exec = ["pkg:ripgrep/rg", "-n", "pkg:literal/not-expanded"]
    stop_exec = ["pkg:ripgrep/rg", "--help"]
}'''


def run(*args, errors=(), path="", stdin=None):
    proc = sp.run(args, capture_output=True, timeout=5, text=True, input=stdin,
                  env={"PATH": str(path)})
    assert proc.returncode == (1 if errors else 0), (args, proc)
    for expected in errors:
        assert expected in proc.stderr, (args, expected, proc.stderr)
    return proc.stdout


with tempfile.TemporaryDirectory() as work:
    parent = Path(work)
    project = parent / "project"
    (project / "parts").mkdir(parents=True)
    entry, module = project / "system.nith", project / "parts/service.nith"
    lock = project / "nit.lock"
    lock.write_text(sample)
    module.write_text(service)
    entry.write_text(graph + packages)  # No declaration ordering dependency.
    flat = project / "flat.nith"
    flat.write_text(service.replace("pkg:ripgrep/rg", store + "/bin/rg") +
                    "\ntarget boot { requires = [probe] }")
    # An additional selected package does not affect a unit that only uses rg.
    fd = "/nix/store/jc2wy5cycb0jal6zmsnv9s5w9y6vg05g-fd-10.5.2"
    multi = project / "parts/multi.lock"
    multi.write_text(header + f"2\nfd\t10.5.2\t{fd}\n" + row)
    (project / "alias").symlink_to(multi)
    alias = project / "alias.nith"
    alias.write_text(packages.replace("nit.lock", "alias") + "\n" + graph)

    subset = project / "subset.nith"
    from_multi = packages.replace("nit.lock", "parts/multi.lock")
    subset.write_text(from_multi + " # choose one root\n [ripgrep]\n" + graph)

    optional = project / "optional.nith"
    optional.write_text(from_multi + " [ripgrep] optional [fd]\n" + graph)

    # An executable called rg earlier in PATH must have no effect.
    fake = parent / "rg"
    fake.write_text('#!/bin/sh\n: > "$0.called"\n')
    fake.chmod(0o700)
    for src, path in [(entry, ""), (alias, parent), (flat, ""), (subset, ""), (optional, parent)]:
        out = parent / src.stem
        run(nith, "compile", src, out, path=path)
        run(build / "ninit", "--check", out)
    assert not (parent / "rg.called").exists()
    for name in ("plan", "dispatch"):
        data = (parent / "system" / name).read_bytes()
        assert data == (parent / "alias" / name).read_bytes() == (parent / "flat" / name).read_bytes()
        assert data == (parent / "subset" / name).read_bytes()
        assert data == (parent / "optional" / name).read_bytes()
    assert run(nith, "diff", subset, optional) == run(nith, "plan", subset, optional) == ""
    if os.getenv("ENGINE"):
        out = parent / "optional"
        sp.run([sys.executable, build.parent / "ninit/verify.py", os.environ["ENGINE"], out / "plan"],
               timeout=130, check=True)
        assert (out / "dispatch").read_bytes() == (parent / "subset/dispatch").read_bytes()
        run(build / "ninit", "--check", out)
    assert run(nith, "diff", entry, flat) == run(nith, "plan", entry, flat) == ""

    # The marker is contextual. Names beginning with "optional" stay valid.
    (project / "named.lock").write_text(sample.replace("\nripgrep\t", "\noptional-test\t"))
    named = project / "named.nith"
    named.write_text(packages.replace("nit.lock", "named.lock") + " [optional-test]\n" +
                     service.replace("probe", "optional-test").replace("pkg:ripgrep/", "pkg:optional-test/") +
                     "\ntarget boot { requires = [optional-test] }")
    run(nith, "check", named)

    # A separate target platform does not depend on the compiler host.
    arm = project / "arm.nith"
    arm.write_text(graph + 'packages "arm.lock" "aarch64-linux"')
    arm_store = "/nix/store/n5p0pvhidbifrjq092rq1jbcdy4r8al1-ripgrep-15.2.0"
    (project / "arm.lock").write_text(sample.replace("x86_64", "aarch64").replace(store, arm_store))
    assert run(nith, "diff", entry, arm) == "~ probe\n"
    assert run(nith, "plan", entry, arm) == (
        "stop boot\nstop probe\nrescan\nstart probe\nstart boot\n"
    )

    arm_fd = "/nix/store/34cg3nlln800adglgsb1jh67c009i51f-fd-10.5.2"
    (project / "arm.lock").write_text(multi.read_text().replace("x86_64", "aarch64")
                                      .replace(store, arm_store).replace(fd, arm_fd))
    arm.write_text(arm.read_text() + " [ripgrep] optional [fd]")
    assert run(nith, "diff", entry, arm) == "~ probe\n"

    def reject(source, *errors):
        entry.write_text(source)
        dest = parent / "failed"
        run(nith, "compile", entry, dest, path=parent, errors=errors)
        assert not dest.exists()

    for choice, error in [
        ("[]", "empty package selection"), ("[ripgrep, ripgrep]", "duplicate package selection"),
        ("[ripgrep, unknown]", 'package "unknown" absent from lock'),
        ("[ripgrep, bad.name]", "invalid package name"), ("[_fd]", "invalid package name"),
        ('["ripgrep"]', "expected a name"), ("[ripgrep,]", "expected a name"),
        ("optional [fd]", "optional requires an explicit package list"),
        ("[] optional [fd]", "empty package selection"),
        ("[ripgrep] optional", "expected a list after 'optional'"),
        ("[ripgrep] optional []", "empty optional package selection"),
        ("[ripgrep] optional [fd] optional [other]", "repeated 'optional'"),
        ("[ripgrep] optional [fd, fd]", "duplicate optional package selection"),
        ("[ripgrep] optional [ripgrep]", "both required and optional"),
        ("[ripgrep] optional [bad.name]", "invalid optional package name"),
        ("[ripgrep] optional [missing]", 'package "missing" absent from lock'),
        ("[ripgrep] optional [fd,]", "expected a name"),
        ("[ripgrep] optionals [fd]", "expected 'import'"),
        ("[ripgrep] optional-test [fd]", "expected 'import'"),
        ("[ripgrep] optional [fd] more", "expected 'import'"),
    ]:
        reject(graph + from_multi + " " + choice, "system.nith:3:", error)
    reject(graph + from_multi + " [fd]", "service.nith:1:1", 'exec: package "ripgrep" absent')
    reject(graph + from_multi + " [fd] optional [ripgrep]", "service.nith:1:1",
           'exec: package "ripgrep" is in the catalogue but missing from the boot list',
           "Move it from optional to the first package list")
    module.write_text(service.replace('stop_exec = ["pkg:ripgrep/rg"', 'stop_exec = ["pkg:fd/fd"'))
    reject(graph + from_multi + " [ripgrep]", "service.nith:1:1", 'stop_exec: package "fd" absent')
    reject(graph + from_multi + " [ripgrep] optional [fd]", "service.nith:1:1",
           'stop_exec: package "fd" is in the catalogue but missing from the boot list',
           "Move it from optional to the first package list")
    module.write_text(service)
    multi.write_text(multi.read_text().replace(fd, "/not-a-store-path"))
    reject(graph + from_multi + " [ripgrep]", "multi.lock", "invalid package at line 2")

    reject(graph, "service.nith:1:1", "requires a packages declaration")
    reject(graph + packages + "\n" + packages, "duplicate packages", "system.nith:3:1", "system.nith:4:1")
    reject(graph + 'packages "nit.lock"', "expected a quoted argument")
    reject(graph + packages.replace("x86_64", "aarch64"), "platform mismatch")
    reject(graph + packages.replace("x86_64", "other"), "unsupported package platform")
    run(nith, "check", "/dev/stdin", stdin=packages, errors=["file entry point"])
    module.write_text(packages + "\n" + service)
    reject(graph, "service.nith:1:1", "file entry point")

    for bad in ["pkg:", "pkg:/rg", "pkg:./rg", "pkg:ripgrep", "pkg:ripgrep/",
                "pkg:ripgrep/.", "pkg:ripgrep/..", "pkg:ripgrep/../rg", "pkg:ripgrep//rg",
                "pkg:ripgrep/bin/rg", r"pkg:ripgrep/..\\rg", "pkg:ripgrep/" + "a" * 256]:
        module.write_text(service.replace("pkg:ripgrep/rg", bad, 1))
        reject(graph + packages, "service.nith:1:1", "exec:", "single filename")
    module.write_text(service.replace("pkg:ripgrep/rg", "rg", 1))
    reject(graph + packages, "absolute executable path")
    module.write_text(service.replace('stop_exec = ["pkg:ripgrep/rg"', 'stop_exec = ["pkg:fd/fd"'))
    reject(graph + packages, "stop_exec:", "absent from lock")
    module.write_text(service)

    outside = parent / "outside.lock"
    outside.write_text(sample)
    (project / "escape").symlink_to(outside)
    os.mkfifo(project / "fifo")
    for name, message in [("", "relative lock path"), (str(lock), "relative lock path"),
                          ("../outside.lock", "escapes project root"), ("escape", "escapes project root"),
                          ("parts", "regular file"), ("fifo", "regular file"), ("missing", "missing")]:
        reject(graph + packages.replace("nit.lock", name), "system.nith:3:1", message)

    for bad, message in [
        (sample.replace("nit-lock-v1", "nit-lock-v2"), "header"),
        (sample.replace("nit-index-v1", "other"), "header"),
        (sample.replace(revision, revision.upper()), "revision"),
        (sample.replace(digest, digest.replace(":0", ":2")), "index hash"),
        (sample.replace(digest, digest[:-1] + "e"), "index hash"),
        (header + "01\n" + row, "package count"),
        (header + "0\n", "package count"),
        (header + "2\n" + row, "package count"),
        (header + "2\n" + row * 2, "duplicate"),
        (header + "2\n" + row + "fd\t1\t" + store + "\n", "unordered"),
        (header + "2\n" + row + "unused\t1\t/etc\n", "line 3"),
        (sample.replace("15.2.0\t", "1\t2\t"), "three fields"),
        (sample.replace("15.2.0\t", "../\t"), "line 2"),
        (sample.replace("y6ai", "e6ai"), "line 2"),
        (sample.replace(store, store + "/../escape"), "line 2"),
        (sample.replace("\n", "\r\n"), "line 2"),
        (sample.rstrip(), "final LF"), ("x" * (2**20 + 1), "exceeds 1 MiB"),
    ]:
        lock.write_text(bad)
        reject(graph + packages, "nit.lock", message)

print("Nith package references, PATH independence, project boundaries and lock validation passed")
