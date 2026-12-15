"""
Live Cloud SMTP Verification Script (environment-driven, zero hardcoded credentials).

Runs inside the `backend` container ONLY when RUN_LIVE_SMTP=1 and a real outgoing
Email Account has been configured from GitHub Secrets. Verifies:
1. Default outgoing Email Account uses SSL/TLS on the configured SMTP host/port.
2. Approval notification email delivery via send_approval_confirmation_email().
3. Overdue invoice reminder internal email delivery via send_overdue_invoice_reminders()
   with enable_customer_email_reminders=0 so test/mock customers are never emailed.
4. Frappe Email Queue flushing and Sent status verification with sanitized evidence.
"""

import json
import os
import sys
import time
from typing import Any, Dict, List, Optional

_DOCKER_DIR = os.path.dirname(os.path.abspath(__file__))
if _DOCKER_DIR not in sys.path:
    sys.path.insert(0, _DOCKER_DIR)


def build_sanitized_smtp_summary(
    account_info: Dict[str, Any],
    recipient: str,
    queue_records: List[Dict[str, Any]],
    run_started_at: Optional[str] = None,
) -> Dict[str, Any]:
    """Return a credential-free summary of SMTP delivery results."""
    sanitized_rows = []
    for row in queue_records:
        sanitized_rows.append(
            {
                "name": row.get("name"),
                "status": row.get("status"),
                "reference_doctype": row.get("reference_doctype"),
                "reference_name": row.get("reference_name"),
                "creation": str(row.get("creation")) if row.get("creation") is not None else None,
                "error": (row.get("error") or "")[:300],
            }
        )
    sent_count = sum(1 for r in sanitized_rows if r.get("status") == "Sent")
    summary: Dict[str, Any] = {
        "smtp_server": account_info.get("smtp_server"),
        "smtp_port": account_info.get("smtp_port"),
        "use_ssl": account_info.get("use_ssl"),
        "use_tls": account_info.get("use_tls"),
        "sender_email": account_info.get("email_id"),
        "test_recipient": recipient,
        "customer_email_reminders_enabled": 0,
        "total_checked": len(sanitized_rows),
        "sent_count": sent_count,
        "records": sanitized_rows,
    }
    if run_started_at is not None:
        summary["run_started_at"] = str(run_started_at)
    return summary


