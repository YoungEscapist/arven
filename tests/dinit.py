"""Offline compilation plus an unprivileged dinit with a private control socket."""
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile
import time

build = Path(__file__).resolve().parents[1] / "build"
nith = build / "nith"
args = ["", "  ", "one  argument", 'a"b', "trailing\\", '\\\\"', "#comment",
        " # ", "$", "$HOME", "$" + "{HOME:-fallback}", "$/PATH", "$1", "$$",
        "α β", "a'b", "$(echo expanded)", "&&", ";", "*", "", ""]


def child(action, root):
    def record(name):
        with (root / "events").open("a") as out:
            print(json.dumps([name, os.getcwd(), os.geteuid(), sys.argv[3:]]), file=out)

    def stop(*_):
        record("stopped")
        sys.exit(0)

    if action == "app":
        signal.signal(signal.SIGTERM, stop)
    record(action)
    if action in ("app", "slow"):
        time.sleep(30)
    elif action == "broken":
        sys.exit(7)
    elif action == "crash":
        time.sleep(0.1)
        sys.exit(7)


def run(*cmd, success=True):
    result = sp.run(cmd, text=True, capture_output=True, timeout=8)
    if success:
        assert result.returncode == 0, result
    else:
        assert result.returncode == 1, result
    return result


def wait_for(predicate):
    end = time.monotonic() + 5
    while not predicate():
        if time.monotonic() >= end:
            raise TimeoutError("dinit test timed out")
        time.sleep(0.01)


def check(root):
    source, db, sock = root / "main.nith", root / "services", root / "ctl"
    exe = root / 'py # $HOME "\\'
    exe.symlink_to(sys.executable)

    def command(action):
        return json.dumps([str(exe), str(Path(__file__).resolve()), action, str(root), *args],
                          ensure_ascii=False)

    base = "target boot { requires = [app] }"
    services = f"""
    target keeper {{}}
    service app {{
        exec = {command("app")}
        requires = [setup]
        wants = [broken]
        after = [idle]
        stop_timeout = 1500ms
    }}
    service setup {{
        type = oneshot
        exec = {command("up")}
        start_timeout = 3075ms
        stop_timeout = 2s
    }}
    service idle {{ type = oneshot exec = {command("idle")} }}
    service broken {{ type = oneshot exec = {command("broken")} }}
    service crash {{ exec = {command("crash")} }}
    service slow {{
        type = oneshot
        exec = {command("slow")}
        start_timeout = 500ms
        stop_timeout = 200ms
    }}
    target blocked {{ requires = [broken] }}
    """
    (root / "units.nith").write_text(services)
    source.write_text('import "units.nith"\n' + base)
    run(nith, "dinit", source, db)
    assert db.stat().st_mode & 0o777 == 0o700
    names = sorted(p.name for p in db.iterdir())
    assert names == sorted("boot keeper app setup idle broken crash slow blocked".split())
    assert (db / "boot").read_text() == "type = internal\nrestart = no\ndepends-on: app\n"
    assert (db / "app").read_text().endswith(
        "stop-timeout = 1.500\ndepends-on: setup\nwaits-for: broken\nafter: idle\n")
    assert (db / "setup").read_text().endswith("start-timeout = 3.075\nstop-timeout = 2.000\n")
    source.write_text(base + services)
    other = root / "other"
    run(nith, "dinit", source, other)
    assert all((db / n).read_bytes() == (other / n).read_bytes() for n in names)
    source.write_text("target boot {}")
    run(nith, "dinit", source, db, success=False)
    link = root / "link"
    link.symlink_to(db)
    run(nith, "dinit", source, link, success=False)
    assert all((db / n).read_bytes() == (other / n).read_bytes() for n in names)
    for option, field in (
        ("readiness = fd", "readiness = fd"),
        ("restart = on_failure", "restart = on_failure"),
        ('type = oneshot stop_exec = ["/stop"]', "stop_exec"),
    ):
        source.write_text(f'target boot {{}} service unused {{ exec = ["/program"] {option} }}')
        run(nith, "check", source)
        err = run(nith, "dinit", source, root / "bad", success=False).stderr
        assert "unused" in err and field in err and not (root / "bad").exists(), err

    run("dinit-check", "-u", "-d", db, "-e", os.devnull, *names)

    def ctl(*cmd, success=True):
        return run("dinitctl", "-u", "-p", sock, *cmd, success=success)

    def events():
        path = root / "events"
        rows = path.read_text().splitlines() if path.exists() else []
        names = []
        for row in rows:
            name, cwd, uid, received = json.loads(row)
            assert (cwd, uid, received) == ("/", os.geteuid(), args), row
            names.append(name)
        return names

    # An explicitly started internal keeper lets the manager stay up after
    # bringing down boot and its prerequisites.
    manager = sp.Popen(["dinit", "-u", "-d", db, "-e", os.devnull, "-p", sock, "keeper"],
                       stdin=sp.DEVNULL, start_new_session=True)
    try:
        wait_for(sock.is_socket)
        ctl("start", "boot")
        wait_for(lambda: "app" in events())
        ctl("is-started", "boot")
        ctl("is-started", "app")
        initial = events()
        assert sorted(initial[:2]) == ["broken", "up"] and initial[2:] == ["app"], initial
        ctl("stop", "--force", "setup")
        assert events() == initial + ["stopped"]
        ctl("is-started", "boot", success=False)
        ctl("start", "blocked", success=False)
        assert events().count("broken") == 2
        ctl("start", "crash")
        wait_for(lambda: "crash" in events())
        start = time.monotonic()
        ctl("start", "slow", success=False)
        assert time.monotonic() - start >= 0.45
        assert "slow" in events() and "idle" not in events() and events().count("crash") == 1
        ctl("shutdown")
        assert manager.wait(timeout=5) == 0
    finally:
        if manager.poll() is None:
            manager.terminate()
            manager.wait(timeout=5)


if __name__ == "__main__":
    if os.geteuid() == 0:
        sys.exit("Run the dinit test as an unprivileged user")
    if len(sys.argv) > 1:
        child(sys.argv[1], Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory(dir=build) as temp:
            check(Path(temp))
        print("dinit export, dinit-check, literal argv, dependencies, timeout and shutdown passed")
