"""One Nith entry point describes a reproducible system export."""
from pathlib import Path
import subprocess as sp
import tempfile

build = Path(__file__).resolve().parents[1] / "build"
lock = ("nit-lock-v1\tnit-index-v1\t" + "0" * 40 + "\tx86_64-linux\tsha256:"
        + "0" * 52 + "\t1\nprobe\t1\t/nix/store/" + "a" * 32 + "-probe\n")
base = '''
system {
    hostname = "test-host"
    init = ninit
    desktop = console
    etc = ["motd", "app/config"]
}
packages "nit.lock" "x86_64-linux"
import "services.nith"
'''


def export(entry, out, error=None):
    p = sp.run([build / "nith", "system", entry, out], text=True,
               capture_output=True, timeout=5)
    assert p.returncode == int(error is not None), (p, error)
    if error:
        assert error in p.stderr, (p, error)


with tempfile.TemporaryDirectory() as work:
    src = Path(work) / "system"
    (src / "etc/app").mkdir(parents=True)
    (src / "etc/motd").write_text("Welcome\n")
    (src / "etc/app/config").write_bytes(b"one\0two\n")
    (src / "nit.lock").write_text(lock)
    services = src / "services.nith"
    services.write_text('service app { exec = ["pkg:probe/program"] }\n'
                        'target boot { requires = [app] }\n')
    entry = src / "entry"
    for init in ("ninit", "dinit"):
        dest = src / init
        entry.write_text(base.replace("= ninit", f"= {init}"))
        export(entry, dest)
        assert (dest / "nit.lock").read_text() == lock
        assert (dest / "etc/hostname").read_text() == "test-host\n"
        assert (dest / "etc/app/config").read_bytes() == b"one\0two\n"
        assert (dest / "etc/motd").read_text() == "Welcome\n"
        assert f"init\t{init}\n" in (dest / "settings").read_text()
        assert "-probe/bin/program\n" in (dest / "settings").read_text()
        if init == "ninit":
            sp.run([build / "ninit", "--check", dest / "services"], check=True, timeout=5)
        else:
            assert (dest / "services/boot").is_file()
        export(entry, dest, "File exists")
        assert (dest / "nit.lock").read_text() == lock
    for profile in ("iwc", "dwr-rattle"):
        dest = src / profile
        entry.write_text(base.replace("desktop = console", "desktop = " + profile))
        export(entry, dest)
        assert f"desktop\t{profile}\n" in (dest / "settings").read_text()
        sp.run([build / "ninit", "--check", dest / "services"], check=True, timeout=5)
    # The projected lock has the same bytes as a directly pinned selection.
    # Omitting the list, specifying all names and reversing them are equivalent.
    extra = "tool\t2\t/nix/store/" + "b" * 32 + "-tool\n"
    pair = lock.replace("\t1\nprobe", "\t2\nprobe") + extra
    catalog = pair.replace("\t2\nprobe", "\t3\nprobe") + "viewer\t3\t/nix/store/" + "c" * 32 + "-viewer\n"
    (src / "catalog.lock").write_text(catalog)
    for index, (selection, expected) in enumerate((
        ("", catalog), (" [viewer, tool, probe]", catalog),
        (" [probe, tool]", pair), (" [tool, probe]", pair), (" [probe]", lock),
        (" [probe] optional [viewer, tool]", lock),
        (" [probe] optional [tool, viewer]", lock), (" [probe] optional [tool]", lock),
        (" [probe, tool] optional [viewer]", pair),
    )):
        dest = src / f"selection-{index}"
        entry.write_text(base.replace('"nit.lock" "x86_64-linux"',
                                      '"catalog.lock" "x86_64-linux"' + selection))
        export(entry, dest)
        assert (dest / "nit.lock").read_bytes() == expected.encode()
        assert (dest / "services/plan").read_bytes() == (src / "ninit/services/plan").read_bytes()
        assert (dest / "services/dispatch").read_bytes() == (src / "ninit/services/dispatch").read_bytes()
        assert (dest / "settings").read_bytes() == (src / "ninit/settings").read_bytes()
    # Optional names never become programs in a service backend or active lock.
    personal = base.replace('"nit.lock" "x86_64-linux"',
                            '"catalog.lock" "x86_64-linux" [probe] optional [viewer, tool]')
    entry.write_text(personal.replace("= ninit", "= dinit"))
    dinit = src / "dinit-optional"
    export(entry, dinit)
    assert (dinit / "nit.lock").read_bytes() == lock.encode()
    assert (dinit / "services/app").read_bytes() == (src / "dinit/services/app").read_bytes()
    entry.write_text(personal.replace("[viewer, tool]", "[unknown]"))
    export(entry, src / "reject", 'package "unknown" absent from lock')
    assert not (src / "reject").exists()
    assert (src / "catalog.lock").read_bytes() == catalog.encode()

    outside = src.parent / "outside"
    outside.write_bytes(b"OUTSIDE")
    (src / "etc/alias").symlink_to(outside)
    for old, new, msg in [
        ("test-host", "invalid host", "hostname"),
        ("test-host", "-bad", "hostname"),
        ("= ninit", "= unsupported", "init"),
        ("console", "unknown", "desktop"),
        ("motd", "alias", "escapes project root"),
        ("motd", "hostname", "reserved"),
        ("motd", "app/config", "reserved"),
        ("motd", "../nit.lock", "reserved"),
        ("motd", "/tmp/file", "reserved"),
        ("motd", "a//b", "reserved"),
        ("desktop = console", "init = dinit", "duplicate system field"),
        ("desktop = console", "magic = true", "unknown system field"),
    ]:
        entry.write_text(base.replace(old, new))
        export(entry, src / "reject", msg)
        assert not (src / "reject").exists()
    entry.write_text(base.replace("= ninit", "= dinit"))
    for extra in ('uid = 123 gid = 456', 'env = []', 'cwd = "/run"'):
        services.write_text('service app { exec = ["/bin/app"] ' + extra + ' } target boot {}')
        export(entry, src / "reject", "does not support credentials")
        assert not (src / "reject").exists()
    entry.write_text(base)
    services.write_text('system { hostname = "other" init = dinit } target boot {}')
    export(entry, src / "reject", "entry file")
    assert outside.read_bytes() == b"OUTSIDE"

print("Nith system export, service backends, reserved paths, and host data boundaries passed")
