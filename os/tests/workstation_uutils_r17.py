"""Check the six uutils applets added to the r17 Workstation shell."""


def exercise(check, boot):
    check("uu=/libexec/uutils")
    check("$uu/coreutils --version", "coreutils 0.13.0 (multi-call binary)")
    for name in ("chgrp", "chown", "dd", "hostname"):
        check(f"command -v {name}", f"/libexec/uutils/{name}")
        check(f"{name} --version", f"{name} (uutils coreutils) 0.13.0")
    for name in ("echo", "printf"):
        version = f"{name} (uutils coreutils) 0.13.0"
        check(f"/libexec/uutils/{name} --version", version)
        # env resolves external commands even when the shell has builtins.
        check(f"busybox env {name} --version", version)

    check("hostname", "nixith-next")
    check("uname -n", "nixith-next")

    check("id -g", "1000")
    check("rd=$(busybox mktemp -d ./r17.XXXXXX); echo $?", "0")
    try:
        check("busybox printf 0123456789 >$rd/in")
        check("busybox chmod 640 $rd/in; echo $?", "0")
        check("chgrp demo $rd/in; echo $?", "0")
        check("chown 1000:1000 $rd/in; echo $?", "0")
        check("busybox stat -c %u:%g:%a $rd/in", "1000:1000:640")
        check("chgrp r17-no-group $rd/in 2>/dev/null; echo $?", "1")
        check("chown r17-no-user $rd/in 2>/dev/null; echo $?", "1")
        check("chown 0 $rd/in 2>/dev/null; echo $?", "1")
        check("busybox stat -c %u:%g:%a $rd/in", "1000:1000:640")

        check("dd if=$rd/in of=$rd/out bs=2 skip=1 count=2 status=none")
        check("busybox stat -c %s $rd/out", "4")
        check("busybox cat $rd/out", "2345")
        check("dd if=$rd/in of=$rd/out bs=2 count=1 seek=1 conv=notrunc status=none")
        check("busybox cat $rd/out", "2301")
        check("dd if=$rd/missing status=none 2>/dev/null; echo $?", "1")
        check("dd if=$rd/in of=$rd/out count=no 2>/dev/null; echo $?", "1")
        check("busybox cat $rd/out", "2301")
        check("busybox cat $rd/in", "0123456789")

        # Compare files byte for byte since the console trims output whitespace.
        check("$uu/echo '' >$rd/out; echo $?", "0")
        check("busybox printf '\\n' >$rd/ref")
        check("busybox cmp -s $rd/ref $rd/out; echo $?", "0")
        check("$uu/echo -n '' ' a  b ' '' >$rd/out; echo $?", "0")
        check("busybox printf '%s' '  a  b  ' >$rd/ref")
        check("busybox cmp -s $rd/ref $rd/out; echo $?", "0")

        check("$uu/printf %s '' >$rd/out; echo $?", "0")
        check("busybox stat -c %s $rd/out", "0")
        check("$uu/printf '%s|%04d\\n' ' a  b ' 7 '' 0 >$rd/out; echo $?", "0")
        check("busybox printf ' a  b |0007\\n|0000\\n' >$rd/ref")
        check("busybox cmp -s $rd/ref $rd/out; echo $?", "0")
        check("$uu/printf %Q 2>/dev/null; echo $?", "1")
    finally:
        check("busybox rm -f $rd/in $rd/out $rd/ref")
        check("busybox rmdir $rd; echo $?", "0")

    print(f"PASS boot {boot}, chgrp, chown, dd, echo, hostname and printf", flush=True)


def demo(c, check):
    c.line(r"printf '\033[H\033[2J'")
    c.wait("demo@nixith-next nixith>")
    check("uname -r", "7.4.0")
    check("hostname", "nixith-next")
    check("id -u", "1000")
    check("uu=/libexec/uutils")
    names = ("chgrp", "chown", "dd", "echo", "hostname", "printf")
    check("ls -1 " + " ".join("$uu/" + name for name in names),
          "\n".join("/libexec/uutils/" + name for name in names))
    check("$uu/echo NixithOS Next | dd bs=1 count=8 status=none; echo", "NixithOS")
    check(r"$uu/printf '%s  %03d\n' uutils 90", "uutils  090")
    c.snapshot("terminal-tools")
