"""One Nith entry point describes a reproducible system export."""
from itertools import combinations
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

    entry.write_text(base.replace("desktop = console", "setup = { utilities = busybox }"))
    dest = src / "setup-with-packages"
    export(entry, dest)
    assert (dest / "settings").read_bytes() == (src / "ninit/settings").read_bytes().replace(
        b"nith-system-1", b"nith-system-2").replace(
        b"desktop\tconsole\n", b"desktop\tconsole\nsetup\tutilities\tbusybox\n")

    entry.write_text(base.replace("desktop = console",
                                  "setup = { personal = [tree, fd, jq] utilities = busybox }"))
    personal_dest = src / "personal-with-packages"
    export(entry, personal_dest)
    assert (personal_dest / "settings").read_bytes() == (dest / "settings").read_bytes().replace(
        b"setup\tutilities\tbusybox\n", b"setup\tutilities\tbusybox\nsetup\tpersonal\tfd,jq,tree\n")

    for shell in ("brush", "busybox"):
        entry.write_text(base.replace("desktop = console",
                                      f"setup = {{ shell = {shell} personal = [tree, fd, jq] utilities = busybox }}"))
        shell_dest = src / ("shell-" + shell)
        export(entry, shell_dest)
        assert (shell_dest / "settings").read_bytes() == (personal_dest / "settings").read_bytes().replace(
            b"setup\tpersonal\t", f"setup\tshell\t{shell}\nsetup\tpersonal\t".encode())

    for fields, error in (
        ("shell = bash", "invalid setup shell"),
        ("shell = Brush", "invalid setup shell"),
        ("shell = uutils", "invalid setup shell"),
        ('shell = "/bin/sh"', "expected a name"),
        ('shell = "brush"', "expected a name"),
        ("shell = brush shell = busybox", "duplicate setup field shell"),
        ("shell = brush shell = brush", "duplicate setup field shell"),
        ("utilities = coreutils", "invalid setup utilities"),
        ('utilities = "busybox"', "expected a name"),
        ('utilities = "uutils"', "expected a name"),
        ("utilities = uutils utilities = busybox", "duplicate setup field utilities"),
        ("personal = [rg]", "invalid setup personal item rg"),
        ("personal = [fd, hello]", "invalid setup personal item hello"),
        ("personal = [ripgrep, which]", "invalid setup personal item ripgrep"),
        ("personal = [fd, jq, fd]", "duplicate setup personal item fd"),
        ("personal = [which, file, which]", "duplicate setup personal item which"),
        ("personal = [] personal = [fd]", "duplicate setup field personal"),
        ('personal = ["fd"]', "expected a name"),
        ("personal = [42]", "invalid setup personal item 42"),
        ("personal = [true]", "invalid setup personal item true"),
        ("personal = [[fd]]", "expected a name"),
        ("personal = fd", "expected '['"),
        ("personal = []utilities = busybox", "expected whitespace between setup fields"),
    ):
        entry.write_text(base.replace("desktop = console", f"setup = {{ {fields} }}"))
        export(entry, src / "reject", error)
        assert not (src / "reject").exists()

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

    # A package-free system still exports local services and system-only plans.
    (src / "etc/passwd").write_text(
        "root:x:0:0:root:/root:/bin/sh\n"
        "demo:x:1000:1000:Demo:/home/demo:/bin/sh\n")
    access = ('access = { provider = doas-rs permit = '
              '[["demo", "root", "/bin/id", "-u"]] '
              'deny = [["demo", "root", "/bin/id"]] }')
    package_free = '''system {
    hostname = "no-packages-host"
    init = ninit
    etc = ["passwd"]
    uutils = [od, cat]
    ACCESS
}
import "services-local.nith"
'''
    (src / "services-local.nith").write_text(
        'service local { exec = ["/bin/true"] }\n'
        'target boot { requires = [local] }\n')
    entry.write_text(package_free.replace("ACCESS", access))
    access_plan = sp.run([build / "nith", "access", entry], capture_output=True,
                         timeout=5, check=True).stdout
    uutils_plan = sp.run([build / "nith", "uutils", entry], capture_output=True,
                         timeout=5, check=True).stdout
    for init in ("ninit", "dinit"):
        entry.write_text(package_free.replace("ACCESS", access).replace(
            "init = ninit", f"init = {init}"))
        dest = src / f"package-free-{init}"
        p = sp.run([build / "nith", "system", "--no-packages", entry, dest],
                   text=True, capture_output=True, timeout=5)
        assert p.returncode == 0, p
        assert not (dest / "nit.lock").exists()
        assert (dest / "etc/hostname").read_text() == "no-packages-host\n"
        assert (dest / "etc/passwd").read_text().startswith("root:x:0:0:")
        assert (dest / "settings").read_bytes() == (
            b"nith-system-1\nhostname\tno-packages-host\n"
            + f"init\t{init}\ndesktop\tconsole\nexec\t/bin/true\n".encode()
        )
        assert (dest / "etc/nixith/access.plan").read_bytes() == access_plan
        assert (dest / "etc/nixith/uutils.plan").read_bytes() == uutils_plan
        if init == "ninit":
            sp.run([build / "ninit", "--check", dest / "services"], check=True, timeout=5)
        else:
            assert (dest / "services/boot").is_file() and (dest / "services/local").is_file()

    setup = """setup = {
        network = manual keyboard = "us,ru" timezone = "Europe/Moscow"
        locale = "ru_RU.UTF-8" language = ru
    }"""
    entry.write_text(package_free.replace("ACCESS", setup))
    dest = src / "setup"
    sp.run([build / "nith", "system", "--no-packages", entry, dest], check=True, timeout=5)
    expected_settings = (
        b"nith-system-2\nhostname\tno-packages-host\ninit\tninit\ndesktop\tconsole\n"
        b"setup\tlanguage\tru\nsetup\tlocale\tru_RU.UTF-8\nsetup\ttimezone\tEurope/Moscow\n"
        b"setup\tkeyboard\tus,ru\nsetup\tnetwork\tmanual\nexec\t/bin/true\n"
    )

    assert (dest / "settings").read_bytes() == expected_settings

    for utilities in ("uutils", "busybox"):
        fields = setup.replace("network = manual", f"utilities = {utilities} network = manual")
        entry.write_text(package_free.replace("ACCESS", fields))
        dest = src / utilities
        sp.run([build / "nith", "system", "--no-packages", entry, dest], check=True, timeout=5)
        assert (dest / "settings").read_bytes() == expected_settings.replace(
            b"exec\t/bin/true", f"setup\tutilities\t{utilities}\nexec\t/bin/true".encode())
        assert (dest / "etc/nixith/uutils.plan").read_bytes() == uutils_plan

    personal_tools = ("fd", "file", "fzf", "hyperfine", "jq", "micro", "tree", "which")
    personal_selections = (
        selection for size in range(len(personal_tools) + 1)
        for selection in combinations(personal_tools, size)
    )
    for selection in personal_selections:
        names = ", ".join(reversed(selection))
        fields = setup.replace("network = manual",
                               f"personal = [{names}] utilities = busybox network = manual")
        entry.write_text(package_free.replace("ACCESS", fields))
        value = ",".join(selection) or "none"
        dest = src / f"personal-{value}"
        sp.run([build / "nith", "system", "--no-packages", entry, dest], check=True, timeout=5)
        assert (dest / "settings").read_bytes() == expected_settings.replace(
            b"exec\t/bin/true\n",
            f"setup\tutilities\tbusybox\nsetup\tpersonal\t{value}\nexec\t/bin/true\n".encode())

    entry.write_text(package_free.replace("ACCESS", setup))
    # The ordinary mode still requires packages; no-packages rejects an explicit declaration.
    p = sp.run([build / "nith", "system", entry, src / "ordinary-without-packages"],
               text=True, capture_output=True, timeout=5)
    assert p.returncode == 1 and "packages" in p.stderr
    assert not (src / "ordinary-without-packages").exists()
    (src / "nit.lock").write_text(lock)
    entry.write_text(package_free.replace("ACCESS", access) +
                     'packages "nit.lock" "x86_64-linux"\n')
    p = sp.run([build / "nith", "system", "--no-packages", entry,
                src / "explicit-packages"], text=True, capture_output=True, timeout=5)
    assert p.returncode == 1 and "--no-packages" in p.stderr, p
    assert not (src / "explicit-packages").exists()

    entry.write_text(package_free.replace("ACCESS", access).replace(
        'hostname = "no-packages-host"', 'hostname = "bad host"'))
    p = sp.run([build / "nith", "system", "--no-packages", entry,
                src / "invalid-no-packages"], text=True, capture_output=True, timeout=5)
    assert p.returncode == 1 and p.stderr
    assert not (src / "invalid-no-packages").exists()
    existing = src / "existing-no-packages"
    existing.mkdir()
    (existing / "marker").write_text("keep")
    entry.write_text(package_free.replace("ACCESS", access))
    p = sp.run([build / "nith", "system", "--no-packages", entry, existing],
               text=True, capture_output=True, timeout=5)
    assert p.returncode == 1 and "File exists" in p.stderr, p
    assert (existing / "marker").read_text() == "keep"

print("Nith system export, service backends, reserved paths, and host data boundaries passed")
