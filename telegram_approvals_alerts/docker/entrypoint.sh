#!/usr/bin/env bash
set -e

umask 0002

ASSETS_PATH="/home/frappe/frappe-bench/sites/assets"
BAKED_PATH="/home/frappe/frappe-bench/assets"

echo "Linking fresh assets to sites volume..."
mkdir -p "$(dirname "$ASSETS_PATH")"
if [ "$(readlink "$ASSETS_PATH" 2>/dev/null || true)" != "$BAKED_PATH" ]; then
  rm -rf "$ASSETS_PATH"
  ln -sfn "$BAKED_PATH" "$ASSETS_PATH" || true
fi

exec "$@"
