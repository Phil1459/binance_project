#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
PYTHON="${PYTHON:-.venv/bin/python}"

# Read the same configuration as the Python modules; do not source .env as Bash.
DATA_DIR="$("$PYTHON" -c 'from config.data_settings import DATA_DIR; print(DATA_DIR)')"
STAGING_DIR="$DATA_DIR/staging"
SOURCE_DIR="$STAGING_DIR"
INTERVAL=1
KEEP_SOURCE=false
DAY=""
while (( $# )); do
  case "$1" in
    --source-dir) SOURCE_DIR="$(realpath "$2")"; shift 2 ;;
    --interval) INTERVAL="$2"; shift 2 ;;
    --date) DAY="$2"; shift 2 ;;
    --keep-source) KEEP_SOURCE=true; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [[ "$SOURCE_DIR" != "$STAGING_DIR" && "$KEEP_SOURCE" != true ]]; then
  echo "External sources require --keep-source" >&2; exit 2
fi
"$PYTHON" -c 'from src.data_processing.common import interval_ms; import sys; interval_ms(int(sys.argv[1]))' "$INTERVAL"
mkdir -p "$DATA_DIR/manifests" "$STAGING_DIR"
exec 9>"$DATA_DIR/.pipeline.lock"
flock -n 9 || { echo "Pipeline already running" >&2; exit 1; }
shopt -s nullglob
TODAY="$(date -u +%Y_%m_%d)"

process_day() (
  set -euo pipefail
  local source="$1" day marker raw_list raw bars dist
  local -a outputs=()
  day="${source##*/}"; day="${day#trades_}"; day="${day%.sqlite}"
  marker="$DATA_DIR/manifests/trades_${day}.done"
  if [[ ! -f "$marker" ]]; then
    raw_list="$("$PYTHON" -m src.data_processing.convert_trades "$source")"
    [[ -n "$raw_list" ]]
    while IFS= read -r raw; do
      bars="$("$PYTHON" -m src.data_processing.build_bars "$raw" --interval "$INTERVAL")"
      dist="$("$PYTHON" -m src.data_processing.build_price_distribution "$raw" --interval "$INTERVAL")"
      outputs+=("$raw" "$bars" "$dist")
    done <<< "$raw_list"
    "$PYTHON" -m src.data_processing.manifest create --interval "$INTERVAL" "$source" "${outputs[@]}"
  fi
  # Also on retries: never delete a source unless its published archive matches.
  "$PYTHON" -m src.data_processing.manifest verify "$marker" --source "$source" --interval "$INTERVAL"
  if [[ "$KEEP_SOURCE" == false ]]; then
    rm -- "$source"
  fi
  echo "Completed $day (keep_source=$KEEP_SOURCE)"
)

for source in "$SOURCE_DIR"/trades_*.sqlite; do
  name="${source##*/}"
  [[ "$name" =~ ^trades_([0-9]{4}_[0-9]{2}_[0-9]{2})\.sqlite$ ]] || continue
  day="${BASH_REMATCH[1]}"
  [[ "$day" < "$TODAY" ]] || continue
  [[ -z "$DAY" || "$day" == "$DAY" ]] || continue
  if [[ ! -f "$source.done" ]]; then
    echo "Skipping unsealed database: $source" >&2
    continue
  fi
  # Fail fast. The source survives; the next run retries it.
  process_day "$source"
done
