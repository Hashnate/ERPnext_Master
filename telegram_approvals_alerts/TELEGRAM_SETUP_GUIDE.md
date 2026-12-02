# Telegram Bot Setup Guide (`telegram_approvals_alerts`)

This guide provides step-by-step instructions to create your real Telegram bot, obtain your Bot Token and Chat IDs, configure **Telegram Settings** and **Telegram User Mapping** in ERPNext, and register/verify your HTTPS webhook.

> **Security Reminder:** Never commit real Bot Tokens, Webhook Secrets, or Chat IDs to Git. Store them only in ERPNext's encrypted **Telegram Settings** DocType or in an untracked `.env` file.

---

## Step 1: Create Your Bot and Obtain a Bot Token from `@BotFather`

1. Open Telegram (mobile or desktop) and search for the verified **`@BotFather`** account (`https://t.me/BotFather`).
2. Send `/newbot` to `@BotFather`.
3. Enter a **display name** for your bot (example: `Company ERP Approvals`).
4. Enter a **unique username** ending in `bot` (example: `company_erp_approvals_bot`).
5. `@BotFather` will reply with your **HTTP API Bot Token** in the format `<bot_id>:<secret>` (for example, `123456789:AA...`).
   - Copy this token securely. Do not share it or commit it to Git.
6. Configure bot commands in `@BotFather`:
   - Send `/setcommands`
   - Select your newly created bot
   - Paste:
     ```text
     start - Show your Telegram Chat ID for ERPNext linking
     status - View your linked ERPNext account and approval permissions
     help - Display available bot commands
     ```
7. *(Optional)* If you plan to send overdue alerts to a **Telegram Group** for the Accounts team:
   - Send `/setprivacy` to `@BotFather`, choose your bot, and set `Disable` if the bot should read commands in groups (or keep `Enable` if it only sends alerts).
   - Add your bot as a member of the Accounts Telegram group.

---

## Step 2: Generate a Strong Webhook Secret Token

Telegram sends this secret in the `X-Telegram-Bot-Api-Secret-Token` HTTP header on every incoming webhook call. `telegram_approvals_alerts` verifies it using constant-time comparison (`hmac.compare_digest`).

Generate a 48-character hex secret on your Linux/macOS server (or PowerShell):

```bash
openssl rand -hex 24
```

Save the generated string for both **Telegram Settings** and Telegram's `setWebhook` API call.

---

## Step 3: Obtain Real Telegram Chat IDs

> Note: Telegram requires users to initiate a chat with the bot (`/start`) before the bot can send private messages to them.

### Option A: Using Your Bot's `/start` Command (Recommended after Webhook Registration)
1. Open your bot in Telegram (`https://t.me/<your_bot_username>`).
2. Click **Start** (or send `/start`).
3. The bot replies immediately with:
   `Your Telegram Chat ID is: <NUMERIC_CHAT_ID>`

### Option B: Using Telegram `getUpdates` (Before Webhook Is Registered)
If your webhook is not registered yet:
1. Open your bot in Telegram and send `/start` (and send a message in your Accounts group if using a group).
2. Run:
   ```bash
   curl -s "https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getUpdates"
   ```
3. Locate `"chat": {"id": ...}` in the JSON response:
   - **Private user chat ID:** positive integer (e.g., `987654321` — replace with your actual value).
   - **Group / Supergroup chat ID:** negative integer (usually starts with `-100...`).

---

## Step 4: Configure `Telegram Settings` in ERPNext

