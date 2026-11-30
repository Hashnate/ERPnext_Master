# Docker Setup & Verification Guide
## Telegram-Based Approval and Notification System for ERPNext (`telegram_approvals_alerts`)

This guide is prepared for engineering supervisors and QA engineers to build, run, and verify the `telegram_approvals_alerts` custom Frappe app inside Docker.

---

## 📋 Overview of Docker Capabilities

We provide two distinct Docker workflows depending on testing needs:

| Mode | Configuration File | Purpose | Speed | Host Requirements |
| :--- | :--- | :--- | :--- | :--- |
| **Mode 1: Automated Test Runner** | `docker-compose.test.yml` / `Dockerfile.test` | Executes full 84-test unit and A/B comparative suite in a self-contained Linux container | ~15 seconds | Docker only |
| **Mode 2: Full Development Stack** | `docker-compose.yml` | Multi-container stack (MariaDB 10.6, Redis Cache, Redis Queue, App container) | ~1-2 minutes | Docker & Compose |

---

## 🚀 Quick Start: Automated Test Suite (Recommended for Supervisor)

To verify that the custom app and its 84 test cases pass inside a clean Linux container without any host dependencies:

### Step 1: Open Terminal in the App Directory
```bash
cd telegram_approvals_alerts
```

### Step 2: Build and Run Tests
```bash
# Option A: Using Docker Compose
docker compose -f docker-compose.test.yml up --build

# Option B: Using plain Docker CLI
docker build -f Dockerfile.test -t telegram_approvals_test .
docker run --rm telegram_approvals_test
```

### Expected Output:
```text
============================= test session starts ==============================
platform linux -- Python 3.11.x, pytest-9.x, pluggy-1.x
rootdir: /app
configfile: pyproject.toml
collected 84 items

telegram_approvals_alerts/tests/test_ab_testing.py ......                [  7%]
telegram_approvals_alerts/tests/test_approvals.py .................      [ 27%]
telegram_approvals_alerts/tests/test_bug_fixes.py ........              [ 36%]
telegram_approvals_alerts/tests/test_daily_summary.py .....             [ 42%]
telegram_approvals_alerts/tests/test_email_notifications.py ........     [ 52%]
telegram_approvals_alerts/tests/test_handlers.py ............           [ 66%]
telegram_approvals_alerts/tests/test_overdue_reminders.py ......        [ 73%]
telegram_approvals_alerts/tests/test_telegram_service.py ...........    [ 86%]
telegram_approvals_alerts/tests/test_webhook.py ...........             [100%]

============================== 84 passed in 1.2s ===============================
```

---

## ⚙️ Configuration & Environment Variables

Create your local `.env` configuration file from the provided template:

```bash
cp .env.example .env
```

Edit `.env` to supply optional test credentials (no secrets are committed):

```env
# Telegram Bot Token from @BotFather
TELEGRAM_BOT_TOKEN=7123456789:AAFlkjw-xyz...

# Secret token shared with Telegram webhook
TELEGRAM_WEBHOOK_SECRET=your_secure_hex_token_here

# Target Telegram Chat IDs
TELEGRAM_OWNER_CHAT_ID=123456789
TELEGRAM_ACCOUNTS_CHAT_ID=-987654321

# ERPNext Database & Admin
MYSQL_ROOT_PASSWORD=frappe
ADMIN_PASSWORD=admin
```

> **Security Note:** `.env` is listed in `.gitignore` and is strictly excluded from version control.

---

## 🏢 Multi-Service Environment (MariaDB + Redis)

To launch the multi-service development stack:

```bash
docker compose up -d
```

### Checking Services Status:
```bash
docker compose ps
```

### Viewing Logs:
```bash
docker compose logs -f telegram-app-runner
```

### Stopping Environment:
```bash
docker compose down
```

---

## 🌐 Live Webhook Staging Verification

When deploying on a live server or testing with live Telegram bots:

1. **Expose Local Port via Tunnel (e.g. ngrok or cloudflared):**
   ```bash
   ngrok http 8000
   ```
2. **Register Webhook with Telegram:**
   ```bash
   curl -X POST "https://api.telegram.org/bot<YOUR_BOT_TOKEN>/setWebhook" \
        -H "Content-Type: application/json" \
        -d '{
          "url": "https://<your-tunnel-subdomain>.ngrok-free.app/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
          "secret_token": "<YOUR_WEBHOOK_SECRET>",
          "allowed_updates": ["message", "callback_query"]
        }'
   ```
3. **Check Webhook Registration Status:**
   ```bash
   curl -s "https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getWebhookInfo" | jq
   ```

---

## ❓ What to Do If Docker Is Not Installed

If running on a host where Docker is not yet installed:

### For Windows:
1. Download and install **[Docker Desktop for Windows](https://www.docker.com/products/docker-desktop/)**.
2. Ensure **WSL 2 backend** is enabled during installation.
3. Start Docker Desktop and verify from PowerShell:
   ```powershell
   docker --version
   docker compose version
   ```

### For Ubuntu / Debian Linux:
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
```

---

## 🧪 Verification Matrix of What Was Tested

All 84 automated tests inside the Docker test runner validate:
- **Purchase Order Approvals:** Draft checks, inline button callback parsing, permission gates, doc submission, audit trails.
- **Leave Application Approvals:** Assigned approver enforcement, HR role overrides, submit/reject transitions.
- **Expense Claim Approvals:** Multi-status checking (`approval_status` & `status`), submit/reject transitions.
- **Authorization & Security:** Unmapped users blocked, deactivated ERPNext users blocked, deleted users blocked.
- **Duplicate Click Guard:** Concurrent/repeated button clicks intercepted with `ALREADY_PROCESSED`, buttons stripped from message.
- **Webhook Security:** HMAC constant-time secret token header authentication (`X-Telegram-Bot-Api-Secret-Token`).
- **Daily Owner Summary:** Financial performance aggregation (Sales, Collections, POs, Pending items), HTML generation.
- **Overdue Invoice Reminders:** AR aging calculation (`due_date` vs `nowdate`), internal alerts, customer reminder safety guard.
- **Native SMTP Delivery:** Direct delegation to `frappe.sendmail`, error logging, credential protection.
- **Audit Logging:** Inbound/Outbound logs in `Telegram Log` DocType with sensitive token masking (`******`).
