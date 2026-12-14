"""
Live Telegram Bot API & getUpdates Callback Bridge Verification Script.

Runs ONLY when RUN_LIVE_TELEGRAM=1 and MOCK_TELEGRAM_MODE=0.
1. Verifies Bot Token via Telegram getMe (never prints token or secrets).
2. Clears any stale webhook (deleteWebhook) so getUpdates polling receives real user button taps.
3. Creates live ERPNext + HRMS documents (Purchase Order, Leave Application, Expense Claim)
   triggering real Telegram approval cards with Approve/Reject inline buttons.
4. Dispatches Daily Owner Summary and Overdue Invoice Reminder to Telegram.
5. Polls getUpdates for up to BRIDGE_TIMEOUT_SECONDS and forwards raw Telegram callback
   JSON payloads directly to ERPNext's live webhook endpoint
   (/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook) with
   X-Telegram-Bot-Api-Secret-Token so all sender, chat ID, callback data, and
   permission validations execute inside ERPNext itself.
6. Exports sanitized verification evidence (zero tokens or secrets).
"""

import datetime
import json
import os
import sys
import time
import urllib.request
from typing import Any, Dict, List, Optional

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)

from bootstrap_tester_data import assign_expense_claim_cost_center, ensure_company_cost_center
from verify_live_qa_extended import _HttpSession


