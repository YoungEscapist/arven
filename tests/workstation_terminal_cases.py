"""Exercise the terminal and text applets in the installed uutils shell."""


def terminal_tools(c, check, boot):
    for name in ("more", "ptx", "stty", "sync", "yes"):
        check(f"command -v {name}", f"/libexec/uutils/{name}")
    check("printenv PATH | cut -d: -f1", "/libexec/uutils")
    check("test -t 0 && mode=$(stty -g); echo $?", "0")
    check("stty -g </dev/null 2>/dev/null || echo rejected", "rejected")

    check('tt=$(mktemp -d) && test -d "$tt"; echo $?', "0")
    check('tf="$tt/my notes"')
    try:
        check("printf 'zulu\\nalpha\\n' >\"$tf\"")
        check('test -f "$tf" && sync -d "$tf"; echo $?', "0")
        check('sync --bad "$tf" 2>/dev/null || echo rejected', "rejected")
        check("echo ok | more --bad 2>/dev/null || echo rejected", "rejected")
        check('ptx "$tt/missing" 2>/dev/null || echo rejected', "rejected")

        # uutils 0.13.0 uses the controlling terminal even with stdout
        # redirected. Wait for a complete page before sending the exit key.
        c.line('more "$tf"')
        c.wait("zulu\nalpha\n~\n~", timeout=10)
        if boot == 1:
            c.snapshot("pager")
        c.monitor.key("q")
        c.wait("nixith>", timeout=10)
        check('test "$mode" = "$(stty -g)" && echo restored', "restored")
        check("""ptx "$tf" | busybox awk '{print $1}'""", "alpha\nzulu")
        # head closes the pipe after two lines. timeout bounds the producer.
        check("timeout --foreground 2 yes 'ready now' | head -n 2", "ready now\nready now")
        if boot == 1:
            c.snapshot("terminal-tools")
    finally:
        check('rm -f "$tf" && rmdir "$tt"; echo $?', "0")
    print(f"PASS boot {boot}, more, ptx, stty, sync and yes", flush=True)
