# Tester Guide — ERPNext Telegram Approval & Notification System

This guide explains how an independent QA tester can start the Docker stack, log in to ERPNext, and test every implemented feature safely in **Mock Telegram API Mode** (`MOCK_TELEGRAM_MODE=1`).

---

## 1. Starting the Environment & Logging In

1. Copy `.env.example` to `.env` inside `telegram_approvals_alerts/` and set your local test passwords (`ADMIN_PASSWORD` and `MYSQL_ROOT_PASSWORD`).
2. Start the stack:
   ```bash
   docker compose up -d
   ```
3. Wait until `create-site` finishes (`docker compose logs -f create-site` prints `Site 'frontend' is ready!`), and confirm `backend` and `frontend` are `healthy`:
   ```bash
   docker compose ps
   ```
4. Open **ERPNext** in your browser:
   - **URL:** `http://localhost:8080`
   - **Username:** `Administrator`
   - **Password:** the `ADMIN_PASSWORD` configured in your `.env`
5. Open **Mailpit** (captures all outgoing ERPNext emails locally):
   - **URL:** `http://localhost:8025`

> **Verify Mock Mode is Active:** Search for **Telegram Settings** in ERPNext's search bar (`Ctrl+G`). Confirm **Enable Telegram Integration** is checked, **Enable Mock Telegram API Mode** is checked, and Owner/Accounts Chat IDs are set to `MOCK-OWNER-CHAT-001` and `MOCK-ACCOUNTS-CHAT-002`.

---

## 2. How Mock vs Real Messages Are Distinguished

- In Mock Mode, **zero HTTP requests** are sent to `api.telegram.org`.
- Every simulated message logged to **Telegram Log** uses:
  - `Action`: `mock_send_message`
  - `Telegram Chat ID`: `MOCK-CHAT-...`, `MOCK-OWNER-CHAT-001`, or `MOCK-ACCOUNTS-CHAT-002`
  - `Request Payload` & `Response Payload`: contains `"mock_mode": true` and `"username": "mock_erpnext_approvals_bot"`
- Structured JSONL and readable session logs are persisted inside the Docker `sites` volume at `/home/frappe/frappe-bench/sites/mock_telegram_logs/mock_telegram_messages.jsonl` and `mock_telegram_session.log` (prefixed with `[MOCK]`).
- Real Telegram messages (only when `MOCK_TELEGRAM_MODE=0` and `TELEGRAM_MOCK_MODE=0`) use `Action: send_message`, real numeric Chat IDs, and omit `mock_mode: true`.

---

## 3. Feature-by-Feature Testing Walkthrough

Before running `curl` API examples below, save your authenticated ERPNext session cookie:
```bash
curl -c cookies.txt -X POST http://localhost:8080/api/method/login \
  -H "Content-Type: application/json" \
  -d '{"usr":"Administrator","pwd":"<YOUR_ADMIN_PASSWORD>"}'
```

### A. Purchase Order Approve & Reject
1. In ERPNext (`http://localhost:8080`), open **Purchase Order > New Purchase Order**.
2. Select Supplier **`Fresh Harvest Co-op`**, add item **`FERTILIZER-50KG`** (Qty `10`, Rate `150`), and click **Save** (leave in **Draft**).
3. Open **Telegram Log** (`/app/telegram-log`): confirm an `Outbound` / `Success` record (`action = mock_send_message`) was created for this Purchase Order with inline `app:PO:<PO-NAME>` and `rej:PO:<PO-NAME>` buttons.
4. Open **Mailpit** (`http://localhost:8025`): confirm the `"Approval Required: Purchase Order ..."` email arrived.
5. **Simulate Approve Click:**
   ```bash
   curl -b cookies.txt -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action \
     -H "Content-Type: application/json" \
     -d '{"doctype":"Purchase Order","docname":"<PO-NAME>","action":"approve"}'
   ```
   - Reload the Purchase Order in ERPNext: verify status is **Submitted** (`docstatus = 1`) and the timeline contains **`Approved via Telegram`**.
   - Check **Mailpit**: verify the `[Approved] Purchase Order ... updated via Telegram` confirmation email arrived.
   - Click Approve a second time with the same command: verify it returns `ALREADY_PROCESSED` and does not re-submit.