1. Log in to ERPNext as a user with the **System Manager** role.
2. Search for **Telegram Settings** in the Awesome Bar.
3. Configure the fields:
   - **Enable Telegram Integration:** Checked (`1`)
   - **Enable Mock Telegram API Mode:** **Unchecked (`0`)** *(and ensure `TELEGRAM_MOCK_MODE=0` in `.env` / site config)*
   - **Telegram Bot Token:** Paste the Bot Token from `@BotFather`
   - **Bot Username:** `@<your_bot_username>`
   - **Webhook Secret Token:** Paste the secret token generated in Step 2
   - **Owner Telegram Chat ID:** Enter the owner's numeric Chat ID
   - **Accounts Team Chat ID:** Enter the accounts manager's Chat ID or Accounts Group ID
   - **Daily Summary Dispatch Time:** `20:00:00` *(note: Frappe scheduler cron runs at `0 20 * * *` site time)*
   - **Enable Customer Overdue Email Reminders:** Leave **Unchecked (`0`)** unless direct customer dunning emails are explicitly approved
   - **Feature Toggles:** Check **Enable Purchase Order Approvals**, **Enable Leave Application Approvals**, **Enable Expense Claim Approvals**, **Enable Daily Summary**, and **Enable Overdue Invoice Reminders** as required.
4. Click **Save**.
   - `TelegramSettings.validate()` automatically validates Chat ID & Bot Token formats and populates the read-only **Webhook URL** field:
     `https://<your-erpnext-domain>/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook`

---

## Step 5: Map Approvers in `Telegram User Mapping`

For every manager/approver who will click **Approve** or **Reject** in Telegram:
1. Ensure their ERPNext `User` account is active (`enabled = 1`) and has the required ERPNext permissions/roles (e.g., Purchase Manager, Leave Approver, Expense Approver, or System Manager).
2. Open **Telegram User Mapping** -> **New**.
3. Fill in:
   - **ERPNext User:** Select the user (e.g., `approver@yourcompany.com`)
   - **Telegram Chat ID:** Their numeric Telegram Chat ID from Step 3
   - **Telegram Username:** Optional handle (leading `@` is stripped automatically on save)
   - **Is Active:** Checked (`1`)
   - Check the specific permissions they hold:
     - `Can Approve Purchase Orders`
     - `Can Approve Leave Applications`
     - `Can Approve Expense Claims`
     - `Receive Daily Summary`
4. Click **Save**.

---

## Step 6: Register and Verify the HTTPS Webhook

Telegram Bot API **strictly requires HTTPS** (`https://...`) with a valid TLS certificate (not self-signed unless uploaded to Telegram, and not plain `http://`).

### Option A: Register via ERPNext Whitelisted Admin Method (Bench Console)
```bash
bench --site <your-site> execute telegram_approvals_alerts.services.telegram_service.register_webhook
bench --site <your-site> execute telegram_approvals_alerts.services.telegram_service.verify_bot_connection
```

### Option B: Register Directly via `curl`
```bash
curl -X POST "https://api.telegram.org/bot<YOUR_BOT_TOKEN>/setWebhook" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://<your-erpnext-domain>/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
    "secret_token": "<YOUR_WEBHOOK_SECRET_TOKEN>",
    "allowed_updates": ["message", "callback_query"]
  }'
```

Verify registration:
```bash
curl -s "https://api.telegram.org/bot<YOUR_BOT_TOKEN>/getWebhookInfo"
```

Expected response fields:
- `"ok": true`
- `"result.url"` matches your `https://.../api/method/telegram_approvals_alerts.api.webhook.telegram_webhook`
- `"result.last_error_message"` is absent / empty.

---

## Step 7: Test Real Messages Safely

1. Send `/start`, `/status`, and `/help` to your bot in Telegram.
   - `/status` should confirm your mapped ERPNext User and enabled approval checkboxes.
2. Create a low-value test **Purchase Order** in Draft (`docstatus = 0`).
3. Confirm the approver receives the Telegram message with **Approve** and **Reject** inline buttons.
4. Click **Approve** (or **Reject**) once, then inspect:
   - The Telegram message updates to show the decision, approver, and timestamp, and clears inline buttons.
   - Clicking a second time shows an alert notice (`ALREADY_PROCESSED`) without modifying the document.
   - ERPNext document timeline shows the audit comment (`Approved via Telegram` / `Rejected via Telegram`).
   - **Telegram Log** records both `Outbound` (`send_message`) and `Inbound` (`approve`/`reject`) entries with credentials masked.
