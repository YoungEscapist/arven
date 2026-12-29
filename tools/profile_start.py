"""Build the one-shot personal console for an explicit --boot-profile in a local or portable guest."""
from pathlib import Path

if __package__:
    from . import personal
else:
    import personal


def console(target, *, source=None):
    """Use only the repository scripts. Nith data never becomes shell code."""
    if target not in ("x86_64-linux", "aarch64-linux"):
        raise ValueError("unsupported personal console architecture")
    boot = (Path(__file__).resolve().parents[1] if source is None else source) / "boot"
    with personal.directory(boot / "user") as user, personal.directory(boot / "user-profile") as profile:
        original = personal.read(user, "console", limit=16384)
        welcome = personal.read(profile, "console", limit=16384)
        activate = personal.read(profile, "activate", limit=16384)
    prefix, marker, _ = original.partition(b"echo 'NixithOS Next ")
    prompt = b'echo "NIXITH-TTY '
    if (not marker or not prefix.startswith(b"#!/bin/sh\n") or prefix.count(b"/dev/ttyS0") != 2
            or b"State: started" not in prefix or welcome.count(prompt) != 1
            or b"export NIT_OFFLINE_ROOT=" not in welcome.partition(prompt)[0]
            or activate.count(b"/bin/nixith apply") != 1 or not activate.endswith(b"\n")):
        raise ValueError("unexpected personal startup scripts")
    if target == "aarch64-linux":
        prefix = prefix.replace(b"/dev/ttyS0", b"/dev/ttyAMA0")
    return prefix + welcome.replace(prompt, activate + prompt)
