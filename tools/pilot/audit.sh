#!/bin/sh
# usage: [PYTHON=python3.11+] audit.sh AXS COMMONS LOG   (AXS: the operator's axs command)
[ "$#" -eq 3 ] || { echo "usage: audit.sh AXS COMMONS LOG" >&2; exit 2; }
reply=$(mktemp) || exit 2
trap 'rm -f -- "$reply"' EXIT
"$1" audit --commons "$2" --artifacts > "$reply"
code=$?
"${PYTHON:-python3}" -I -B "$(dirname -- "$0")/audit_line.py" "$reply" "$code" --log "$3"
