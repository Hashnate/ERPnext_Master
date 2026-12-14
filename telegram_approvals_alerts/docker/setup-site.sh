#!/usr/bin/env bash
# ==============================================================================
# Idempotent ERPNext Site Provisioning & App Installation Script
# Runs inside the create-site container on stack startup.
# ==============================================================================
set -euo pipefail

BENCH_DIR="/home/frappe/frappe-bench"
SITE_NAME="${SITE_NAME:-frontend}"
MYSQL_ROOT_PASSWORD="${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD must be set}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:?ADMIN_PASSWORD must be set}"

cd "${BENCH_DIR}"

echo "=========================================================="
echo " Provisioning ERPNext Site: ${SITE_NAME}"
echo " Mock Telegram Mode: ${MOCK_TELEGRAM_MODE:-${TELEGRAM_MOCK_MODE:-1}}"
echo "=========================================================="

# Wait for MariaDB and Redis endpoints
wait-for-it -t 120 mariadb:3306
wait-for-it -t 120 redis-cache:6379
wait-for-it -t 120 redis-queue:6379

# Ensure mock log directory exists in persistent sites volume
mkdir -p "${BENCH_DIR}/sites/mock_telegram_logs"

# Ensure apps.txt includes all installed bench apps
for app in frappe erpnext hrms app_installer telegram_approvals_alerts; do
    if [ -d "${BENCH_DIR}/apps/${app}" ] && ! grep -qxF "${app}" "${BENCH_DIR}/sites/apps.txt"; then
        echo "${app}" >> "${BENCH_DIR}/sites/apps.txt"
    fi
done

is_site_app_installed() {
    local target_app="$1"
    bench --site "${SITE_NAME}" list-apps | awk '{print $1}' | grep -qxF "${target_app}"
}

if [ ! -f "${BENCH_DIR}/sites/${SITE_NAME}/site_config.json" ]; then
    echo "[1/4] Creating new ERPNext site '${SITE_NAME}' with available bench apps..."
    INSTALL_ARGS=(--install-app erpnext --install-app hrms)
    if [ -d "${BENCH_DIR}/apps/app_installer" ]; then
        INSTALL_ARGS+=(--install-app app_installer)
    fi
    if [ -d "${BENCH_DIR}/apps/telegram_approvals_alerts" ]; then
        INSTALL_ARGS+=(--install-app telegram_approvals_alerts)
    fi
    bench new-site "${SITE_NAME}" \
        --mariadb-user-host-login-scope='%' \
        --db-root-username=root \
        --db-root-password="${MYSQL_ROOT_PASSWORD}" \
        --admin-password="${ADMIN_PASSWORD}" \
        "${INSTALL_ARGS[@]}" \
        --set-default
else
    echo "[1/4] Existing site '${SITE_NAME}' detected; verifying app installation..."
    for app in hrms app_installer telegram_approvals_alerts; do
        if [ -d "${BENCH_DIR}/apps/${app}" ] && ! is_site_app_installed "${app}"; then
            bench --site "${SITE_NAME}" install-app "${app}"
        fi
    done
fi

echo "[2/4] Running database migrations..."
bench --site "${SITE_NAME}" migrate

echo "[3/4] Enabling Frappe scheduler..."
bench --site "${SITE_NAME}" enable-scheduler

if is_site_app_installed "telegram_approvals_alerts"; then
    echo "[4/4] Configuring Telegram Settings & seeding tester environment..."
    SITE_NAME="${SITE_NAME}" /home/frappe/frappe-bench/env/bin/python /usr/local/bin/bootstrap_tester_data.py
else
    echo "[4/4] Deferring Telegram bootstrap until telegram_approvals_alerts is installed via App Installer."
fi

echo "=========================================================="
echo " Site '${SITE_NAME}' is ready!"
echo "=========================================================="
