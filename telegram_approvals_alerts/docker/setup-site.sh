#!/usr/bin/env bash
# ==============================================================================
# Bench Integration Script for telegram_approvals_alerts
# Installs and validates the app inside a live Frappe Bench instance
# ==============================================================================

set -e

SITE_NAME="${SITE_NAME:-test.localhost}"
APP_NAME="telegram_approvals_alerts"
BENCH_DIR="/home/frappe/frappe-bench"

echo "=========================================================="
echo " Starting telegram_approvals_alerts Bench Integration"
echo " Target Site: ${SITE_NAME}"
echo "=========================================================="

cd "${BENCH_DIR}"

# 1. Install Python dependencies
echo "[1/4] Installing application in development mode..."
bench pip install -e "apps/${APP_NAME}"

# 2. Install app into site
echo "[2/4] Installing ${APP_NAME} into site ${SITE_NAME}..."
bench --site "${SITE_NAME}" install-app "${APP_NAME}"

# 3. Migrate DocTypes and schema
echo "[3/4] Running database migrations..."
bench --site "${SITE_NAME}" migrate

# 4. Run automated test suite
echo "[4/4] Running automated test suite inside Frappe Bench..."
bench --site "${SITE_NAME}" run-tests --app "${APP_NAME}"

echo "=========================================================="
echo " Integration & Verification Completed Successfully!"
echo "=========================================================="
