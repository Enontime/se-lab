#!/usr/bin/env bash
set -euo pipefail

budget="${1:-600}"
out="${2:-docs/lab4/v2/fuzz-linux}"
mkdir -p "$out"
start="$(date -u +%FT%TZ)"
printf 'started_utc=%s budget_seconds_per_target=%s seed=20261203\n' "$start" "$budget" > "$out/environment.txt"
python -VV >> "$out/environment.txt"
python -m pip show atheris >> "$out/environment.txt"
for mode in FZ-01 FZ-02 FZ-03; do
  mkdir -p "$out/$mode"
  code=0
  python -m scripts.lab4_v2_fuzz "$mode" "$out/$mode/corpus" \
    -seed=20261203 -max_len=128 -max_total_time="$budget" \
    -artifact_prefix="$out/$mode/" > "$out/$mode/run.log" 2>&1 || code=$?
  printf 'exit_code=%s finished_utc=%s\n' "$code" "$(date -u +%FT%TZ)" >> "$out/$mode/run.log"
done
