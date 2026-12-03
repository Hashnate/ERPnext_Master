# Telegram Approvals and Alerts for ERPNext

A custom Frappe / ERPNext application bridging **ERPNext** (Purchase Orders, Sales Invoices, Payment Entries) and **Frappe HRMS** (Leave Applications, Expense Claims) with **Telegram Bot API** (including an offline-safe **Mock Telegram API Mode**) and **native Frappe SMTP email notifications**.

> **Core Integrity Guarantee:** Zero ERPNext or Frappe core files are modified. Everything runs as an independent custom Frappe app (`telegram_approvals_alerts`).

---

## Key Features

- **Interactive Telegram Approvals & Rejections:** Inline `Approve` / `Reject` buttons for **Purchase Orders**, **Leave Applications**, and **Expense Claims**.
- **Mock Telegram API Mode (`MOCK_TELEGRAM_MODE=1`):** Safe testing out of the box without any real `@BotFather` token or Telegram Chat ID. Clearly tags simulated messages in `Telegram Log` (`mock_mode: true`) and persistent JSONL/text logs (`mock_telegram_messages.jsonl`, `mock_telegram_session.log`).
- **Role & Permission Enforcement:** Checks active `Telegram User Mapping`, `tabUser.enabled`, assigned approver fields (`leave_approver`, `expense_approver`), ERPNext permissions, and active ERPNext Workflows (with fail-closed error handling and session user restoration).
- **Duplicate Click & Replay Protection:** Blocks repeat clicks (`ALREADY_PROCESSED`), clears inline buttons on decision, and deduplicates `callback_query.id` via Frappe Redis cache.
- **Automated Daily Business Summary:** Scheduled daily (`0 20 * * *`) financial & pending approvals digest sent to the owner/managers via Telegram and email.
- **Overdue Invoice Reminders:** Scheduled daily (`0 9 * * *`) Accounts Receivable alert for overdue Sales Invoices. Customer email reminders remain **disabled (`0`) by default** for safety.
- **Native Email Notifications + Local Mailpit UI:** Uses `frappe.sendmail()` without hardcoded SMTP passwords. In Docker test mode, **Mailpit** captures all outgoing emails so testers can inspect them in a browser.
- **Full Audit Trail:** Records outbound/inbound events in `Telegram Log` (with token/secret masking `******`) and adds decision comments to approved/rejected documents.

---

## Docker Image Details

- **Default Local Image Name & Tag:** `telegram-approvals-erpnext:v15`
- **Base Stack:** `frappe/erpnext:v15` + `frappe/hrms` (`version-15`) + `telegram_approvals_alerts`
- **Compose Services:** `mariadb` (10.6), `redis-cache`, `redis-queue`, `mailpit`, `configurator`, `create-site`, `backend`, `frontend` (Nginx on `:8080`), `websocket`, `queue-short`, `queue-long`, `scheduler`

---

## Quick Start for Tester (Docker Desktop)