def main() -> None:
    if os.environ.get("RUN_LIVE_SMTP", "0").strip() not in ("1", "true", "True"):
        print("[live-smtp] RUN_LIVE_SMTP is not enabled; skipping.")
        return

    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"
    recipient = os.environ.get("SMTP_TEST_RECIPIENT", "").strip() or os.environ.get("SMTP_USER", "").strip()
    expected_smtp_host = os.environ.get("SMTP_HOST", "").strip()
    out_json = os.environ.get(
        "LIVE_SMTP_RESULTS_JSON", "/home/frappe/frappe-bench/sites/live_smtp_results.json"
    ).strip()

    if not recipient or "@" not in recipient or any(c.isspace() or c in (",", ";") for c in recipient):
        raise RuntimeError("SMTP_TEST_RECIPIENT or SMTP_USER must be set to a single valid email address.")

    os.chdir(bench_sites)
    import frappe
    from frappe.email.doctype.email_queue.email_queue import flush

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()

    try:
        ea_name = frappe.db.get_value("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}, "name")
        assert ea_name, "No default outgoing Email Account found."
        ea = frappe.get_doc("Email Account", ea_name)
        smtp_server = (ea.smtp_server or "").strip()
        assert smtp_server and smtp_server.lower() not in ("mailpit", "localhost", "127.0.0.1"), (
            f"Expected live SMTP server, got '{ea.smtp_server}'."
        )
        if expected_smtp_host:
            assert smtp_server == expected_smtp_host, (
                f"Expected SMTP server '{expected_smtp_host}', got '{smtp_server}'."
            )
        assert int(ea.smtp_port or 0) > 0, f"Invalid SMTP port: {ea.smtp_port}"
        assert int(ea.use_ssl or 0) == 1 or int(ea.use_tls or 0) == 1, (
            "Expected SSL or TLS enabled on live outgoing Email Account."
        )
        assert int(ea.no_smtp_authentication or 0) == 0, (
            "Expected SMTP authentication enabled on live outgoing Email Account."
        )

        account_info = {
            "smtp_server": smtp_server,
            "smtp_port": int(ea.smtp_port or 0),
            "use_ssl": int(ea.use_ssl or 0),
            "use_tls": int(ea.use_tls or 0),
            "email_id": ea.email_id,
        }

        # Ensure safe recipient routing for internal QA alerts without touching customer emails
        frappe.db.set_single_value("Telegram Settings", "enable_customer_email_reminders", 0)
        assert int(frappe.db.get_single_value("Telegram Settings", "enable_customer_email_reminders") or 0) == 0, (
            "Customer email reminders must remain disabled."
        )
        frappe.db.set_value("User", "Administrator", "email", recipient)
        frappe.db.set_value("User", "Administrator", "enabled", 1)
        if not frappe.db.exists("Has Role", {"parent": "Administrator", "parenttype": "User", "role": "Accounts Manager"}):
            admin_doc = frappe.get_doc("User", "Administrator")
            admin_doc.append("roles", {"role": "Accounts Manager"})
            admin_doc.save(ignore_permissions=True)

        # Avoid sending to any other seeded mock users
        for u in frappe.get_all("User", filters={"name": ["not in", ["Administrator", "Guest"]]}, pluck="name"):
            if u != "Administrator":
                frappe.db.set_value("User", u, "enabled", 0)

        # Expire any leftover unsent/error queue items from earlier mock QA steps so flush() only sends this run's emails
        for stale_q in frappe.get_all(
            "Email Queue",
            filters={"status": ["in", ["Not Sent", "Error"]]},
            pluck="name",
        ):
            frappe.db.set_value("Email Queue", stale_q, "status", "Expired")
        frappe.db.commit()

        # Pause slightly before recording run_started_at to avoid same-second timestamp overlap with earlier steps
        time.sleep(1.0)
        run_started_at = frappe.utils.now_datetime()
        run_started_at_str = str(run_started_at)

        from telegram_approvals_alerts.services.email_service import send_approval_confirmation_email
        from telegram_approvals_alerts.tasks.overdue_reminders import send_overdue_invoice_reminders

        # 1. Approval confirmation email
        ok, msg = send_approval_confirmation_email(
            doctype="Purchase Order",
            docname="CLOUD-SMTP-QA-PO",
            action="approve",
            approver_user="Administrator",
            owner_user=recipient,
        )
        assert ok, f"send_approval_confirmation_email failed: {msg}"

        # 2. Overdue invoice reminder internal email (customer email toggle remains 0)
        send_overdue_invoice_reminders()
        frappe.db.commit()

        # Flush Frappe Email Queue against the real SSL/TLS SMTP server
        flush(from_test=False)
        frappe.db.commit()

        recent_queues = frappe.get_all(
            "Email Queue",
            filters={"creation": [">=", run_started_at]},
            fields=["name", "status", "reference_doctype", "reference_name", "creation", "error"],
            order_by="creation desc",
            limit=20,
        )
        summary = build_sanitized_smtp_summary(
            account_info, recipient, recent_queues, run_started_at=run_started_at_str
        )
        with open(out_json, "w", encoding="utf-8") as jf:
            json.dump(summary, jf, indent=2)

        queue_names = [r.get("name") for r in recent_queues if r.get("name")]
        if queue_names and frappe.db.exists("DocType", "Email Queue Recipient"):
            eq_recipients = frappe.get_all(
                "Email Queue Recipient",
                filters={"parent": ["in", queue_names]},
                fields=["parent", "recipient"],
            )
            unauthorized = [
                r.get("recipient")
                for r in eq_recipients
                if (r.get("recipient") or "").strip().lower() != recipient.lower()
            ]
            assert not unauthorized, (
                f"Unexpected recipient(s) outside authorized internal recipient '{recipient}': {unauthorized}"
            )

        customer_rows = [
            r for r in summary["records"] if r.get("reference_doctype") == "Sales Invoice"
        ]
        assert not customer_rows, (
            f"Customer email reminders must remain disabled; unexpected Sales Invoice emails: {customer_rows}"
        )

        sent_pairs = {
            (r.get("reference_doctype"), r.get("reference_name"))
            for r in summary["records"]
            if r.get("status") == "Sent"
        }
        expected_pairs = {
            ("Purchase Order", "CLOUD-SMTP-QA-PO"),
            ("Telegram Settings", "Overdue Reminder"),
        }
        missing_or_unsent = expected_pairs - sent_pairs
        assert not missing_or_unsent, (
            f"Expected both test emails to have status 'Sent' since {run_started_at_str}; "
            f"missing/unsent={sorted(missing_or_unsent)}, summary={summary}"
        )
        print(
            f"[live-smtp] SUCCESS: {summary['sent_count']} email(s) sent via "
            f"{account_info['smtp_server']}:{account_info['smtp_port']} since {run_started_at_str}"
        )
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
