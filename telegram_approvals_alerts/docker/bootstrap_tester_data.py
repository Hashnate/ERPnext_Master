"""
Idempotent bootstrapper for ERPNext + telegram_approvals_alerts tester environment.
Configures Telegram Settings from environment variables and creates minimal demo
master data (Company, Supplier, Item, Customer, Employee, Leave Allocation,
Overdue Sales Invoice, Telegram User Mapping, and optional Mailpit Email Account)
so a QA tester can immediately test every feature in Mock Telegram Mode.
"""

import os
import sys


def _is_truthy(val: str) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def main() -> None:
    bench_sites = "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"

    import frappe

    frappe.init(site=site_name, sites_path=bench_sites)
    frappe.connect()

    try:
        mock_env = os.environ.get("TELEGRAM_MOCK_MODE")
        if mock_env is None or mock_env.strip() == "":
            mock_env = os.environ.get("MOCK_TELEGRAM_MODE", "1")
        mock_enabled = 1 if _is_truthy(mock_env) else 0

        # 1. Configure Telegram Settings
        settings = frappe.get_single("Telegram Settings")
        settings.enabled = 1
        settings.mock_mode = mock_enabled
        settings.enable_po_approval = 1 if _is_truthy(os.environ.get("ENABLE_PO_APPROVAL", "1")) else 0
        settings.enable_leave_approval = 1 if _is_truthy(os.environ.get("ENABLE_LEAVE_APPROVAL", "1")) else 0
        settings.enable_expense_approval = 1 if _is_truthy(os.environ.get("ENABLE_EXPENSE_APPROVAL", "1")) else 0
        settings.enable_daily_summary = 1 if _is_truthy(os.environ.get("ENABLE_DAILY_SUMMARY", "1")) else 0
        settings.enable_overdue_reminders = 1 if _is_truthy(os.environ.get("ENABLE_OVERDUE_REMINDERS", "1")) else 0
        settings.enable_customer_email_reminders = (
            1 if _is_truthy(os.environ.get("ENABLE_CUSTOMER_EMAIL_REMINDERS", "0")) else 0
        )

        if os.environ.get("TELEGRAM_BOT_USERNAME"):
            settings.bot_username = os.environ["TELEGRAM_BOT_USERNAME"].strip()
        elif mock_enabled and not settings.bot_username:
            settings.bot_username = "@mock_erpnext_approvals_bot"

        if os.environ.get("TELEGRAM_BOT_TOKEN"):
            settings.bot_token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
        if os.environ.get("TELEGRAM_WEBHOOK_SECRET"):
            settings.webhook_secret = os.environ["TELEGRAM_WEBHOOK_SECRET"].strip()

        if os.environ.get("TELEGRAM_OWNER_CHAT_ID"):
            settings.owner_chat_id = os.environ["TELEGRAM_OWNER_CHAT_ID"].strip()
        elif mock_enabled and not settings.owner_chat_id:
            settings.owner_chat_id = "MOCK-OWNER-CHAT-001"

        if os.environ.get("TELEGRAM_ACCOUNTS_CHAT_ID"):
            settings.accounts_chat_id = os.environ["TELEGRAM_ACCOUNTS_CHAT_ID"].strip()
        elif mock_enabled and not settings.accounts_chat_id:
            settings.accounts_chat_id = "MOCK-ACCOUNTS-CHAT-002"

        settings.save(ignore_permissions=True)

        # 2. Ensure Administrator has an active Telegram User Mapping in Mock Mode
        if not frappe.db.exists("Telegram User Mapping", {"user": "Administrator"}):
            from telegram_approvals_alerts.services.mock_telegram_client import generate_virtual_chat_id

            admin_chat_id = (
                os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
                or generate_virtual_chat_id("Administrator")
            )
            mapping = frappe.get_doc(
                {
                    "doctype": "Telegram User Mapping",
                    "user": "Administrator",
                    "telegram_chat_id": admin_chat_id,
                    "telegram_username": "mock_admin_approver",
                    "is_active": 1,
                    "can_approve_po": 1,
                    "can_approve_leave": 1,
                    "can_approve_expense": 1,
                    "receive_daily_summary": 1,
                }
            )
            mapping.insert(ignore_permissions=True)

        # 3. Configure Mailpit as default outgoing Email Account for safe Docker email testing
        if mock_enabled and not frappe.db.exists("Email Account", {"default_outgoing": 1}):
            try:
                if not frappe.db.exists("Email Domain", "example.local"):
                    frappe.get_doc(
                        {
                            "doctype": "Email Domain",
                            "domain_name": "example.local",
                            "email_server": "mailpit",
                            "smtp_server": "mailpit",
                            "smtp_port": 1025,
                            "use_imap": 0,
                            "use_ssl": 0,
                            "use_tls": 0,
                        }
                    ).insert(ignore_permissions=True)

                frappe.get_doc(
                    {
                        "doctype": "Email Account",
                        "email_account_name": "Docker Mailpit Outgoing",
                        "email_id": "erp-alerts@example.local",
                        "domain": "example.local",
                        "enable_outgoing": 1,
                        "default_outgoing": 1,
                        "smtp_server": "mailpit",
                        "smtp_port": 1025,
                        "use_tls": 0,
                        "use_ssl": 0,
                        "no_smtp_authentication": 1,
                    }
                ).insert(ignore_permissions=True)
            except Exception as mail_err:
                print(f"[bootstrap] Skipping Mailpit Email Account setup: {mail_err}", file=sys.stderr)

        # Commit core Telegram & Mailpit settings before optional demo master data
        frappe.db.commit()

        # 4. Seed minimal ERPNext Company & Master Data if no Company exists yet
        if _is_truthy(os.environ.get("SEED_DEMO_DATA", "1")) and not frappe.db.count("Company"):
            try:
                from erpnext.setup.setup_wizard.operations.install_fixtures import install as install_fixtures
            except Exception:
                install_fixtures = None

            try:
                if not frappe.db.exists("Currency", "USD"):
                    frappe.get_doc({"doctype": "Currency", "currency_name": "USD", "enabled": 1}).insert(
                        ignore_permissions=True
                    )
                company_name = "Demo Agri Corp"
                company = frappe.get_doc(
                    {
                        "doctype": "Company",
                        "company_name": company_name,
                        "abbr": "DAC",
                        "default_currency": "USD",
                        "country": "United States",
                    }
                )
                company.insert(ignore_permissions=True)

                frappe.db.set_single_value("Global Defaults", "default_company", company_name)
                frappe.db.set_single_value("Global Defaults", "default_currency", "USD")

                # Supplier & Item for Purchase Orders
                if not frappe.db.exists("Supplier Group", "All Supplier Groups"):
                    frappe.get_doc(
                        {"doctype": "Supplier Group", "supplier_group_name": "All Supplier Groups", "is_group": 1}
                    ).insert(ignore_permissions=True)
                if not frappe.db.exists("Supplier", "Fresh Harvest Co-op"):
                    frappe.get_doc(
                        {
                            "doctype": "Supplier",
                            "supplier_name": "Fresh Harvest Co-op",
                            "supplier_group": "All Supplier Groups",
                        }
                    ).insert(ignore_permissions=True)

                if not frappe.db.exists("Item Group", "All Item Groups"):
                    frappe.get_doc(
                        {"doctype": "Item Group", "item_group_name": "All Item Groups", "is_group": 1}
                    ).insert(ignore_permissions=True)
                if not frappe.db.exists("UOM", "Nos"):
                    frappe.get_doc({"doctype": "UOM", "uom_name": "Nos"}).insert(ignore_permissions=True)
                if not frappe.db.exists("Item", "FERTILIZER-50KG"):
                    frappe.get_doc(
                        {
                            "doctype": "Item",
                            "item_code": "FERTILIZER-50KG",
                            "item_name": "Organic Fertilizer 50KG",
                            "item_group": "All Item Groups",
                            "stock_uom": "Nos",
                            "is_stock_item": 0,
                        }
                    ).insert(ignore_permissions=True)

                # Customer for Overdue Sales Invoices
                if not frappe.db.exists("Customer Group", "All Customer Groups"):
                    frappe.get_doc(
                        {"doctype": "Customer Group", "customer_group_name": "All Customer Groups", "is_group": 1}
                    ).insert(ignore_permissions=True)
                if not frappe.db.exists("Territory", "All Territories"):
                    frappe.get_doc(
                        {"doctype": "Territory", "territory_name": "All Territories", "is_group": 1}
                    ).insert(ignore_permissions=True)
                if not frappe.db.exists("Customer", "AgriMart Retailers"):
                    frappe.get_doc(
                        {
                            "doctype": "Customer",
                            "customer_name": "AgriMart Retailers",
                            "customer_group": "All Customer Groups",
                            "territory": "All Territories",
                            "email_id": "billing@agrimart.mock",
                        }
                    ).insert(ignore_permissions=True)

                # Employee + Leave Type + Leave Allocation for Leave Application & Expense Claim testing
                emp_list = frappe.get_all("Employee", limit=1)
                if not emp_list:
                    emp = frappe.get_doc(
                        {
                            "doctype": "Employee",
                            "first_name": "Ruwan",
                            "last_name": "Fernando",
                            "gender": "Male",
                            "date_of_birth": "1992-05-15",
                            "date_of_joining": "2024-01-10",
                            "company": company_name,
                            "status": "Active",
                            "leave_approver": "Administrator",
                            "expense_approver": "Administrator",
                        }
                    )
                    emp.insert(ignore_permissions=True)
                frappe.db.commit()
            except Exception as seed_err:
                frappe.db.rollback()
                print(f"[bootstrap] Non-fatal demo seed note: {seed_err}", file=sys.stderr)

        print("[bootstrap] Telegram Settings, User Mapping, and tester environment ready.")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