### 1. Prerequisites
- Install **[Docker Desktop](https://www.docker.com/products/docker-desktop/)** (Windows / macOS) or Docker Engine + Compose v2 (Linux).
- Ensure at least **8 GB RAM** and **15 GB free disk space** are allocated to Docker.

### 2. Obtain the Image
Either **load the exported TAR** provided by the developer:
```bash
docker load -i telegram-approvals-erpnext-v15.tar
```
Or **pull from a container registry** (if published):
```bash
docker pull <dockerhub-username>/telegram-approvals-erpnext:v15
```
Or **build locally** from this directory:
```bash
cd telegram_approvals_alerts
docker build -t telegram-approvals-erpnext:v15 .
```

### 3. Configure Environment Variables
Copy `.env.example` to `.env` (never commit `.env`):
```bash
cp .env.example .env
```
Review `.env` and set your local test `ADMIN_PASSWORD` and `MYSQL_ROOT_PASSWORD`. Keep `MOCK_TELEGRAM_MODE=1` and `TELEGRAM_MOCK_MODE=1` enabled for safe testing. If you pulled from a registry, set `ERPNEXT_TELEGRAM_IMAGE=<dockerhub-username>/telegram-approvals-erpnext:v15` in `.env`.

### 4. Start All Containers
```bash
docker compose up -d
```
Watch initial site provisioning (takes ~1–3 minutes on first run while `create-site` initializes MariaDB, installs `erpnext`, `hrms`, and `telegram_approvals_alerts`, runs migrations, and seeds demo records):
```bash
docker compose logs -f create-site
```
Verify all services are healthy/running:
```bash
docker compose ps
```

### 5. Access in Browser
- **ERPNext Web UI:** `http://localhost:8080`
  - **Username:** `Administrator`
  - **Password:** the `ADMIN_PASSWORD` value you set in `.env`
- **Mailpit Email Inspector (Local SMTP):** `http://localhost:8025`

See **[TESTER_GUIDE.md](TESTER_GUIDE.md)** for step-by-step instructions to test every approval flow, daily summary, overdue invoice reminders, email alerts, and Telegram logs.

---

## Switching to Real Telegram Bot API (Production)

To switch from Mock Mode to real Telegram:
1. Obtain a Bot Token from `@BotFather` and a webhook secret (`openssl rand -hex 24`).
2. Update `.env`:
   ```env
   MOCK_TELEGRAM_MODE=0
   TELEGRAM_MOCK_MODE=0
   TELEGRAM_BOT_TOKEN=<your-bot-token>
   TELEGRAM_BOT_USERNAME=@your_bot_username
   TELEGRAM_WEBHOOK_SECRET=<your-webhook-secret>
   TELEGRAM_OWNER_CHAT_ID=<owner-numeric-chat-id>
   TELEGRAM_ACCOUNTS_CHAT_ID=<accounts-chat-or-group-id>
   ```
3. Recreate containers (`docker compose up -d --force-recreate`) and uncheck **Enable Mock Telegram API Mode** in ERPNext **Telegram Settings** if needed.
4. Expose ERPNext over **HTTPS** and register the webhook via `Telegram Settings` / `register_webhook` (see [TELEGRAM_SETUP_GUIDE.md](TELEGRAM_SETUP_GUIDE.md)).

---

## Automated Unit & Mock Tests

### Run Locally with Python
```bash
cd telegram_approvals_alerts
python -m pytest -v --tb=short
python run_mock_simulation.py
```

### Run Inside Isolated Test Container
```bash
docker compose -f docker-compose.test.yml up --build
```

### Run Inside Live ERPNext Bench Container
```bash
docker compose exec backend /home/frappe/frappe-bench/env/bin/pytest -v --tb=short /home/frappe/frappe-bench/apps/telegram_approvals_alerts
```

---

## Exporting & Distributing the Docker Image

### Export Image as a TAR Archive
```bash
# Uncompressed TAR
docker save -o telegram-approvals-erpnext-v15.tar telegram-approvals-erpnext:v15

# Or gzip-compressed TAR (smaller for sharing)
docker save telegram-approvals-erpnext:v15 | gzip > telegram-approvals-erpnext-v15.tar.gz
```
The tester loads it with:
```bash
docker load -i telegram-approvals-erpnext-v15.tar
# (or: docker load -i telegram-approvals-erpnext-v15.tar.gz)
```

### Push Image to Docker Hub (or Another Registry)
```bash
docker login
docker tag telegram-approvals-erpnext:v15 <dockerhub-username>/telegram-approvals-erpnext:v15
docker push <dockerhub-username>/telegram-approvals-erpnext:v15
```
The tester can then pull and run it by setting `ERPNEXT_TELEGRAM_IMAGE=<dockerhub-username>/telegram-approvals-erpnext:v15` in `.env` and running `docker compose up -d`.

---

## Documentation Index

- **[TESTER_GUIDE.md](TESTER_GUIDE.md)** — Tester login, Mock Mode UI & API walkthrough for every feature
- **[FEATURE_TEST_REPORT.md](FEATURE_TEST_REPORT.md)** — Feature-wise verification & test status report
- **[TELEGRAM_SETUP_GUIDE.md](TELEGRAM_SETUP_GUIDE.md)** — Live `@BotFather` and HTTPS webhook setup
- **[PRODUCTION_DEPLOYMENT_GUIDE.md](PRODUCTION_DEPLOYMENT_GUIDE.md)** — Production hardening checklist
- **[DOCKER_GUIDE.md](DOCKER_GUIDE.md)** — Additional Docker test-runner notes
