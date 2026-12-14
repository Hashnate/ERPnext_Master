#!/usr/bin/env bash
set -e

GUNICORN_THREADS=${GUNICORN_THREADS:-4}
GUNICORN_WORKERS=${GUNICORN_WORKERS:-2}
GUNICORN_TIMEOUT=${GUNICORN_TIMEOUT:-120}

WSGI_APP="frappe.app:application"
if /home/frappe/frappe-bench/env/bin/python -c "import telegram_approvals_alerts.wsgi" >/dev/null 2>&1; then
  WSGI_APP="telegram_approvals_alerts.wsgi:application"
fi

echo "Booting Gunicorn (${WSGI_APP}) with ${GUNICORN_WORKERS} workers and ${GUNICORN_THREADS} threads..."

exec /home/frappe/frappe-bench/env/bin/gunicorn \
  --chdir=/home/frappe/frappe-bench/sites \
  --bind=0.0.0.0:8000 \
  --threads="$GUNICORN_THREADS" \
  --workers="$GUNICORN_WORKERS" \
  --worker-class=gthread \
  --worker-tmp-dir=/dev/shm \
  --timeout="$GUNICORN_TIMEOUT" \
  --preload \
  "$WSGI_APP"
