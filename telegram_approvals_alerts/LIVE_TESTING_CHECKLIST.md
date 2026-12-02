# Live Integration & Staging Testing Checklist

Use this checklist when real Telegram credentials (`@BotFather` token + Chat IDs) and a live HTTPS Frappe Bench / ERPNext server are available.

---

## Pre-Flight Checks
- [ ] Server has valid **HTTPS** domain and TLS certificate (`https://<your-erpnext-domain>`).
- [ ] `host_name` in `site_config.json` uses `https://`.
- [ ] `telegram_approvals_alerts` installed and `bench --site <site> migrate` completed without errors.
- [ ] All 3 custom DocTypes exist in ERPNext: `Telegram Settings`, `Telegram User Mapping`, `Telegram Log`.
- [ ] Frappe scheduler is enabled (`bench --site <site> enable-scheduler`) and background workers are running.
- [ ] `hrms` app is installed if testing **Leave Application** and **Expense Claim** approvals.
- [ ] Default Outgoing **Email Account** is configured and tested in ERPNext.
- [ ] `TELEGRAM_MOCK_MODE=0` in `.env` and **Enable Mock Telegram API Mode** is unchecked in **Telegram Settings**.

---

## Bot & Webhook Verification
- [ ] Bot created via `@BotFather`; Bot Token entered into **Telegram Settings**.
- [ ] Strong `webhook_secret` generated (`openssl rand -hex 24`) and saved in **Telegram Settings**.
- [ ] Webhook registered via `setWebhook` (or `bench --site <site> execute telegram_approvals_alerts.services.telegram_service.register_webhook`).
- [ ] `getWebhookInfo` returns `"url"` matching `https://<domain>/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook` with zero `last_error_message`.
- [ ] Unauthorized webhook check: `curl -X POST https://<domain>/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook -d '{}'` returns **HTTP 401** and logs `webhook_auth_failed` in **Telegram Log**.

---

## User Mapping & Bot Commands
- [ ] Approver sends `/start` to bot -> receives their numeric Telegram Chat ID.
- [ ] Admin creates active **Telegram User Mapping** for the approver (`is_active = 1`, `can_approve_* = 1`).
- [ ] Approver sends `/status` -> bot displays their linked ERPNext user and permissions.
- [ ] Approver sends `/help` -> bot displays command list.

---

## Approval & Rejection Workflows
- [ ] **Purchase Order Approve:** Create Draft PO -> Telegram message received with Approve/Reject buttons -> click Approve -> PO submitted (`docstatus = 1`), buttons cleared, audit comment added, confirmation email queued.
- [ ] **Purchase Order Reject:** Create Draft PO -> click Reject -> PO `status` persisted as `Cancelled`, buttons cleared, audit comment added, no duplicate re-notification triggered.
- [ ] **Leave Application Approve & Reject:** Create Open Leave Application -> assigned `leave_approver` receives message -> Approve submits (`status = Approved`, `docstatus = 1`), Reject saves (`status = Rejected`, `docstatus = 0`).
- [ ] **Expense Claim Approve & Reject:** Create Draft Expense Claim -> assigned `expense_approver` receives message -> Approve submits (`approval_status = Approved`, `docstatus = 1`), Reject saves (`approval_status = Rejected`, `docstatus = 0`).
- [ ] **Active ERPNext Workflow Test:** Enable an ERPNext Workflow on PO -> verify Telegram Approve/Reject evaluates transitions as the mapped approver (not `Guest`) and advances `workflow_state`.

---

## Security & Duplicate Protection
- [ ] Unmapped Telegram user clicking Approve -> denied with `Access Denied`, document unchanged.
- [ ] Mapped user lacking `can_approve_*` flag -> denied with `Access Denied`, document unchanged.
- [ ] Mapped user whose ERPNext `User` is disabled (`enabled = 0`) -> denied immediately.
- [ ] Unassigned approver clicking Approve on Leave Application / Expense Claim -> denied unless HR Manager / Expense Approver / System Manager.
- [ ] Duplicate button click on already-processed document -> shows alert `ALREADY_PROCESSED`, clears buttons, does not re-submit.

---

## Scheduled Tasks & Email Alerts
- [ ] `send_daily_summary` runs via `bench execute` (and on cron `0 20 * * *`) -> delivers digest to Owner Chat ID + mapped `receive_daily_summary` users + System Manager emails.
- [ ] `send_overdue_invoice_reminders` runs via `bench execute` (and on cron `0 9 * * *`) -> alerts Accounts & Owner chats + Accounts role emails.
- [ ] With `enable_customer_email_reminders = 0` (default) -> zero emails sent to customers.
- [ ] With `enable_customer_email_reminders = 1` (staging test customer only) -> polite reminder email sent to test customer email.
- [ ] Inspect **Telegram Log** -> verify all payloads sanitize `token` / `secret` / `password` fields as `******`.