6. **Simulate Reject Click:** Create a second Draft Purchase Order (`<PO-NAME-2>`) and run the same command with `"action":"reject"`:
   - Reload `<PO-NAME-2>`: verify status is **Cancelled** and the timeline shows **`Rejected via Telegram`**.

### B. Leave Application Approve & Reject
1. In ERPNext, open **Leave Application > New Leave Application**.
   - Ensure a **Leave Allocation** exists for Employee **Ruwan Fernando** (or select Leave Type `Leave Without Pay` if no paid balance is allocated), set dates, set **Leave Approver** = `Administrator`, and click **Save** (status `Open`).
2. Verify **Telegram Log** shows `mock_send_message` for `Leave Application`.
3. **Simulate Approve:**
   ```bash
   curl -b cookies.txt -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action \
     -H "Content-Type: application/json" \
     -d '{"doctype":"Leave Application","docname":"<LEAVE-NAME>","action":"approve"}'
   ```
   - Verify Leave Application status becomes **Approved** (`docstatus = 1`) with an audit comment.
4. **Simulate Reject:** Create another Open Leave Application (`<LEAVE-NAME-2>`) and call with `"action":"reject"`:
   - Verify status becomes **Rejected**.

### C. Expense Claim Approve & Reject
1. In ERPNext, open **Expense Claim > New Expense Claim** for Employee **Ruwan Fernando** (`Expense Approver` = `Administrator`), add an expense line (e.g., `Travel`, amount `125`), and click **Save** (Approval Status `Draft`).
2. Verify **Telegram Log** shows `mock_send_message` for `Expense Claim`.
3. **Simulate Approve / Reject:**
   ```bash
   curl -b cookies.txt -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.simulate_approval_action \
     -H "Content-Type: application/json" \
     -d '{"doctype":"Expense Claim","docname":"<EXP-NAME>","action":"approve"}'
   ```
   - Test both `"approve"` (`approval_status = Approved`, `docstatus = 1`) and `"reject"` (`approval_status = Rejected`) on a second claim.

### D. Daily Owner Summary
1. Trigger the daily summary immediately (without waiting for the `20:00` cron):
   ```bash
   curl -b cookies.txt -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.trigger_daily_summary
   ```
2. Check **Telegram Log** for `action = daily_summary` and `action = mock_send_message` (`chat = MOCK-OWNER-CHAT-001`), and check **Mailpit** for `Daily Business Summary - <date>`.

### E. Overdue Invoice Reminders & Customer Email Guard
1. In ERPNext, create and **Submit** a **Sales Invoice** for **`AgriMart Retailers`** with **Due Date** set in the past (e.g., 7 days ago) so `outstanding_amount > 0`.
2. Trigger overdue reminders immediately:
   ```bash
   curl -b cookies.txt -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.trigger_overdue_reminders
   ```
3. Check **Telegram Log** for `overdue_alert` and `mock_send_message` to `MOCK-ACCOUNTS-CHAT-002` and `MOCK-OWNER-CHAT-001`.
4. Confirm **no email** was sent to `billing@agrimart.mock` while `Enable Customer Overdue Email Reminders` is unchecked (`0`).
5. Optionally check `Enable Customer Overdue Email Reminders` in **Telegram Settings**, re-run `trigger_overdue_reminders`, and verify Mailpit receives the polite reminder email for `billing@agrimart.mock`.

### F. Inspecting All Simulated Telegram Messages & Audit Logs
- **In ERPNext UI:** Open **Telegram Log** (`/app/telegram-log`).
- **Via API:**
  ```bash
  curl -b cookies.txt "http://localhost:8080/api/method/telegram_approvals_alerts.api.mock_testing.get_mock_telegram_logs?limit=25"
  ```
- **Inside Container Volume:**
  ```bash
  docker compose exec backend tail -n 50 /home/frappe/frappe-bench/sites/mock_telegram_logs/mock_telegram_session.log
  ```

### G. Webhook & Bot Commands (`/start`, `/status`, `/help`)
Test the webhook endpoint directly in Mock Mode:
```bash
curl -X POST http://localhost:8080/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook \
  -H "Content-Type: application/json" \
  -d '{"update_id":1001,"message":{"message_id":1,"chat":{"id":"MOCK-OWNER-CHAT-001"},"from":{"id":"MOCK-OWNER-CHAT-001","first_name":"Tester"},"text":"/status"}}'
```
