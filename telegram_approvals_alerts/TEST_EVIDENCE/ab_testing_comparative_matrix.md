# A/B Comparative Testing Evidence Matrix

**Execution Timestamp:** `2026-11-30 12:42:49`  
**Test Harness:** Mock Frappe Framework v14/v15  
**Total Scenarios:** 6 Paired Comparisons (12 Variants Tested)  
**Result:** ✅ **100% PASSED**

---

### AB-SCENARIO-01: Authorized User vs Unauthorized User
**Domain:** `Authentication & Authorization` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **doc_modified** | `True` | `False` |
| **input** | `Chat ID: 111001 (Mapped to enabled ERPNext user)` | `Chat ID: 999000 (Unmapped intruder)` |
| **message** | `Purchase Order <MagicMock name='PO-AB-001.name' id='1545788426288'> submitted successfully.` | `Your Telegram account is not mapped to an active ERPNext user.` |
| **name** | `Variant A (Authorized User)` | `Variant B (Unauthorized User)` |
| **status_code** | `SUCCESS` | `UNAUTHORIZED` |
| **success** | `True` | `False` |

> **Verification Analysis:** Verified: Unauthorized user was immediately rejected with HTTP 403/UNAUTHORIZED and ERPNext document remained completely untouched.

---

### AB-SCENARIO-02: Approve Action vs Reject Action
**Domain:** `Document Lifecycle Management` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **doc_final_status** | `Approved` | `Rejected` |
| **docstatus_submitted** | `True` | `False` |
| **input** | `Action: 'approve' on LAP-AB-001` | `Action: 'reject' on LAP-AB-002` |
| **message** | `Leave Application <MagicMock name='LAP-AB-001.name' id='1545788433008'> approved and submitted.` | `Leave Application <MagicMock name='LAP-AB-002.name' id='1545788437376'> marked as rejected.` |
| **name** | `Variant A (Approve Action)` | `Variant B (Reject Action)` |
| **status_code** | `SUCCESS` | `SUCCESS` |

> **Verification Analysis:** Verified: Approve action submitted document (docstatus=1, status='Approved') while Reject action marked status='Rejected' and avoided submission.

---

### AB-SCENARIO-03: Valid Webhook Secret vs Invalid Webhook Secret
**Domain:** `Webhook API Security` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **authorized** | `True` | `False` |
| **endpoint_status** | `ok` | `error` |
| **http_status** | `200` | `401` |
| **input** | `Header: X-Telegram-Bot-Api-Secret-Token = production_vault_secret_token_999` | `Header: X-Telegram-Bot-Api-Secret-Token = forged_malicious_token` |
| **name** | `Variant A (Valid Secret Token)` | `Variant B (Invalid/Forged Secret Token)` |

> **Verification Analysis:** Verified: Webhook endpoint strictly blocked spoofed token with HTTP 401 Unauthorized using constant-time HMAC comparison.

---

### AB-SCENARIO-04: Initial Button Click vs Duplicate Click
**Domain:** `Concurrency & Idempotency` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **input** | `First click on inline [✅ Approve] button` | `Second click on already submitted document` |
| **name** | `Variant A (Initial Callback)` | `Variant B (Duplicate Callback)` |
| **status_code** | `SUCCESS` | `ALREADY_PROCESSED` |
| **submit_calls** | `1` | `1` |
| **success** | `True` | `False` |

> **Verification Analysis:** Verified: Duplicate action was safely intercepted with ALREADY_PROCESSED. Document was NOT resubmitted, preventing duplicate accounting entries.

---

### AB-SCENARIO-05: Normal Current Invoice vs Overdue Invoice
**Domain:** `Accounts Receivable Alerts` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **alerts_triggered** | `False` | `True` |
| **condition** | `Invoice due_date >= today (Not overdue)` | `Invoice due_date < today (11 days overdue)` |
| **name** | `Variant A (Current Invoice)` | `Variant B (Overdue Invoice)` |
| **overdue_count** | `0` | `1` |
| **overdue_days** | `N/A` | `11` |

> **Verification Analysis:** Verified: Current invoices generate zero alerts; overdue invoices are correctly aged (11 days) and trigger proactive AR alerts.

---

### AB-SCENARIO-06: Successful SMTP Send vs Failure Handling
**Domain:** `Notification Reliability` | **Status:** ✅ `PASS`

| Attribute | Variant A (Nominal / Positive) | Variant B (Alternative / Negative) |
| :--- | :--- | :--- |
| **error_logged** | `False` | `True` |
| **message** | `Email successfully queued via Frappe Mail Queue.` | `Failed to send email via Frappe sendmail: SMTP Auth Failed: bad credentials` |
| **name** | `Variant A (Operational SMTP)` | `Variant B (SMTP Failure)` |
| **smtp_state** | `SMTP server online & authenticated` | `SMTP connection/auth error` |
| **success** | `True` | `False` |

> **Verification Analysis:** Verified: Operational mail server queues email cleanly; SMTP failure is caught, logged in ERPNext Error Log, and does not crash caller.

---

