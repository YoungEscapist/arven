#!/bin/sh
set -eu
test "$(cat /sys/class/dmi/id/product_name)" = NixithSchedulerVM
test "$(cat /proc/1/comm)" = ninit
busybox grep -qw 'nixith.scx=guest-test' /proc/cmdline
base=/sys/kernel/sched_ext
test "$(cat "$base/state")" = disabled
test "$(cat "$base/enable_seq")" = 0
test ! -e /run/pacing.log
sh /bench/audio-setup
# Start IWC and verify one mapped window before timing.
svc start frame
busybox grep -q '^NIXITH-FRAME uid=1000 outputs=1 frames=1 ' /run/frame.log
svc stop frame
case "$1" in
    scx)
        LD_LIBRARY_PATH=/scx/lib /scx/controller >/run/controller.log 2>&1 &
        pid=$!
        tries=100
        until test "$(cat "$base/state")" = enabled; do
            if ! kill -0 "$pid" || test "$tries" = 0; then cat /run/controller.log; exit 1; fi
            tries=$((tries - 1))
            busybox sleep 0.02
        done
        test "$(cat "$base/root/ops")" = nixith_test
        test "$(cat "$base/switch_all")" = 1 ;;
    stock) ;;
    *) exit 2 ;;
esac
busybox head -n 1 /proc/stat > /run/cpu.before
svc start sample || {
    cat /run/compile.log /run/pacing.log /run/audio.log /run/controller.log || :
    exit 1
}
busybox head -n 1 /proc/stat > /run/cpu.after
if test "$1" = scx; then
    test "$(cat "$base/state")" = enabled
    busybox awk '$1 == "SCX_EV_INSERT_NOT_OWNED" || $1 == "SCX_EV_SLICE_DENIED" {
        checked++; if ($2 != 0) bad=1
    } END { exit (checked != 2 || bad) }' "$base/root/events"
    : > /run/scx-stop
    wait "$pid"
    cat /run/controller.log
    test "$(cat "$base/enable_seq")" = 1
else
    test "$(cat "$base/enable_seq")" = 0
fi
test "$(cat "$base/state")" = disabled
test ! -e "$base/root/ops"
busybox sha256sum -c /bench/checksums
cat /run/cpu.before /run/cpu.after /run/pacing.log /run/compile.log /run/audio.log
svc stop sample
svc stop desktop
test ! -e /run/session/wayland-0
echo NIXITH-SAMPLE-OK
