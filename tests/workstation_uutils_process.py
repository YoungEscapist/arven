"""Check the process and uptime applets in the installed uutils shell."""


def exercise(check, boot):
    for name in ("nice", "nohup", "sleep", "timeout", "uptime"):
        check(f"command -v {name}", f"/libexec/uutils/{name}")
    check("uu=/libexec/uutils")

    check("uu_n=$($uu/nice) && uu_n=$((uu_n+(uu_n<19))); echo $?", "0")
    check('o=$($uu/nice -n 1 $uu/nice) && test "$o" -eq "$uu_n"; echo $?', "0")
    check("$uu/nice -n bad 2>/dev/null; echo $?", "125")

    check("uh='kill -HUP $$; echo ok'")
    check('o=$($uu/nohup /bin/busybox sh -c "$uh" 2>&1 </dev/null); echo "$?:$o"',
          "0:ok")
    check("$uu/nohup 2>/dev/null; echo $?", "125")

    check("$uu/sleep .02; echo $?", "0")
    check("$uu/sleep invalid 2>/dev/null; echo $?", "1")
    check("$uu/timeout --foreground 2 /bin/busybox sh -c 'exit 7'; echo $?", "7")
    # Foreground mode sends TERM only to the sleep process spawned here.
    check("$uu/timeout --foreground .05 $uu/sleep 2; echo $?", "124")

    check("uu_s=$(LC_ALL=C $uu/uptime --since); echo $?", "0")
    check("ud='[0-9][0-9]'")
    check('case "$uu_s" in $ud$ud-$ud-$ud" "$ud:$ud:$ud) echo ok;; esac',
          "ok")
    check("$uu/uptime --bad 2>/dev/null; echo $?", "1")
    print(f"PASS boot {boot}, nice, nohup, sleep, timeout and uptime", flush=True)
