#!/bin/sh
# usage: [PYTHON=python3.11+] audit.sh AXS COMMONS LOG   (AXS: the operator's axs command)
[ "$#" -eq 3 ] || { echo "usage: audit.sh AXS COMMONS LOG" >&2; exit 2; }
reply=$(mktemp) || exit 2
trap 'rm -f -- "$reply"' EXIT
# Keep the same locked file description from capture through append.
exec 9<> "$3"
"${PYTHON:-python3}" -I -B -c 'import fcntl; fcntl.flock(9, fcntl.LOCK_EX)' || exit 2
"$1" audit --commons "$2" --artifacts > "$reply" 9>&-
code=$?
"${PYTHON:-python3}" -I -B "$(dirname -- "$0")/audit_line.py" "$reply" "$code" --log-fd 9
