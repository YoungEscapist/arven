"""Check r17 uutils on a symlink, a protected file and the Linux full device."""


def exercise(check):
    check("hostname -s", "nixith-next")
    check("test -c /dev/full; echo $?", "0")
    check("busybox stat -c %t:%T /dev/full", "1:7")

    check("ed=$(busybox mktemp -d ./r17-edge.XXXXXX); echo $?", "0")
    try:
        # The QEMU keyboard and console checks use ASCII. Build "файл r17" in the guest.
        check(r'''ef="$ed/$(busybox printf '\321\204\320\260\320\271\320\273 r17')"''')
        check('el="$ed/link r17"; eu=/libexec/uutils')
        check('busybox ln -s "${ef##*/}" "$el"; echo $?', "0")
        # The target is absent while both ownership applets operate on the link.
        check('chgrp -h -- 1000 "$el"; echo $?', "0")
        check('chown -h -- 1000:1000 "$el"; echo $?', "0")
        check("""$eu/echo -n ' r17 ' >"$ef"; echo $?""", "0")
        check(r"""$eu/printf '%02d\n' 7 >>"$el"; echo $?""", "0")
        check('busybox chmod 400 "$ef"; echo $?', "0")
        check('busybox stat -c %u:%g:%a "$ef" "$el"', "1000:1000:400\n1000:1000:777")

        check('LC_ALL=C dd if=/dev/zero of="$el" bs=1 count=1 2>"$ed/err"; echo $?', "1")
        check("""busybox grep -Fq 'Permission denied' "$ed/err"; echo $?""", "0")
        check('LC_ALL=C dd if="$el" of=/dev/full bs=1 count=1 2>"$ed/err"; echo $?', "1")
        check("""busybox grep -Fq 'No space left on device' "$ed/err"; echo $?""", "0")

        check('busybox chmod 600 "$ef"; echo $?', "0")
        check(r"""busybox printf ' r17 07\n' >"$ed/ref"; echo $?""", "0")
        check('dd if="$el" of="$ed/out" status=none; echo $?', "0")
        check('busybox cmp -s "$ed/ref" "$ed/out"; echo $?', "0")
        check('test "$(busybox readlink "$el")" = "${ef##*/}"; echo $?', "0")
    finally:
        check('busybox rm -rf -- "$ed"; echo $?', "0")
