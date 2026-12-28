#!/usr/bin/env python3
"""Exercise offline NAR installation, rejection and profile changes inside one VM."""
import os
from pathlib import Path
import signal
import subprocess as sp
import tempfile

from boot import Serial


root = Path(__file__).resolve().parents[1]
preview = root / "preview"


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def exercise(work):
    env = {**os.environ, "TMPDIR": str(work)}
    for args in (["dinit"], ["tools"], ["--network"], ["--live"], ["--config", "arbitrary.nith"]):
        result = sp.run([preview, "--packages", *args], env=env, cwd=work, capture_output=True, timeout=5)
        require(result.returncode == 2 and b"--packages" in result.stderr, (args, result.stderr))

    process = sp.Popen([preview, "--packages"], cwd=work, env=env, start_new_session=True,
                       stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)
    serial = Serial(process)

    def check(cmd, *needles):
        result = serial.command(cmd)
        for text in needles:
            require(text.encode() in result, (text, result))

    def stable(generation, paths):
        check('test "$(busybox readlink "$NIT_OFFLINE_ROOT/profile")" = profiles/' + str(generation))
        check('test "$(ls /nix/store | wc -l)" = ' + str(paths))
        check('test -z "$(ls -d /var/lib/nit/.nit-work-* 2>/dev/null)"')
        check("svc status boot", "State: started")
        check('test "$(cat /proc/1/comm)" = ninit && test "$(hello)" = "Hello, world!"')

    try:
        bootlog = serial.wait(b"nixith> ", 60)
        require(b"Offline packages" in bootlog and b"NIXITH-TTY ninit " in bootlog, bootlog[-1000:])
        check('test "$(uname -r)" = "7.4.0" && test "$(ls /sys/class/net)" = lo')
        check("! command -v nix && ! command -v nix-daemon && ! command -v jq")
        check("commands", "nit install jq", "nit rollback", "Offline only", "Installed  hello rg")
        check("! commands | grep -E -- '--network|live apply|nixith apply'")
        check("nit --help", "nit available", "nit install NAME", "nit rollback")
        check("nit list", "hello\t2.12.3", "ripgrep\t15.2.0")
        check("nit available", "jq\tavailable", "hello\tinstalled")
        check("nit verify", "generation 1 verified, 9 store paths")
        check('test "$(ls /etc/nit/archives/nar | wc -l)" = 7')
        check("! nit remove ripgrep", "required by the boot profile")
        check('! nit remove --root "$NIT_OFFLINE_ROOT" ripgrep', "dedicated interface")
        check('! NIT_OFFLINE_ROOT=/ /bin/nit install jq', "isolated image root")
        check("! nit install busybox", "not on the offline medium")
        check("! nit switch 2")
        stable(1, 9)

        # Damaging metadata, an archive or a reused object must not publish the new profile.
        check("cp /etc/nit/index.sig /tmp/sig && echo bad >/etc/nit/index.sig")
        check("! nit install jq")
        check("mv /tmp/sig /etc/nit/index.sig")
        check("id=$(nit show jq | awk '/^path: / { print $2 }' | cut -d/ -f4 | cut -d- -f1)")
        check('record="/etc/nit/metadata/$id.narinfo"; test -f "$record"')
        check('archive="/etc/nit/archives/$(awk \'/^URL: / {print $2}\' "$record")"; test -s "$archive"')
        check('cp "$record" /tmp/info && echo invalid >>"$record"')
        check("! nit install jq")
        check('mv /tmp/info "$record"')
        check('cp "$archive" /tmp/good && echo broken >"$archive"')
        check("! nit install jq")
        check('mv /tmp/good "$archive"')
        check('rgpath=$(busybox readlink /profile/bin/rg); test -x "$rgpath"')
        check('cp "$rgpath" /tmp/rg && echo malformed >"$rgpath"')
        check("! nit verify", "existing store path differs")
        check("! nit install jq", "existing store path differs")
        check('mv /tmp/rg "$rgpath" && rg -q nixith /etc/os-release')
        check('test "$(nit generations | wc -l)" = 1')
        stable(1, 9)

        check("nit install jq", "generation 2 active", "3 new store paths")
        check("commands", "Installed  hello jq rg")
        check('test "$(echo 21 | jq -e \'. * 2\')" = 42')
        check("nit list", "jq\t1.8.2")
        check("nit install jq", "generation 2 unchanged")
        check("nit remove jq", "generation 3 active")
        check("commands", "Installed  hello rg")
        check("! command -v jq && test ! -e /profile/bin/jq")
        check("nit rollback", "generation 2 active")
        check("jq --version", "jq-1.8.2")
        stable(2, 12)
        check("nit install fd tree >/tmp/first 2>&1 & first=$!; "
              "nit install tree fd >/tmp/second 2>&1 & second=$!; "
              "wait $first; a=$?; wait $second; b=$?; "
              "test $a = 0 || test $b = 0")
        check("cat /tmp/first /tmp/second", "generation 4 active", "4 new store paths")
        check("grep -Eq 'cannot lock image|generation 4 unchanged' /tmp/first /tmp/second")
        check('test "$(nit generations | wc -l)" = 4')
        check("fd --version", "10.5.2")
        check("tree --version", "2.3.2")
        check("nit generations", "4\t2\tactive\tfd,hello,jq,ripgrep,tree")
        check("nit switch 1")
        check("! command -v fd && ! command -v tree && ! command -v jq")
        check("mv /etc/nit/archives /tmp/offline")
        check("nit install tree jq fd", "generation 5 active", "0 new store paths")
        check("nit verify", "generation 5 verified, 16 store paths")
        check("nit rollback", "generation 1 active")
        check('jqpath=$(busybox readlink "$NIT_OFFLINE_ROOT/profiles/4/bin/jq"); test -x "$jqpath"')
        check('cp "$jqpath" /tmp/jq && echo damaged >"$jqpath"')
        check("! nit switch 4", "existing store path differs")
        stable(1, 16)
        check('mv /tmp/jq "$jqpath"')
        check("nit switch 4", "generation 4 active")
        check("fd --version && tree --version && jq --version")
        stable(4, 16)
        check("cp /var/lib/nit/profiles/1/nit.lock /tmp/base.lock")
        check("nit plan /tmp/base.lock", "- fd", "- jq", "- tree")
        stable(4, 16)
        check("sed 's/2.12.3/2.12.4/' /tmp/base.lock >/tmp/edited.lock")
        check("! nit select /tmp/edited.lock", "requested lock does not match signed index")
        check("sed -e '/^hello/d' -e '1s/2$/1/' /tmp/base.lock >/tmp/incomplete.lock")
        check("! nit select /tmp/incomplete.lock", "required by the boot profile")
        check("mkdir /var/lib/nit/.nit-profile /var/lib/nit/.nit-candidate")
        check("echo preserve >/var/lib/nit/.nit-switch")
        check("nit select /tmp/base.lock", "generation 6 active", "0 new store paths")
        check('test "$(cat /var/lib/nit/.nit-switch)" = preserve && ! command -v jq')
        stable(6, 16)
        check("nit rollback", "generation 4 active")
        stable(4, 16)
        serial.send("off")
        output, _ = process.communicate(timeout=18)
        require(not process.returncode and b"NIXITH-SHUTDOWN" in output and b"Kernel panic" not in output,
                "unclean shutdown")
        require(not any(work.iterdir()), "temporary VM files survived")
        print("PASS offline install, verify, remove, rollback, protected base, corruption, races, reuse")
    except BaseException:
        print(serial.data[-1500:].decode(errors="replace"))
        raise
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=10)


if __name__ == "__main__":
    if not os.getuid():
        raise SystemExit("run as a normal user")
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
