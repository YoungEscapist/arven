#!/bin/sh
set -eu
case " $(busybox cat /proc/cmdline) " in
    *" nixith.test=1 "*) ;;
    *) echo "audio: expected the test VM" >&2; exit 1 ;;
esac
test "$(busybox uname -r)" = "$(busybox cat /bench/audio-release)"
while read -r name; do
    if ! test -d "/sys/module/$name"; then
        busybox insmod "/bench/$name.ko"
    fi
done < /bench/audio-modules
test "$(busybox readlink -f /sys/class/sound/card0/device/driver)" = /sys/bus/platform/drivers/snd_dummy
test -c /dev/snd/pcmC0D0p
test "$(busybox cat /sys/module/snd_dummy/parameters/hrtimer)" = Y
echo NIXITH-AUDIO-READY
