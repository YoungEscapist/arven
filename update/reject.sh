#!/bin/sh
# Run only in the throwaway guest. All substitutions affect its RAM copy.
set -eu
cd /update
check_rejection() {
    expected=$1
    if /bin/nixith-update activate >/run/result 2>&1; then
        echo 'Invalid input accepted'
        exit 1
    fi
    cat /run/result
    busybox grep -Fq "$expected" /run/result
    test ! -e /run/nixith-update
    test "$(cat /sys/kernel/kexec_loaded)" = 0
    test "$(cat /proc/1/comm)" = ninit
    if command -v hello; then exit 1; fi
    rg --no-config -q '^ID=nixith$' /etc/os-release
}

busybox cp manifest /run/good
busybox cp manifest.sig /run/good.sig
echo altered >> manifest
check_rejection 'invalid update signature'
busybox cp /run/good manifest
busybox cp /fixtures/untrusted.sig manifest.sig
check_rejection 'invalid update signature'

for name in wrong-base duplicate wrong-aggregate; do
    busybox cp "/fixtures/$name" manifest
    busybox cp "/fixtures/$name.sig" manifest.sig
    case "$name" in
        wrong-base) check_rejection 'base: digest mismatch' ;;
        duplicate) check_rejection 'unexpected trailing fields' ;;
        wrong-aggregate) check_rejection 'assembled initrd: digest mismatch' ;;
    esac
done
busybox cp /run/good manifest
busybox cp /run/good.sig manifest.sig
busybox truncate -s 63 manifest.sig
check_rejection 'invalid signature length'
busybox cp /run/good.sig manifest.sig
busybox cp /profile/nit.lock /run/current-lock
echo altered >> /profile/nit.lock
check_rejection 'current-lock: digest mismatch'
busybox cp /run/current-lock /profile/nit.lock

busybox mv generation.json /run/metadata
busybox ln -s /run/metadata generation.json
check_rejection 'generation.json:'
busybox rm generation.json
busybox mkfifo generation.json
check_rejection 'generation.json: invalid type or length'
busybox rm generation.json
busybox cp /run/metadata generation.json
echo altered >> generation.json
check_rejection 'generation: digest mismatch'
busybox mv /run/metadata generation.json

busybox cp nit.lock /run/lock
echo altered >> nit.lock
check_rejection 'next-lock: digest mismatch'
busybox mv /run/lock nit.lock

# Change one byte, preserving the original length, then restore it.
tamper() {
    busybox dd if="$1" of=/run/original bs=1 count=1 2>/dev/null
    printf '\000' | busybox dd of="$1" bs=1 conv=notrunc 2>/dev/null
    check_rejection "$2: digest mismatch"
    busybox dd if=/run/original of="$1" bs=1 conv=notrunc 2>/dev/null
}
tamper "$(busybox awk '$1=="packages" {print $2}' manifest)" packages
tamper "/var/cache/nixith/$(busybox awk '$1=="desktop" {print $2}' manifest)" desktop
tamper "/var/cache/nixith/$(busybox awk '$1=="kernel" {print $2}' manifest)" kernel
# An interrupted earlier request owns the staging path. Leave it untouched.
busybox mkdir /run/nixith-update
echo keep > /run/nixith-update/marker
if /bin/nixith-update activate >/run/result 2>&1; then exit 1; fi
busybox grep -Fq 'File exists' /run/result
test "$(cat /run/nixith-update/marker)" = keep
test "$(cat /sys/kernel/kexec_loaded)" = 0
busybox rm /run/nixith-update/marker
busybox rmdir /run/nixith-update
echo NIXITH-UPDATE-REJECTIONS-OK