def _telegram_api_call(token: str, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def forward_update_to_erpnext_webhook(
    http: _HttpSession,
    update: Dict[str, Any],
    webhook_secret: str = "",
) -> tuple[int, Dict[str, Any]]:
    """Forward a raw Telegram update payload directly to ERPNext's live webhook endpoint."""
    headers = {"Content-Type": "application/json"}
    if webhook_secret:
        headers["X-Telegram-Bot-Api-Secret-Token"] = webhook_secret
    return http.post_json(
        "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
        update,
        headers=headers,
    )


def build_sanitized_telegram_summary(
    bot_info: Dict[str, Any],
    created_docs: Dict[str, str],
    callback_results: List[Dict[str, Any]],
    doc_states: Dict[str, Any],
) -> Dict[str, Any]:
    """Build credential-free verification summary for live Telegram QA."""
    return {
        "bot_username": bot_info.get("username"),
        "bot_id": bot_info.get("id"),
        "created_docs": created_docs,
        "callbacks_processed": len(callback_results),
        "callback_results": callback_results,
        "final_document_states": doc_states,
    }


def main() -> None:
    if os.environ.get("RUN_LIVE_TELEGRAM", "0").strip() not in ("1", "true", "True"):
        print("[live-telegram] RUN_LIVE_TELEGRAM is not enabled; skipping.")
        return

    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    frontend_url = os.environ.get("FRONTEND_URL", "http://frontend:8080").strip()
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    webhook_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    owner_chat_id = os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
    timeout_sec = int(os.environ.get("BRIDGE_TIMEOUT_SECONDS", "180").strip() or "180")
    out_json = os.environ.get(
        "LIVE_TELEGRAM_RESULTS_JSON", "/home/frappe/frappe-bench/sites/live_telegram_results.json"
    ).strip()

    if not bot_token or not owner_chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_CHAT_ID must be set.")

    os.chdir(bench_sites)
    import frappe
    from telegram_approvals_alerts.services.telegram_service import is_mock_mode_enabled, sanitize_payload

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()

    try:
        assert not is_mock_mode_enabled(), (
            "Mock Mode must be disabled (MOCK_TELEGRAM_MODE=0) for live Telegram verification."
        )

        me_res = _telegram_api_call(bot_token, "getMe")
        assert me_res.get("ok"), f"Telegram getMe failed: {sanitize_payload(me_res)}"
        bot_info = me_res.get("result") or {}
        print(f"[live-telegram] Connected to @{bot_info.get('username')} (id={bot_info.get('id')})")

        # Ensure getUpdates is active during this temporary cloud QA run
        del_res = _telegram_api_call(bot_token, "deleteWebhook", {"drop_pending_updates": True})
        assert del_res.get("ok"), f"deleteWebhook failed: {sanitize_payload(del_res)}"

        company = frappe.db.get_single_value("Global Defaults", "default_company") or "Demo Agri Corp"
        supplier = frappe.get_all("Supplier", limit=1, pluck="name")[0]
        item_code = frappe.get_all("Item", filters={"is_stock_item": 0}, limit=1, pluck="name")[0]
        employee = frappe.get_all("Employee", limit=1, pluck="name")[0]
        leave_type = (
            "Casual Leave"
            if frappe.db.exists("Leave Type", "Casual Leave")
            else frappe.get_all("Leave Type", filters={"is_lwp": 0, "is_compensatory": 0}, limit=1, pluck="name")[0]
        )
        claim_type = frappe.get_all("Expense Claim Type", limit=1, pluck="name")[0]
        payable_acc = frappe.db.get_value(
            "Company", company, "default_expense_claim_payable_account"
        ) or frappe.db.get_value("Account", {"company": company, "account_type": "Payable", "is_group": 0}, "name")
        cost_center = ensure_company_cost_center(frappe, company)
        today = datetime.date.today()

        # 1. Purchase Order -> triggers Telegram card
        po = frappe.get_doc(
            {
                "doctype": "Purchase Order",
                "supplier": supplier,
                "company": company,
                "transaction_date": today.isoformat(),
                "schedule_date": (today + datetime.timedelta(days=5)).isoformat(),
                "items": [{"item_code": item_code, "qty": 1, "rate": 120.0}],
            }
        )
        po.insert(ignore_permissions=True)

        # 2. Leave Application -> triggers Telegram card
        leave_day = (today + datetime.timedelta(days=25)).isoformat()
        la = frappe.get_doc(
            {
                "doctype": "Leave Application",
                "employee": employee,
                "leave_type": leave_type,
                "company": company,
                "from_date": leave_day,
                "to_date": leave_day,
                "leave_approver": "Administrator",
                "status": "Open",
                "description": "Live Cloud QA Leave Verification",
            }
        )
        la.insert(ignore_permissions=True)

        # 3. Expense Claim -> triggers Telegram card
        ec = frappe.get_doc(
            {
                "doctype": "Expense Claim",
                "employee": employee,
                "company": company,
                "posting_date": today.isoformat(),
                "expense_approver": "Administrator",
                "payable_account": payable_acc,
                "cost_center": cost_center,
                "approval_status": "Draft",
                "remark": "Live Cloud QA Expense Verification",
                "expenses": [
                    {
                        "expense_date": today.isoformat(),
                        "expense_type": claim_type,
                        "cost_center": cost_center,
                        "amount": 45.0,
                        "sanctioned_amount": 45.0,
                    }
                ],
            }
        )
        assign_expense_claim_cost_center(frappe, ec, cost_center)
        ec.insert(ignore_permissions=True)
        frappe.db.commit()

        created_docs = {
            "Purchase Order": po.name,
            "Leave Application": la.name,
            "Expense Claim": ec.name,
        }
        print(f"[live-telegram] Created live test docs & sent approval cards: {created_docs}")

        # 4. Daily Summary & Overdue Reminders
        from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary
        from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders

        frappe.db.set_single_value("Telegram Settings", "enable_customer_email_reminders", 0)
        frappe.db.commit()
        send_daily_summary()
        send_overdue_invoice_reminders()

        # 5. Poll getUpdates and forward callbacks directly to ERPNext live webhook
        http = _HttpSession(frontend_url)
        target_names = set(created_docs.values())
        matched_docs = set()
        callback_results: List[Dict[str, Any]] = []
        offset = 0
        deadline = time.time() + timeout_sec

        print(f"[live-telegram] Waiting up to {timeout_sec}s for real button taps on {sorted(target_names)}...")
        while time.time() < deadline and len(matched_docs) < len(target_names):
            upd_res = _telegram_api_call(
                bot_token,
                "getUpdates",
                {"offset": offset, "timeout": 10, "allowed_updates": ["callback_query", "message"]},
            )
            for upd in upd_res.get("result") or []:
                offset = max(offset, int(upd.get("update_id", 0)) + 1)
                status_code, resp_body = forward_update_to_erpnext_webhook(http, upd, webhook_secret)
                cb = upd.get("callback_query") or {}
                cb_data = cb.get("data", "")
                msg_obj = resp_body.get("message") if isinstance(resp_body, dict) else resp_body
                safe_entry = {
                    "update_id": upd.get("update_id"),
                    "kind": "callback_query" if cb else "message",
                    "callback_data": cb_data,
                    "http_status": status_code,
                    "webhook_response": sanitize_payload(msg_obj),
                }
                callback_results.append(safe_entry)
                print(f"[live-telegram] Forwarded update {upd.get('update_id')} -> HTTP {status_code}: {safe_entry}")
                if cb_data and ":" in cb_data:
                    _, _, ref_name = cb_data.split(":", 2)
                    if ref_name in target_names:
                        matched_docs.add(ref_name)
            if len(matched_docs) < len(target_names):
                time.sleep(2)

        frappe.db.commit()
        doc_states = {}
        for dt, dn in created_docs.items():
            frappe.clear_document_cache(dt, dn)
            d = frappe.get_doc(dt, dn)
            doc_states[f"{dt}:{dn}"] = {
                "docstatus": d.docstatus,
                "status": getattr(d, "status", None),
                "approval_status": getattr(d, "approval_status", None),
            }

        summary = build_sanitized_telegram_summary(bot_info, created_docs, callback_results, doc_states)
        with open(out_json, "w", encoding="utf-8") as jf:
            json.dump(summary, jf, indent=2)

        assert len(matched_docs) == len(target_names), (
            f"Timed out waiting for all 3 Telegram button taps. Matched: {sorted(matched_docs)}, Expected: {sorted(target_names)}"
        )
        print(f"[live-telegram] SUCCESS: All 3 Telegram approval callbacks verified: {doc_states}")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
