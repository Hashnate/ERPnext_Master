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
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)

from bootstrap_tester_data import assign_expense_claim_cost_center, ensure_company_cost_center
from verify_live_qa_extended import _HttpSession

_BOT_URL_TOKEN_RE = re.compile(r"(/bot)([^/\s]+)")


def _mask_token(text: Any) -> str:
    return _BOT_URL_TOKEN_RE.sub(r"\1******", str(text))


def _is_truthy(val: Optional[str]) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _telegram_api_call(token: str, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        body = _mask_token(exc.read().decode("utf-8", errors="replace"))
        raise RuntimeError(f"Telegram API {method} HTTP {exc.code}: {body}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Telegram API {method} network error: {_mask_token(exc.reason)}") from None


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


def collect_outbound_delivery_evidence(
    outbound_logs: List[Dict[str, Any]],
    expected_targets: List[Tuple[Any, ...]],
    allowed_chat_ids: Iterable[str],
    sanitize_fn: Optional[Callable[[Any], Any]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Validate outbound Telegram Log records created during this run and extract
    sanitized API success status and Telegram message IDs for each expected target.

    Each entry in `expected_targets` may be `(label, reference_doctype, reference_name)`
    or `(label, reference_doctype, reference_name, required_chat_ids)`. When
    `required_chat_ids` is provided, duplicate IDs are deduplicated and every unique
    intended chat must have a successful delivery with zero failed attempts.
    """
    allowed_set = {str(cid).strip() for cid in allowed_chat_ids if str(cid).strip()}
    sanitizer = sanitize_fn or _mask_token
    parsed_logs: List[Dict[str, Any]] = []
    unauthorized_deliveries: List[Dict[str, Any]] = []

    for row in outbound_logs:
        chat_id = str(row.get("telegram_chat_id") or "").strip()
        raw_resp = row.get("response_payload")
        if isinstance(raw_resp, dict):
            resp_obj: Any = raw_resp
        elif isinstance(raw_resp, str) and raw_resp.strip():
            try:
                resp_obj = json.loads(raw_resp)
            except Exception:
                resp_obj = {"raw": sanitizer(raw_resp)}
        else:
            resp_obj = {}

        resp_dict = resp_obj if isinstance(resp_obj, dict) else {}
        message_id = resp_dict.get("message_id")
        is_valid_msg_id = isinstance(message_id, int) and not isinstance(message_id, bool) and message_id > 0
        is_success = row.get("status") == "Success" and is_valid_msg_id

        error_detail = None
        if not is_success:
            raw_err = resp_dict.get("description") or resp_dict.get("error") or resp_dict
            error_detail = sanitizer(raw_err)

        entry = {
            "log_name": row.get("name"),
            "reference_doctype": row.get("reference_doctype"),
            "reference_name": row.get("reference_name"),
            "chat_id": chat_id,
            "status": row.get("status"),
            "success": is_success,
            "message_id": message_id if is_valid_msg_id else None,
            "error": error_detail,
        }
        parsed_logs.append(entry)

        if chat_id not in allowed_set:
            unauthorized_deliveries.append(
                {
                    "log_name": row.get("name"),
                    "reference_doctype": row.get("reference_doctype"),
                    "reference_name": row.get("reference_name"),
                    "chat_id": chat_id,
                }
            )

    deliveries: List[Dict[str, Any]] = []
    for target in expected_targets:
        if len(target) == 4:
            label, ref_dt, ref_dn, raw_required_chats = target
        elif len(target) == 3:
            label, ref_dt, ref_dn = target
            raw_required_chats = ()
        else:
            raise ValueError(f"Expected 3-tuple or 4-tuple target, got: {target!r}")

        required_chats = list(
            dict.fromkeys(str(cid).strip() for cid in (raw_required_chats or ()) if str(cid).strip())
        )
        matching = [
            e for e in parsed_logs if e["reference_doctype"] == ref_dt and e["reference_name"] == ref_dn
        ]
        succeeded = [e for e in matching if e["success"]]
        failed = [e for e in matching if not e["success"]]
        succeeded_chats = {e["chat_id"] for e in succeeded if e["chat_id"]}
        missing_chats = [cid for cid in required_chats if cid not in succeeded_chats]
        all_succeeded = bool(succeeded) and not failed and not missing_chats

        deliveries.append(
            {
                "message_type": label,
                "reference_doctype": ref_dt,
                "reference_name": ref_dn,
                "success": all_succeeded,
                "delivery_count": len(succeeded),
                "message_ids": [e["message_id"] for e in succeeded],
                "expected_chat_ids": required_chats,
                "missing_chat_ids": missing_chats,
                "chat_ids": sorted({e["chat_id"] for e in matching if e["chat_id"]}),
                "log_names": [e["log_name"] for e in matching if e["log_name"]],
                "errors": [e["error"] for e in failed if e.get("error")],
            }
        )

    return deliveries, unauthorized_deliveries


def build_sanitized_telegram_summary(
    bot_info: Dict[str, Any],
    created_docs: Dict[str, str],
    callback_results: List[Dict[str, Any]],
    doc_states: Dict[str, Any],
    outbound_deliveries: Optional[List[Dict[str, Any]]] = None,
    wait_for_callbacks: bool = False,
    timeout_seconds: Optional[int] = None,
    run_started_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Build credential-free verification summary for live Telegram QA."""
    deliveries = outbound_deliveries or []
    summary: Dict[str, Any] = {
        "bot_username": bot_info.get("username"),
        "bot_id": bot_info.get("id"),
        "created_docs": created_docs,
        "outbound_verified_count": sum(1 for d in deliveries if d.get("success")),
        "outbound_expected_count": len(deliveries),
        "outbound_deliveries": deliveries,
        "callback_wait_enabled": bool(wait_for_callbacks),
        "callback_wait_skipped": not bool(wait_for_callbacks),
        "bridge_timeout_seconds": timeout_seconds,
        "callbacks_processed": len(callback_results),
        "callback_results": callback_results,
        "final_document_states": doc_states,
    }
    if run_started_at is not None:
        summary["run_started_at"] = str(run_started_at)
    return summary


def main() -> None:
    if not _is_truthy(os.environ.get("RUN_LIVE_TELEGRAM", "0")):
        print("[live-telegram] RUN_LIVE_TELEGRAM is not enabled; skipping.")
        return

    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    frontend_url = os.environ.get("FRONTEND_URL", "http://frontend:8080").strip()
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    webhook_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    owner_chat_id = os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
    accounts_chat_id = os.environ.get("TELEGRAM_ACCOUNTS_CHAT_ID", "").strip() or owner_chat_id
    wait_for_callbacks = _is_truthy(os.environ.get("TELEGRAM_WAIT_FOR_CALLBACKS", "0"))
    timeout_sec = int(os.environ.get("BRIDGE_TIMEOUT_SECONDS", "180").strip() or "180")
    out_json = os.environ.get(
        "LIVE_TELEGRAM_RESULTS_JSON", "/home/frappe/frappe-bench/sites/live_telegram_results.json"
    ).strip()

    if not bot_token or not owner_chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_OWNER_CHAT_ID must be set.")
    if owner_chat_id.startswith("MOCK-") or accounts_chat_id.startswith("MOCK-"):
        raise RuntimeError("Authorized live Telegram chat IDs cannot use MOCK- placeholders.")

    allowed_chat_ids = {owner_chat_id, accounts_chat_id}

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

        if wait_for_callbacks:
            # Ensure getUpdates is active during optional interactive callback verification
            del_res = _telegram_api_call(bot_token, "deleteWebhook", {"drop_pending_updates": True})
            assert del_res.get("ok"), f"deleteWebhook failed: {sanitize_payload(del_res)}"

        # Lock Telegram Settings & mappings exclusively to authorized owner/accounts chats and keep customer emails off
        settings = frappe.get_single("Telegram Settings")
        settings.enabled = 1
        settings.mock_mode = 0
        settings.owner_chat_id = owner_chat_id
        settings.accounts_chat_id = accounts_chat_id
        settings.enable_po_approval = 1
        settings.enable_leave_approval = 1
        settings.enable_expense_approval = 1
        settings.enable_daily_summary = 1
        settings.enable_overdue_reminders = 1
        settings.enable_customer_email_reminders = 0
        settings.save(ignore_permissions=True)

        for mapping_row in frappe.get_all(
            "Telegram User Mapping",
            filters={"is_active": 1},
            fields=["name", "user", "telegram_chat_id"],
        ):
            row_chat = str(mapping_row.get("telegram_chat_id") or "").strip()
            if mapping_row.get("user") != "Administrator" or row_chat not in allowed_chat_ids:
                frappe.db.set_value("Telegram User Mapping", mapping_row["name"], "is_active", 0)

        admin_mapping_name = frappe.db.get_value("Telegram User Mapping", {"user": "Administrator"}, "name")
        if admin_mapping_name:
            admin_map = frappe.get_doc("Telegram User Mapping", admin_mapping_name)
            admin_map.telegram_chat_id = owner_chat_id
            admin_map.is_active = 1
            admin_map.can_approve_po = 1
            admin_map.can_approve_leave = 1
            admin_map.can_approve_expense = 1
            admin_map.receive_daily_summary = 1
            admin_map.save(ignore_permissions=True)
        else:
            frappe.get_doc(
                {
                    "doctype": "Telegram User Mapping",
                    "user": "Administrator",
                    "telegram_chat_id": owner_chat_id,
                    "telegram_username": "live_admin_approver",
                    "is_active": 1,
                    "can_approve_po": 1,
                    "can_approve_leave": 1,
                    "can_approve_expense": 1,
                    "receive_daily_summary": 1,
                }
            ).insert(ignore_permissions=True)
        frappe.db.commit()

        # Pause slightly before recording run_started_at so earlier mock logs are never matched
        time.sleep(1.0)
        run_started_at = frappe.utils.now_datetime()
        run_started_at_str = str(run_started_at)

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

        # 2. Leave Application -> triggers Telegram card (today + 70 days avoids earlier mock QA dates)
        leave_day = (today + datetime.timedelta(days=70)).isoformat()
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

        # 4. Daily Summary & 5. Overdue Reminders
        from telegram_approvals_alerts.tasks.daily_summary import send_daily_summary
        from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders

        frappe.db.set_single_value("Telegram Settings", "enable_customer_email_reminders", 0)
        frappe.db.commit()
        send_daily_summary()
        send_overdue_invoice_reminders()
        frappe.db.commit()

        outbound_logs = frappe.get_all(
            "Telegram Log",
            filters={
                "direction": "Outbound",
                "action": "send_message",
                "creation": [">=", run_started_at],
            },
            fields=[
                "name",
                "status",
                "reference_doctype",
                "reference_name",
                "telegram_chat_id",
                "response_payload",
            ],
            order_by="creation asc",
        )
        overdue_expected_chats = list(dict.fromkeys([owner_chat_id, accounts_chat_id]))
        expected_targets = [
            ("Purchase Order", "Purchase Order", po.name, [owner_chat_id]),
            ("Leave Application", "Leave Application", la.name, [owner_chat_id]),
            ("Expense Claim", "Expense Claim", ec.name, [owner_chat_id]),
            ("Daily Owner Summary", "Telegram Settings", "Daily Summary", [owner_chat_id]),
            ("Overdue Invoice Reminder", "Telegram Settings", "Overdue Reminder", overdue_expected_chats),
        ]
        outbound_deliveries, unauthorized_deliveries = collect_outbound_delivery_evidence(
            outbound_logs=outbound_logs,
            expected_targets=expected_targets,
            allowed_chat_ids=allowed_chat_ids,
            sanitize_fn=sanitize_payload,
        )
        print(
            "[live-telegram] Outbound delivery evidence: "
            + json.dumps(outbound_deliveries)
        )

        # Ensure customer email reminders stayed disabled during overdue reminder execution
        customer_emails = frappe.get_all(
            "Email Queue",
            filters={"creation": [">=", run_started_at], "reference_doctype": "Sales Invoice"},
            pluck="name",
        )
        assert not customer_emails, (
            f"Customer email reminders must remain disabled; unexpected Sales Invoice emails: {customer_emails}"
        )

        # Optional callback waiting (disabled by default so manual taps are not required)
        target_names = set(created_docs.values())
        matched_docs = set()
        callback_results: List[Dict[str, Any]] = []
        if wait_for_callbacks:
            http = _HttpSession(frontend_url)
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
        else:
            print("[live-telegram] TELEGRAM_WAIT_FOR_CALLBACKS is disabled; skipping getUpdates callback wait.")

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

        summary = build_sanitized_telegram_summary(
            bot_info=bot_info,
            created_docs=created_docs,
            callback_results=callback_results,
            doc_states=doc_states,
            outbound_deliveries=outbound_deliveries,
            wait_for_callbacks=wait_for_callbacks,
            timeout_seconds=timeout_sec,
            run_started_at=run_started_at_str,
        )
        with open(out_json, "w", encoding="utf-8") as jf:
            json.dump(summary, jf, indent=2)

        assert not unauthorized_deliveries, (
            f"Outbound Telegram messages sent to unauthorized chat(s): {unauthorized_deliveries}"
        )
        failed_deliveries = [d["message_type"] for d in outbound_deliveries if not d.get("success")]
        assert not failed_deliveries, (
            f"Telegram Bot API outbound delivery failed for: {failed_deliveries}. Evidence: {outbound_deliveries}"
        )

        if wait_for_callbacks:
            assert len(matched_docs) == len(target_names), (
                f"Timed out waiting for all 3 Telegram button taps. Matched: {sorted(matched_docs)}, Expected: {sorted(target_names)}"
            )
            print(f"[live-telegram] SUCCESS: All 5 outbound deliveries and 3 Telegram approval callbacks verified: {doc_states}")
        else:
            print(
                f"[live-telegram] SUCCESS: All {len(outbound_deliveries)} real outbound Telegram message types verified "
                f"(callback wait skipped)."
            )
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
