# ==============================================================================
# ERPNext v15 + HRMS v15 + telegram_approvals_alerts Custom Docker Image
# Official two-stage frappe_docker build (frappe/build:v15 -> frappe/base:v15).
# Core ERPNext & Frappe files remain 100% unmodified.
# ==============================================================================

FROM frappe/build:v15 AS builder

USER frappe

# Define ERPNext v15 + HRMS v15 bundle manifest
RUN cat << 'EOF' > /tmp/apps.json
[
  {
    "url": "https://github.com/frappe/erpnext",
    "branch": "version-15"
  },
  {
    "url": "https://github.com/frappe/hrms",
    "branch": "version-15"
  }
]
EOF

# Initialize Frappe Bench with ERPNext v15 + HRMS v15 and build frontend assets
RUN bench init \
    --apps_path=/tmp/apps.json \
    --frappe-branch=version-15 \
    --frappe-path=https://github.com/frappe/frappe \
    --no-procfile \
    --no-backups \
    --skip-redis-config-generation \
    --verbose \
    /home/frappe/frappe-bench

# Copy custom app source and install into bench virtualenv (plus pytest for in-container verification)
COPY --chown=frappe:0 . /home/frappe/frappe-bench/apps/telegram_approvals_alerts

RUN cd /home/frappe/frappe-bench && \
    /home/frappe/frappe-bench/env/bin/pip install --no-cache-dir \
      -e /home/frappe/frappe-bench/apps/telegram_approvals_alerts \
      pytest && \
    ls -1 apps > sites/apps.txt && \
    echo "{}" > sites/common_site_config.json && \
    cp -r sites/assets assets && \
    rm -rf sites/assets && \
    mkdir -p sites/mock_telegram_logs && \
    find apps -mindepth 1 -path "*/.git" | xargs rm -rf && \
    chmod -R g=u /home/frappe/frappe-bench

# ==============================================================================
# Runtime Stage
# ==============================================================================
FROM frappe/base:v15 AS runtime

LABEL maintainer="Telegram Approvals Team"
LABEL description="ERPNext v15 + HRMS v15 + telegram_approvals_alerts Custom App"
LABEL app="telegram_approvals_alerts"

USER frappe
WORKDIR /home/frappe/frappe-bench

COPY --from=builder --chown=frappe:0 /home/frappe/frappe-bench /home/frappe/frappe-bench

USER root
COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY --chmod=755 docker/start.sh /usr/local/bin/start.sh
COPY --chmod=755 docker/setup-site.sh /usr/local/bin/setup-telegram-site.sh
COPY --chmod=644 docker/bootstrap_tester_data.py /usr/local/bin/bootstrap_tester_data.py
USER frappe

VOLUME [ \
  "/home/frappe/frappe-bench/sites", \
  "/home/frappe/frappe-bench/logs" \
]

# Default Mock Telegram Mode enabled for safe testing (override via .env / compose)
ENV TELEGRAM_MOCK_MODE=1 \
    MOCK_TELEGRAM_MODE=1 \
    TELEGRAM_MOCK_LOG_DIR=/home/frappe/frappe-bench/sites/mock_telegram_logs

EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["start.sh"]
