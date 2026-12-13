#!/bin/bash
set -eu
export LC_ALL=C
thread='^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
cue='^AXS: worklist [0-9a-f]{16}$'
[[ $# == 3 && $1 == /* && -x $1 && $2 =~ $thread && $3 =~ $cue ]] || exit 64
unset AXS_COMMAND AXS_HOOK
exec "$1" queue --thread "$2" --message "$3"
