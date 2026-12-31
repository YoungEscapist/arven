#!/bin/sh
set -eu
# This script belongs in the temporary QEMU initramfs only.
test "$(cat /sys/class/dmi/id/product_name)" = NixithSchedulerVM
test "$(cat /proc/1/comm)" = ninit
busybox grep -qw 'nixith.scx=guest-test' /proc/cmdline
base=/sys/kernel/sched_ext
test "$(cat "$base/state")" = disabled
test "$(cat "$base/enable_seq")" = 0

until_state() {
    left=80
    while test "$(cat "$base/state")" != "$1"; do
        if test "$left" = 0; then
            cat /run/controller.log
            return 1
        fi
        left=$((left - 1))
        busybox sleep 0.02
    done
}

check_events() {
    busybox awk '$1 == "SCX_EV_INSERT_NOT_OWNED" || $1 == "SCX_EV_SLICE_DENIED" {
        print; checked++; if ($2 != 0) bad=1
    } END { exit (checked != 2 || bad) }' "$base/root/events"
}

for trial in orderly crash; do
    busybox rm -f /run/scx-stop
    LD_LIBRARY_PATH=/scx/lib /scx/controller >/run/controller.log 2>&1 &
    pid=$!
    until_state enabled
    test "$(cat "$base/root/ops")" = nixith_test
    test "$(cat "$base/switch_all")" = 1
    # A second controller must not replace the first one.
    if LD_LIBRARY_PATH=/scx/lib /scx/controller > /run/refuse 2>&1; then exit 1; fi
    busybox grep -q 'refusing to replace' /run/refuse
    pids=
    for task in 1 2 3 4 5 6 7 8 9; do
        ( while :; do :; done ) &
        pids="$pids $!"
    done
    busybox sleep 0.35
    for task in $pids; do
        busybox awk '{ if ($14 + $15 == 0) exit 1 }' "/proc/$task/stat"
    done
    test "$(cat "$base/state")" = enabled
    check_events
    case "$trial" in
        orderly)
            : > /run/scx-stop
            wait "$pid" ;;
        crash)
            kill -KILL "$pid"
            code=0
            wait "$pid" 2>/dev/null || code=$?
            test "$code" = 137 ;;
    esac
    until_state disabled
    test ! -f "$base/root/ops"
    test "$(cat "$base/switch_all")" = 0
    # The same workload must keep progressing after the controller exits.
    for task in $pids; do
        busybox awk '{print $14 + $15}' "/proc/$task/stat" > "/run/before-$task"
    done
    busybox sleep 0.35
    for task in $pids; do
        after=$(busybox awk '{print $14 + $15}' "/proc/$task/stat")
        test "$after" -gt "$(cat /run/before-$task)"
    done
    for task in $pids; do
        kill -TERM "$task"
        wait "$task" 2>/dev/null || test "$?" = 143
    done
    cat /run/controller.log
    rg --no-config -q '^ID=nixith$' /etc/os-release
    echo "NIXITH-RESTORED $trial $(cat "$base/enable_seq")"
done
test "$(cat "$base/enable_seq")" = 2
if test "${1-}" = --classes; then
    . /scx/check-classes
fi
echo NIXITH-SCHED-OK
