#!/bin/sh
set -eu
# ninit places this process in the requested group before dropping privileges.
test "$UNIT_SV_READY_FD" = 3
test "$(id -u)" = 45701
( exec 3>&-; while :; do :; done ) &
( exec 3>&-; while :; do :; done ) &
printf y >&3
exec 3>&-
while :; do :; done
