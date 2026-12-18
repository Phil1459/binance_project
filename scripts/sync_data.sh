#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
source .env.sync
: "${SERVER_USER:?}" "${SERVER_HOST:?}" "${REMOTE_DATA_DIR:?}" "${LOCAL_DATA_DIR:?}"
PYTHON="${PYTHON:-.venv/bin/python}"
# Synchronize only published manifests; never copy live SQLite or partial files.
mkdir -p "$LOCAL_DATA_DIR/manifests"
LOCAL_DATA_DIR="$(realpath "$LOCAL_DATA_DIR")"
exec 9>"$LOCAL_DATA_DIR/.pipeline.lock"
flock -n 9 || { echo "Local data pipeline/sync already running" >&2; exit 1; }
remote="${SERVER_USER}@${SERVER_HOST}:${REMOTE_DATA_DIR%/}"
temp="$(mktemp -d)"
trap 'rm -rf -- "$temp"' EXIT
rsync -a -s --include='trades_*.done' --exclude='*' "$remote/manifests/" "$temp/"
shopt -s nullglob
for marker in "$temp"/trades_*.done; do
  name="${marker##*/}"
  [[ "$name" =~ ^trades_[0-9]{4}_[0-9]{2}_[0-9]{2}\.done$ ]] || exit 1
  local_marker="$LOCAL_DATA_DIR/manifests/$name"
  if [[ -f "$local_marker" ]]; then
    cmp -s "$marker" "$local_marker" || { echo "Published manifest conflict: $name" >&2; exit 1; }
    continue
  fi
  "$PYTHON" -m src.data_processing.manifest list "$marker" > "$temp/files"
  rsync -a -s --checksum --files-from="$temp/files" "$remote/" "$LOCAL_DATA_DIR/"
  "$PYTHON" -m src.data_processing.manifest verify "$marker" --root "$LOCAL_DATA_DIR"
  # Rename on the destination filesystem, with the local completion marker last.
  cp -- "$marker" "$local_marker.tmp"
  mv -- "$local_marker.tmp" "$local_marker"
  echo "Synchronized $name"
done
