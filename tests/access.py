"""System-only access proposals, canonical output and failure paths. No authentication."""
import json
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

NITH = Path(__file__).resolve().parents[1] / 'build/nith'
BASE = '''system {
    hostname = "test-host" init = ninit
    etc = ["passwd"]
    ACCESS
}
packages "nit.lock" "x86_64-linux"
target boot {}
'''
LOCK = ("nit-lock-v1\tnit-index-v1\t" + "0" * 40 + "\tx86_64-linux\tsha256:"
        + "0" * 52 + "\t1\nprobe\t1\t/nix/store/" + "a" * 32 + "-probe\n")
ACCOUNTS = "root:x:0:0:root:/root:/bin/sh\ndemo:x:1000:1000:Demo:/home/demo:/bin/sh\n"
ROW = '["demo", "root", "/bin/id", "-u"]'
RULES = 'access = { provider = doas-rs permit = [' + ROW + '] deny = [["demo", "root", "/bin/id"]] }'
PLAN = b'nith-access-1\tdoas-rs\t2\ndeny\t1000\tdemo\troot\t/bin/id\npermit\t1000\tdemo\troot\t/bin/id\t-u\n'


def run(*args, ok=True):
    p = sp.run([NITH, *args], capture_output=True, timeout=5)
    assert p.returncode == (0 if ok else 1), (args, p)
    if not ok:
        assert not p.stdout and p.stderr, (args, p)
    return p.stdout


with TemporaryDirectory() as folder:
    root = Path(folder)
    (root / "etc").mkdir()
    passwd = root / "etc/passwd"
    passwd.write_text(ACCOUNTS)
    (root / "nit.lock").write_text(LOCK)
    entry = root / "system.nith"

    def compile_rules(policy, expected):
        entry.write_text(BASE.replace("ACCESS", policy))
        assert run("access", entry) == expected
        if policy:
            run("requests", "--user", entry, ok=False)
            run("profile", "--system", "x86_64-linux", entry, root / "personal", ok=False)
            assert not (root / "personal").exists()

    compile_rules("", b"nith-access-1\tnone\t0\n")
    run("system", entry, root / "default")
    assert not (root / "default/etc/nixith").exists()
    compile_rules("access = { provider = none }", b"nith-access-1\tnone\t0\n")
    compile_rules(RULES.replace("doas-rs", "sudo-rs"), PLAN.replace(b"doas-rs", b"sudo-rs"))
    compile_rules(RULES, PLAN)
    run("system", entry, root / "selected")
    assert (root / "selected/etc/nixith/access.plan").read_bytes() == PLAN
    (root / "imported.nith").write_text(entry.read_text())
    entry.write_text('import "imported.nith"')
    run("access", entry, ok=False)
    entry.write_text("target boot {}")
    run("access", entry, ok=False)

    def rejected(policy):
        entry.write_text(BASE.replace("ACCESS", policy))
        run("access", entry, ok=False)
        run("system", entry, root / "forbidden", ok=False)
        assert not (root / "forbidden").exists()

    for bad in (
        "access = {}", "access = { provider = doas-rs }", "access = { permit = [] }",
        RULES + " " + RULES, RULES.replace("doas-rs", "none"), RULES.replace("doas-rs", "shell"),
        RULES.replace("doas-rs", "doas-rs provider = sudo-rs"), RULES.replace("deny", "permit"),
        RULES.replace('"/bin/id"]', '"/bin/id", "-u"]'), RULES.replace(ROW, ROW + ", " + ROW),
        RULES.replace("demo", "missing"), RULES.replace("demo", "root"), RULES.replace("root", "demo"),
        RULES.replace("/bin/id", "id"), RULES.replace("/bin/id", "/tmp/id"),
        RULES.replace("/bin/id", "/bin/../id"), RULES.replace("/bin/id", "/bin/id*"),
        RULES.replace("permit", "nopass"), RULES.replace("-u", "A"*257),
        RULES.replace(ROW, '["demo","root","/bin/id"' + ',"a"'*17 + ']'),
        RULES.replace(ROW, ','.join(ROW.replace("-u", str(i)) for i in range(64))),
        RULES.replace(ROW, ','.join(ROW.replace('"-u"', f'"{i}"' + (',"' + 'a'*256 + '"')*15)
                                      for i in range(20))),
    ):
        rejected(bad)
    # Hit all four inclusive bounds in one canonical table. Every row has 16 args.
    prefix = b"nith-access-1\tdoas-rs\t64\n"

    def table(padding):
        values = [["demo", "root", "/bin/test", f"{i:02}", "ё" * 128, "b" * 256, "c" * 256,
                   "d" * (padding // 64 + int(i < padding % 64)), *([""] * 11)] for i in range(64)]
        policy = "access = { provider = doas-rs permit = " + json.dumps(values, ensure_ascii=False) + " }"
        rows = "".join("permit\t59999\t" + "\t".join(row) + "\n" for row in values)
        return policy, prefix + rows.encode()

    passwd.write_text(ACCOUNTS.replace("1000:1000", "59999:1000"))
    padding = 65536 - len(table(0)[1])
    policy, canonical = table(padding)
    assert len(canonical) == 65536
    compile_rules(policy, canonical)
    rejected(table(padding + 1)[0])
    rejected(policy.replace("ё" * 128, "ё" * 128 + "X", 1))
    for data in (ACCOUNTS + ACCOUNTS, ACCOUNTS.replace("1000:", "999:"),
                 ACCOUNTS.replace("1000:1000", "60000:1000"),
                 ACCOUNTS.replace("1000:", "01000:"), ACCOUNTS.replace("root:", "admin:"),
                 ACCOUNTS + "other:x:1000:1000:Alias:/:/bin/sh\n", "a" * 65537, "root:x:0:0:"):
        passwd.write_text(data)
        rejected(RULES)
    passwd.write_text(ACCOUNTS)
    entry.write_text(BASE.replace("ACCESS", RULES).replace('"passwd"', '"nixith/access.plan"'))
    run("access", entry, ok=False)
    entry.write_text(BASE.replace("ACCESS", RULES).replace('"passwd"', ''))
    run("access", entry, ok=False)
print("PASS system-only access, default-off export, exact argv, provider, identity and bound checks")
