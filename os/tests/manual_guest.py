"""Drive the live Brush installation guide using the guest keyboard."""
import time

from vm_console_install import require, shutdown


PROMPT = "arven-live#"


def install(c, args, password, phrase, *, wait=True, target="vda", failures=False, english=False,
            customize=False):
    timeout = 360 if args.tcg else 120

    def check(screen, *, reject=False):
        require(password not in screen and phrase not in screen, "unexpected credential echo")
        if not reject:
            require("Stopped:" not in screen and "Warning:" not in screen, "installer diagnostics")

    def clear():
        c.line("clear")
        deadline = time.monotonic() + timeout
        while c.text() != PROMPT:
            if time.monotonic() >= deadline:
                raise TimeoutError("live console did not clear")
            time.sleep(0.2)

    def command(cmd, marker, replies=(), *, reject=False):
        c.line(cmd)
        echo = f"{PROMPT} {cmd}\n"
        for question, reply in replies:
            check(c.wait(question, timeout=timeout))
            c.line(reply)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            screen = c.text()
            check(screen, reject=reject)
            if screen.endswith(PROMPT):
                output = screen.rpartition(echo)[2].removesuffix(PROMPT)
                if echo in screen and marker in output:
                    require(("Stopped:" in output) == reject, f"unexpected result for {cmd!r}")
                    return output
            time.sleep(0.2)
        raise TimeoutError(f"expected {marker!r} and live prompt after {cmd!r}")

    c.wait("Arven Linux", timeout=timeout)
    c.wait(PROMPT, timeout=timeout)
    for language, marker in (("en", "Manual installation"), ("ru", "arven-install")):
        clear()
        command("guide " + language, marker)
        c.snapshot("manual-" + language)

    clear()
    devices = command("arven-install disks", "/dev/" + target)
    if failures:
        require(target != "vda" and "/dev/vda" in devices, "expected a second, marked guest disk")
        command("arven-install mkfs", "Next command", reject=True)
        clear()
        command("arven-install passwd root", "invalid installation settings", reject=True)
        clear()
        command("arven-install status", "passwd USER")
    if english:
        clear()
        command("sed -i 's/language = ru/language = en/' /run/install.rune", "")
        command("grep language /run/install.rune", "language = en")
        print("PASS edited the live Rune settings in Brush", flush=True)
    if customize:
        clear()
        command("sed -i 's/shell = brush/shell = sh/' /run/install.rune", "")
        command("arven-install check", "Stopped:", reject=True)
        clear()
        command("sed -i 's/shell = sh/shell = brush/' /run/install.rune", "")
        c.line("vi /run/install.rune")
        c.wait("hostname =", timeout=timeout)
        c.line(":%s/arven/mintbox/")
        c.wait("mintbox", timeout=timeout)
        c.line(":wq")
        c.wait(PROMPT, timeout=timeout)
        clear()
        command("arven-install check", "demo@mintbox")
        print("PASS invalid Rune refused, hostname edited and saved with vi", flush=True)
    else:
        command("arven-install check", "fd,jq")
    login = "anna 'Anna Test'" if customize else "demo"
    command("arven-install passwd " + login, "Login prepared.", (
        ("New password:", password),
        ("Confirm password:", password),
    ))
    if failures:
        clear()
        command("arven-install partition /dev/vda", "Non-empty disk. No changes made.",
                (("Type 'partition vda'", "partition vda"),), reject=True)
        c.snapshot("refuse-nonempty")
        clear()
        command("arven-install partition /dev/" + target, "Cancelled. No changes made.",
                ((f"Type 'partition {target}'", "partition vda"),), reject=True)
        c.snapshot("refuse-other")
        clear()
        command("arven-install partition /dev/" + target, "Cancelled. No changes made.",
                ((f"Type 'partition {target}'", ""),), reject=True)
        clear()
        command("arven-install partition /dev/../dev/vda", "eligible whole disk", reject=True)
        clear()
        command("arven-install status", "partition /dev/DISK")
        print("PASS ordering, account, content scan, disk path, cancel and typed confirmation", flush=True)
    command("arven-install partition /dev/" + target, "GPT verified.", (
        (f"Type 'partition {target}'", "partition " + target),
    ))
    if failures:
        clear()
        command("arven-install encrypt", "Disk passphrases do not match.",
                (("New disk passphrase:", phrase), ("Repeat disk passphrase:", phrase + "z")), reject=True)
        clear()
        command("arven-install status", "arven-install encrypt")
    command("arven-install encrypt", "LUKS2 opened.", (
        ("New disk passphrase:", phrase),
        ("Repeat disk passphrase:", phrase),
    ))
    command("arven-install mkfs", "ext4 verified.")
    if failures:
        clear()
        command("arven-install mkfs", "Next command   arven-install mount", reject=True)
        clear()
        command("arven-install boot", "Next command   arven-install mount", reject=True)
        clear()
    command("arven-install mount", "Mounted /state.")
    command("arven-install configure", "Configuration saved.")
    command("arven-install boot", "Installation complete.")
    c.snapshot("manual-complete")
    if failures:
        clear()
        command("arven-install status", "Next command   off")
        command("arven-install boot", "Next command   off", reject=True)
        print("PASS disk passphrase mismatch, double format and duplicate EFI write refused", flush=True)
    print("PASS manual Brush installation and verified EFI", flush=True)
    c.line("off")
    if wait:
        shutdown(c)
