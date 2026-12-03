# ==============================================================================
# ERPNext v15 + HRMS v15 + telegram_approvals_alerts Custom Docker Image
# Built on the official frappe/erpnext:v15 runtime without modifying core files.
# ==============================================================================

FROM frappe/erpnext:v15

LABEL maintainer="Telegram Approvals Team"
LABEL description="ERPNext v15 + HRMS v15 + telegram_approvals_alerts Custom App"
LABEL app="telegram_approvals_alerts"

USER root

# Ensure git, curl, Node.js, npm, and yarn are available for HRMS & app installation
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    gnupg \
    && if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then \
        curl -fsSL https://deb.nodesource.com/setup_18.x | bash - && \
        apt-get install -y --no-install-recommends nodejs; \
    fi \
    && (command -v yarn >/dev/null 2>&1 || npm install -g yarn) \
    && rm -rf /var/lib/apt/lists/*

USER frappe
WORKDIR /home/frappe/frappe-bench

# Install Frappe HRMS (version-15) so Leave Application and Expense Claim DocTypes exist
RUN bench get-app --branch version-15 --skip-assets https://github.com/frappe/hrms.git

# Copy the custom app source into frappe-bench/apps/telegram_approvals_alerts
COPY --chown=frappe:frappe . /home/frappe/frappe-bench/apps/telegram_approvals_alerts

# Install custom app in editable mode + pytest into the bench virtualenv
RUN /home/frappe/frappe-bench/env/bin/pip install --no-cache-dir \
    -e /home/frappe/frappe-bench/apps/telegram_approvals_alerts \
    pytest

# Register apps in sites/apps.txt, build HRMS Desk assets, and clean node_modules cache
RUN grep -qxF "hrms" /home/frappe/frappe-bench/sites/apps.txt || \
    echo "hrms" >> /home/frappe/frappe-bench/sites/apps.txt && \
    grep -qxF "telegram_approvals_alerts" /home/frappe/frappe-bench/sites/apps.txt || \
    echo "telegram_approvals_alerts" >> /home/frappe/frappe-bench/sites/apps.txt && \
    cd /home/frappe/frappe-bench/apps/hrms && \
    yarn install --frozen-lockfile && \
    cd /home/frappe/frappe-bench && \
    bench build --app hrms && \
    rm -rf /home/frappe/frappe-bench/apps/hrms/node_modules /home/frappe/.cache/yarn && \
    mkdir -p /home/frappe/frappe-bench/sites/mock_telegram_logs

# Install site initialization and tester demo-seed scripts
USER root
COPY --chmod=755 docker/setup-site.sh /usr/local/bin/setup-telegram-site.sh
COPY --chmod=644 docker/bootstrap_tester_data.py /usr/local/bin/bootstrap_tester_data.py
USER frappe

# Default Mock Telegram Mode enabled for safe testing (override via .env / compose)
ENV TELEGRAM_MOCK_MODE=1 \
    MOCK_TELEGRAM_MODE=1 \
    TELEGRAM_MOCK_LOG_DIR=/home/frappe/frappe-bench/sites/mock_telegram_logs

EXPOSE 8000
