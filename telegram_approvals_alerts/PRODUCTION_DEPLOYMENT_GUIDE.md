# Production Deployment Guide (`telegram_approvals_alerts`)

This guide covers installing, migrating, securing, and operating `telegram_approvals_alerts` on a live Linux **Frappe Bench / ERPNext** server.

---

## 1. Compatibility & Prerequisites

### Platform & Stack Requirements
- **OS:** Ubuntu 22.04 LTS or Debian 12 (Linux Frappe Bench environment)
- **Frappe / ERPNext:** Tested against **ERPNext `17.0.0-dev` / Frappe `>=17.0.0-dev`** schema and conventions; compatible with Frappe v14–v17 APIs (`frappe.model.workflow`, `frappe.sendmail`, `frappe.whitelist(..., methods=["POST"])`).
- **HRMS (`hrms`) App Dependency:**
  - In ERPNext v14+, **Leave Application** and **Expense Claim** reside in the separate `hrms` app rather than `erpnext` core.
  - Install `hrms` on your site if you require Leave Application and Expense Claim approvals.
  - If `hrms` is not installed, `daily_summary.py` safely skips `Leave Application` and `Expense Claim` pending counts without interrupting Purchase Order counts or currency detection.
- **Database & Services:** MariaDB 10.6+, Redis (cache & queue), Supervisor / systemd workers, and Nginx with valid **TLS/SSL (HTTPS)**.

### Core Integrity Guarantee
- Zero ERPNext or Frappe core files are modified. All logic resides inside the standalone `telegram_approvals_alerts` app.

---

## 2. Installing the App on Frappe Bench

```bash
# 1. Switch to your bench directory
cd /home/frappe/frappe-bench

# 2. Fetch the app from the risna branch
bench get-app https://github.com/Hashnate/ERPnext_Dev_Sri.git --branch risna telegram_approvals_alerts

# 3. Install Python package in editable mode (if needed)
bench pip install -e apps/telegram_approvals_alerts

# 4. Install the app on your target site
bench --site <your-site> install-app telegram_approvals_alerts

# 5. Run database migrations to create/sync Telegram Settings, Telegram User Mapping, and Telegram Log
bench --site <your-site> migrate

# 6. Clear caches and restart bench
bench --site <your-site> clear-cache
bench restart
```

---

## 3. HTTPS & Reverse Proxy Requirements

Telegram Bot API **requires HTTPS** on ports `443`, `80`, `88`, or `8443` (standard `443` via Nginx + Let's Encrypt is recommended).

1. Ensure `host_name` in `sites/<your-site>/site_config.json` uses `https://`:
   ```json
   {
     "host_name": "https://erp.yourdomain.com"
   }
   ```
   `TelegramSettings.validate()` uses `frappe.utils.get_url()` to construct `webhook_url`.
2. Ensure Nginx forwards the `X-Telegram-Bot-Api-Secret-Token` header unchanged to Gunicorn/Frappe:
   - By default Nginx passes standard custom headers unless `underscores_in_headers` is needed (note: `X-Telegram-Bot-Api-Secret-Token` uses hyphens, so Nginx forwards it by default, and `webhook.py` checks headers case-insensitively).
3. Verify HTTPS certificate chain with:
   ```bash
   curl -I https://erp.yourdomain.com/api/method/ping
   ```
4. `TelegramBotClient.set_webhook()` explicitly rejects non-`https://` URLs in real mode.

---

## 4. Production Environment & Mock Mode Switch

Ensure Mock Mode is **disabled** in production:
- In `.env` (if used): `TELEGRAM_MOCK_MODE=0`
- In ERPNext **Telegram Settings**: uncheck **Enable Mock Telegram API Mode** (`mock_mode = 0`) and check **Enable Telegram Integration** (`enabled = 1`).
- Configure **Telegram Bot Token**, **Webhook Secret Token**, **Owner Telegram Chat ID**, and **Accounts Team Chat ID** in **Telegram Settings** (or via environment variables `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_OWNER_CHAT_ID`, `TELEGRAM_ACCOUNTS_CHAT_ID` as fallback).

---

## 5. Scheduler Configuration & Background Jobs

`telegram_approvals_alerts/hooks.py` defines explicit cron schedules (with duplicate `daily` entries removed):

| Cron Expression | Function | Purpose |
| :--- | :--- | :--- |
| `0 9 * * *` | `telegram_approvals_alerts.tasks.overdue_reminders.send_overdue_invoice_reminders` | Scans overdue submitted `Sales Invoice` records and alerts Accounts & Owner |
| `0 20 * * *` | `telegram_approvals_alerts.tasks.daily_summary.send_daily_summary` | Aggregates daily Sales, Collections, POs, and Pending Approvals |

Enable the Frappe scheduler on your site:
```bash
bench --site <your-site> enable-scheduler
bench --site <your-site> doctor
```

Manual verification via Bench:
```bash
bench --site <your-site> execute telegram_approvals_alerts.tasks.daily_summary.send_daily_summary
bench --site <your-site> execute telegram_approvals_alerts.tasks.overdue_reminders.send_overdue_invoice_reminders
```

---

## 6. Native SMTP Email Setup

`telegram_approvals_alerts` uses `frappe.sendmail()` exclusively—zero SMTP credentials are stored in app code.
1. Go to **Settings > Email Account** in ERPNext.
2. Configure your outgoing SMTP account and mark **Default Outgoing**.
3. Click **Send Test Email** to verify SMTP connectivity.
4. Keep **Enable Customer Overdue Email Reminders** unchecked (`0`) in **Telegram Settings** unless you intentionally want direct customer dunning emails sent automatically.

---

## 7. Running Automated Tests Inside Frappe Bench

```bash
bench --site <your-site> run-tests --app telegram_approvals_alerts
```

Or run the standalone pytest suite from the app root:
```bash
cd /home/frappe/frappe-bench/apps/telegram_approvals_alerts
pytest -v --tb=short
```

---

## 8. Monitoring & Audit Logs

- **Telegram Log DocType:** Every outbound message, inbound webhook callback, webhook auth failure, daily summary run, and overdue reminder run is recorded with sanitized payloads (`token`, `secret`, `password`, `key`, and `bot<token>` URLs masked as `******`).
- **Frappe Error Log:** Failed email dispatches are logged under `"Telegram Approvals Email Service"`.
- **Document Timeline:** Approved and rejected documents record an HTML comment with the ERPNext User, Telegram username/ID, and timestamp.
