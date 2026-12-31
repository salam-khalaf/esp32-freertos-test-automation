#!/usr/bin/env bash
# Exit codes: 0 pass, 1 verification/runner failure, 2 invalid input, 124 deadline.
set -u
set -o pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd) || exit 1
profile=nominal
port=""
deadline=12s
out="${OUT_DIR:-$root/runs}"

usage() {
    echo "Usage: $0 --port DEVICE [--case nominal|dropout] [--timeout 12s] [--out DIR]"
}

while (( $# )); do
    case "$1" in
        --port|--case|--timeout|--out)
            if (( $# < 2 )); then usage >&2; exit 2; fi
            case "$1" in
                --port) port=$2 ;;
                --case) profile=$2 ;;
                --timeout) deadline=$2 ;;
                --out) out=$2 ;;
            esac
            shift 2 ;;
        --help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [[ $profile != nominal && $profile != dropout ]]; then
    echo "ERROR: choose --case nominal or dropout." >&2
    exit 2
fi
if [[ ! $deadline =~ ^[0-9]+([.][0-9]+)?[sm]?$ || $deadline =~ ^0+([.]0+)?[sm]?$ ]]; then
    echo "ERROR: specify a positive timeout in seconds or minutes." >&2
    exit 2
fi
if ! mkdir -p -- "$out"; then exit 1; fi
timestamp=$(date -u +%Y%m%dT%H%M%SZ) || exit 1
run=$(mktemp -d -- "$out/$timestamp-$profile.XXXXXX") || exit 1

if [[ -z $port || ! -c $port || ! -r $port || ! -w $port ]]; then
    printf 'ERROR: a readable and writable serial device is required: %s\n' "$port" |
        tee "$run/test.log" >&2
    exit 2
fi

printf 'case=%s port=%s timeout=%s log=%s\n' "$profile" "$port" "$deadline" "$run/test.log"
# The lock prevents two local invocations from mixing commands on one device.
device=$(readlink -f -- "$port") || exit 1
lock_file="${XDG_RUNTIME_DIR:-/tmp}/esp32-test-$UID-${device//\//_}.lock"
flock -n -E 1 "$lock_file" timeout --kill-after=2s "$deadline" \
    python3 "$root/host/check_telemetry.py" --port "$port" --case "$profile" \
    2>&1 | tee "$run/test.log"
codes=("${PIPESTATUS[@]}")
(( codes[1] == 0 )) || exit 1
case "${codes[0]}" in
    0) exit 0 ;;
    124) echo "FAIL: overall test deadline exceeded." | tee -a "$run/test.log" >&2; exit 124 ;;
    137) echo "FAIL: runner was forcibly terminated." | tee -a "$run/test.log" >&2; exit 1 ;;
    *) echo "FAIL: see $run/test.log" >&2; exit 1 ;;
esac
