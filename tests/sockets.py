"""Preserve a queued UNIX stream through a process restart and graph reload."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import signal
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time

repo = Path(__file__).resolve().parents[1]
ninit, nith, ctl = (repo / "build" / cmd for cmd in ("ninit", "nith", "ninitctl"))
script = str(Path(__file__).resolve())
python = os.readlink("/proc/self/exe")


def run(*args, expected=0):
    p = sp.run(args, text=True, capture_output=True, timeout=8)
    assert p.returncode == expected, (args, p)
    return p.stderr if expected else p.stdout


def wait_for(predicate):
    until = time.monotonic() + 6
    while not predicate():
        if time.monotonic() > until:
            raise TimeoutError("service activation test timed out")
        time.sleep(0.01)


def missing(fd):
    try:
        os.fstat(fd)
    except OSError as e:
        assert e.errno == errno.EBADF
        return
    raise AssertionError(f"unassigned fd {fd} leaked into service")


def child(mode):
    if mode == "manager":
        # A shell can accidentally export both the variables and the numbers.
        fd = os.open("/dev/null", os.O_RDONLY)
        for target in (3, 4):
            os.dup2(fd, target)
            os.set_inheritable(target, True)
        os.environ.update(UNIT_SV_READY_FD="37", UNIT_SV_LISTEN_FD="38")
        os.execv(ninit, [str(ninit), *sys.argv[2:]])
    if mode in ("up", "down"):
        for number in (3, 4):
            missing(number)
        assert "UNIT_SV_READY_FD" not in os.environ and "UNIT_SV_LISTEN_FD" not in os.environ
        os.write(1, (mode + "-out\n").encode())
        os.write(2, (mode + "-err\n").encode())
        return
    assert os.environ["UNIT_SV_LISTEN_FD"] == "4"
    listener = socket.socket(fileno=4)
    assert listener.family == socket.AF_UNIX
    assert listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) == 1
    pid = str(os.getpid())
    os.write(1, f"out {pid}\n".encode())
    os.write(2, f"err {pid}\n".encode())
    if mode == "ready":
        assert os.environ["UNIT_SV_READY_FD"] == "3"
        assert os.environ["SERVICE"] == "socket" and "HOME" not in os.environ
        os.write(3, b"R")
        os.close(3)
    else:
        missing(3)
        assert "UNIT_SV_READY_FD" not in os.environ
    # Hold accept until the test has confirmed a different process owns fd 4.
    while not Path("admit").exists():
        time.sleep(0.01)
    while True:
        with listener.accept()[0] as peer:
            peer.sendall(pid.encode() + b":" + peer.recv(100))


def argv(mode):
    return json.dumps([python, "-S", script, mode])


def graph(root):
    return f"""
    service web {{
        exec = {argv('ready')} cwd = "{root}" env = ["SERVICE=socket"]
        readiness = fd restart = on_failure restart_delay = 200ms
        listen = "{root}/worker.sock" log = "{root}/worker.log"
    }}
    service plain {{ exec = {argv('plain')} cwd = "{root}"
        listen = "{root}/plain.sock" log = "{root}/plain.log" }}
    service helper {{ type = oneshot exec = {argv('up')} stop_exec = {argv('down')}
        log = "{root}/helper.log" }}
    service identity {{ exec = ["/unused"] uid = 34 gid = 56 groups = [77, 99]
        env = ["B=two", "A=one"] listen = "{root}/id.sock" }}
    target boot {{}}
    """


def invalid(root):
    source = root / "case.nith"
    for opts in ('listen = ""', 'log = ""', 'log = "/"', 'listen = "rel"',
                 'log = "/../log"', 'listen = "/run/./s"', 'listen = "/run/s/"',
                 'log = "/run//s"', 'listen = "/a" type = oneshot',
                 'listen = "/a" log = "/a"', 'log = "/a" listen = "/a/b"',
                 'log = "/a" log = "/b"', 'env = ["UNIT_SV_LISTEN_FD=4"]',
                 'listen = "/' + 'x' * 107 + '"'):
        source.write_text('target boot {} service a { exec = ["/unused"] ' + opts + " }")
        run(nith, "check", source, expected=1)
    for a, b in [("listen", "listen"), ("listen", "log"), ("log", "log")]:
        source.write_text(f'''target boot {{}}
            service a {{ exec = ["/unused"] {a} = "/run/s" }}
            service b {{ exec = ["/unused"] {b} = "/run/s" }}''')
        assert "already used" in run(nith, "check", source, expected=1)
    for kind in ("listen", "log"):
        source.write_text(f'target boot {{ {kind} = "/run/s" }}')
        run(nith, "check", source, expected=1)
        source.write_text(f'target boot {{}} service a {{ exec = ["/unused"] {kind} = "/run/s" }}')
        assert "listen or log" in run(nith, "dinit", source, root / "dinit", expected=1)
        assert not (root / "dinit").exists()

    for n, opts in [(1, ""), (2, "restart = on_failure"), (3, "env = []")]:
        db = root / f"v{n}"
        source.write_text(f'target boot {{}} service a {{ exec = ["/unused"] log = "/run/l" {opts} }}')
        run(nith, "compile", source, db)
        run(ninit, "--check", db)
        assert (db / "plan").read_text().startswith(f"ninit-{n}\n")
    db = root / "db"
    source.write_text(graph(root))
    run(nith, "compile", source, db)
    plan = db / "plan"
    data = plan.read_text()
    assert data.startswith("ninit-4\n")
    rows = {line.split("\0")[0]: line for line in data.splitlines()[1:]}
    fields = rows["identity"].split("\0")
    assert fields[14:22] == ["34", "56", "2", "2", "77", "99", "A=one", "B=two"]
    assert fields[22:] == ["", "0", "0", f"{root}/id.sock", "/unused"]
    assert rows["web"].split("\0")[5] == f"{root}/worker.log"
    assert rows["boot"].split("\0")[18:] == ["", "0", "0", ""]
    for name, i, value in (("web", 19, "unsupported"), ("web", 20, "101"),
                           ("web", 21, "1"), ("web", 22, "relative"),
                           ("web", 22, f"{root}/helper.log"), ("web", 5, "relative"),
                           ("boot", 21, "/bad"), ("helper", 21, "/invalid"),
                           ("web", 18, "UNIT_SV_LISTEN_FD=7")):
        fields = rows[name].split("\0")
        fields[i] = value
        plan.write_text(data.replace(rows[name] + "\n", "\0".join(fields) + "\n"))
        run(ninit, "--check", db, expected=1)
    plan.write_text(data.replace(rows["identity"], "\0".join(rows["identity"].split("\0")[:24])))
    run(ninit, "--check", db, expected=1)
    plan.write_text(data)
    if os.getenv("ENGINE"):
        sp.run([sys.executable, repo / "ninit/verify.py", os.environ["ENGINE"], plan],
               check=True, timeout=120)
    run(ninit, "--check", db)
    assert not list(root.glob("*.sock")) and not list(root.glob("*.log"))


@contextmanager
def manager(root, *args):
    ctl_path = root / "ctl"

    def call(*words, expected=0):
        return run(ctl, "-p", ctl_path, *words, expected=expected)

    p = sp.Popen([python, "-S", script, "manager", *args])
    try:
        wait_for(lambda: ctl_path.is_socket() or p.poll() is not None)
        assert p.poll() is None
        yield call
        call("poweroff")
        assert p.wait(timeout=6) == 0
    finally:
        if p.poll() is None:
            p.terminate()
            p.wait(timeout=6)


def pid(call, service):
    row, = (r for r in call("snapshot").splitlines() if r.startswith(service + "\t"))
    return int(row.split("\t")[2])


@contextmanager
def queued(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.settimeout(4)
        peer.connect(str(path))
        peer.sendall(b"queued")
        yield peer


def runtime(root):
    db, sock, entry = root / "db", root / "ctl", root / "case.nith"
    endpoint, log, gate = root / "worker.sock", root / "worker.log", root / "admit"
    normal = graph(root)
    with manager(root, "--test-manager", db, sock) as call:
        call("start", "helper")
        call("stop", "helper")
        assert (root / "helper.log").read_text() == "up-out\nup-err\ndown-out\ndown-err\n"
        call("start", "web")
        assert endpoint.stat().st_mode & 0o777 == log.stat().st_mode & 0o777 == 0o600
        inode = endpoint.stat().st_ino
        pids = [pid(call, "web")]
        assert pids[0] > 1
        assert run(nith, "plan", "--socket", sock, entry).splitlines()[1:] == ["stop web"]
        assert call("snapshot", "full").endswith((db / "plan").read_text())
        call("rescan")
        for needle in ("worker.log", "worker.sock"):
            entry.write_text(normal.replace(needle, "changed"))
            alt = root / needle.replace(".", "-")
            run(nith, "compile", entry, alt)
            shutil.copyfile(alt / "plan", db / "plan")
            assert "listen or log" in call("rescan", expected=1)
            assert pid(call, "web") == pids[0]
        entry.write_text(normal)
        run(nith, "compile", entry, root / "original")
        shutil.copyfile(root / "original/plan", db / "plan")
        call("rescan")
        for operator in (True, False):
            with queued(endpoint) as peer:
                if operator:
                    call("rescan")
                    call("restart", "web")
                else:
                    os.kill(pids[-1], signal.SIGKILL)
                wait_for(lambda: pid(call, "web") not in (0, pids[-1])
                         and "State: started" in call("status", "web"))
                pids.append(pid(call, "web"))
                assert endpoint.stat().st_ino == inode
                gate.touch()
                assert peer.recv(100) == f"{pids[-1]}:queued".encode()
                gate.unlink()
            if operator:
                # The current process may already be in accept. Restart with
                # a closed gate before testing a crash with a queued client.
                call("restart", "web")
                pids.append(pid(call, "web"))
        assert log.read_text().splitlines() == [f"{stream} {n}" for n in pids for stream in ("out", "err")]
        gate.touch()
        call("start", "plain")
        with queued(root / "plain.sock") as peer:
            assert peer.recv(100) == f'{pid(call, "plain")}:queued'.encode()
        call("stop", "plain")
        assert not (root / "plain.sock").exists()
        call("stop", "web")
        assert not endpoint.exists()
        # A stopped service may rotate to a different file on rescan.
        alt = root / "newlog"
        entry.write_text(normal.replace("worker.log", "rotated.log"))
        run(nith, "compile", entry, alt)
        shutil.copyfile(alt / "plan", db / "plan")
        call("rescan")
        call("start", "web")
        assert (root / "rotated.log").read_text().startswith("out ")
    assert not endpoint.exists()


def generations(root):
    entry = root / "state.nith"
    initial = graph(root).replace("target boot {}", "target boot { requires = [web] }")
    entry.write_text(initial)
    state = root / "state"
    run(nith, "init-state", entry, state)
    endpoint, gate = root / "worker.sock", root / "admit"
    with manager(state, "--sandbox-manager", state) as call:
        wait_for(lambda: "State: started" in call("status", "boot"))
        first = pid(call, "web")
        with queued(endpoint) as peer:
            # Inactive unit changes publish a graph without disrupting web.
            entry.write_text(initial + "target spare {}")
            run(nith, "apply", "--state", state, entry)
            assert first == pid(call, "web")
            gate.touch()
            assert peer.recv(100) == f"{first}:queued".encode()
        # A conflicting new endpoint must fail and restore the old plan.
        busy = root / "blocked.sock"
        busy.write_text("owner data")
        entry.write_text(initial.replace("worker.sock", "blocked.sock"))
        assert "restored generation 2" in run(nith, "apply", "--state", state, entry, expected=1)
        assert busy.read_text() == "owner data" and endpoint.is_socket()
        with queued(endpoint) as peer:
            assert peer.recv(100) == f'{pid(call, "web")}:queued'.encode()
        assert "State: started" in call("status", "boot")
        assert not (state / "transaction").exists()
    assert not endpoint.exists()


def collisions(root):
    entry = root / "collisions.nith"
    db, sock = root / "busy", root / "ctl"
    endpoint, log = root / "worker.sock", root / "worker.log"
    entry.write_text(graph(root))
    run(nith, "compile", entry, db)
    with manager(root, "--test-manager", db, sock) as call:
        for path in [endpoint, log]:
            victim = root / "keep"
            victim.write_text("owner data")
            path.symlink_to(victim)
            call("start", "web", expected=1)
            assert path.is_symlink() and victim.read_text() == "owner data"
            path.unlink()
        endpoint.write_text("owner data")
        call("start", "web", expected=1)
        assert endpoint.read_text() == "owner data"
        endpoint.unlink()
        with socket.socket(socket.AF_UNIX) as unrelated:
            unrelated.bind(str(endpoint))
            unrelated.listen()
            call("start", "web", expected=1)
            assert endpoint.is_socket()
        endpoint.unlink()
        os.mkfifo(log)
        call("start", "web", expected=1)
        assert not endpoint.exists() and log.is_fifo()
        log.unlink()
        call("start", "web")
        endpoint.unlink()
        with socket.socket(socket.AF_UNIX) as unrelated:
            unrelated.bind(str(endpoint))
            unrelated.listen()
            assert "replaced" in call("rescan", expected=1)
            call("restart", "web", expected=1)
            assert endpoint.is_socket()
        endpoint.unlink()
        call("start", "web")
        endpoint.unlink()
        endpoint.write_text("replacement")
    assert endpoint.read_text() == "replacement"


if len(sys.argv) > 1:
    child(sys.argv[1])
else:
    for case in (runtime, collisions, generations):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            if case == runtime:
                invalid(folder)
            case(folder)
    print("UNIX socket handoff, queued clients, append logs, stale fd and path checks passed")
