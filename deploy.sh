#!/usr/bin/env bash
set -euo pipefail

SITE="${1:-}"
BENCH_DIR="${2:-$HOME/frappe-bench}"
MASTER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PLUGINS=(
  "worksight_hrms"
  "telegram_approvals_alerts"
  "erpnext_sri_lanka"
)

if [[ -z "$SITE" ]]; then
  echo "Usage: ./deploy.sh <site-name> [bench-dir]"
  echo "Example: ./deploy.sh erp.localhost ~/frappe-bench"
  exit 1
fi

if [[ ! -d "$BENCH_DIR/sites/$SITE" ]]; then
  echo "Error: Site '$SITE' not found in $BENCH_DIR/sites/"
  echo "Available sites:"
  ls -1 "$BENCH_DIR/sites"
  exit 1
fi

PYTHON_BIN="$BENCH_DIR/env/bin/python"
APPS_TXT="$BENCH_DIR/sites/apps.txt"

cd "$BENCH_DIR"

for app in "${PLUGINS[@]}"; do
  SRC="$MASTER_DIR/$app"
  DEST="$BENCH_DIR/apps/$app"

  if [[ ! -f "$SRC/pyproject.toml" && ! -f "$SRC/setup.py" ]]; then
    echo "Skipping '$app' (no pyproject.toml or setup.py found at $SRC)"
    continue
  fi

  echo "==> Linking $app..."
  if [[ -d "$DEST" && ! -L "$DEST" ]]; then
    echo "    $DEST already exists as a directory; keeping existing directory."
  else
    ln -sfn "$SRC" "$DEST"
  fi

  echo "==> Installing Python package for $app..."
  if command -v uv >/dev/null 2>&1; then
    uv pip install --quiet --no-deps -e "$DEST" --python "$PYTHON_BIN"
  else
    "$BENCH_DIR/env/bin/pip" install --quiet --no-deps -e "$DEST"
  fi

  # Ensure apps.txt ends with a newline before appending
  if [[ -f "$APPS_TXT" ]] && [[ -s "$APPS_TXT" ]] && [[ "$(tail -c1 "$APPS_TXT" | wc -l)" -eq 0 ]]; then
    echo "" >> "$APPS_TXT"
  fi
  if ! grep -qxF "$app" "$APPS_TXT"; then
    echo "$app" >> "$APPS_TXT"
  fi

  if bench --site "$SITE" list-apps | awk '{print $1}' | grep -qxF "$app"; then
    echo "    $app is already installed on $SITE."
  else
    echo "==> Installing $app on $SITE..."
    bench --site "$SITE" install-app "$app"
  fi
done

echo "==> Running migrate and clearing cache on $SITE..."
bench --site "$SITE" migrate
bench --site "$SITE" clear-cache

echo "Done! All available plugins deployed to $SITE."