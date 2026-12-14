"""
Idempotent bootstrapper for ERPNext + telegram_approvals_alerts tester environment.
Configures Telegram Settings from environment variables and creates minimal demo
master data (Company, Fiscal Year, Price Lists, Supplier, Item, Customer, Employee,
Leave Type, Leave Allocation, Expense Claim Type, Overdue Sales Invoice,
Telegram User Mapping, and Mailpit Email Account)
so a QA tester can immediately test every feature in Mock Telegram Mode.
"""

import datetime
import os
import sys
from typing import Optional


def _is_truthy(val: str) -> bool:
    return (val or "").strip().lower() in ("1", "true", "yes", "on")


def _coerce_date(val) -> datetime.date:
    if isinstance(val, datetime.datetime):
        return val.date()
    if isinstance(val, datetime.date):
        return val
    return datetime.date.fromisoformat(str(val)[:10])


def _ensure_fiscal_year(frappe, year: int) -> str:
    """Create Fiscal Year for `year` if it does not exist yet."""
    year_str = str(year)
    if not frappe.db.exists("Fiscal Year", year_str):
        frappe.get_doc(
            {
                "doctype": "Fiscal Year",
                "year": year_str,
                "year_start_date": f"{year_str}-01-01",
                "year_end_date": f"{year_str}-12-31",
            }
        ).insert(ignore_permissions=True)
    return year_str


def _ensure_price_lists(frappe, currency: str = "USD") -> None:
    """Ensure Standard Buying and Standard Selling price lists exist."""
    for name, buying, selling in (
        ("Standard Buying", 1, 0),
        ("Standard Selling", 0, 1),
    ):
        if not frappe.db.exists("Price List", name):
            frappe.get_doc(
                {
                    "doctype": "Price List",
                    "price_list_name": name,
                    "enabled": 1,
                    "buying": buying,
                    "selling": selling,
                    "currency": currency,
                }
            ).insert(ignore_permissions=True)


def _ensure_qa_holiday_list(
    frappe,
    company_name: str,
    employee_name: Optional[str] = None,
    start_date: Optional[datetime.date] = None,
    end_date: Optional[datetime.date] = None,
) -> str:
    """
    Create or reuse a valid Holiday List covering the QA Leave Application test window
    and assign it to `company_name` (`default_holiday_list`) and its seeded Employee
    (`holiday_list`). Idempotent across repeated runs.
    """
    today = datetime.date.today()
    if start_date is None:
        start_date = datetime.date(min(2024, today.year), 1, 1)
    if end_date is None:
        future_test_date = today + datetime.timedelta(days=90)
        end_date = datetime.date(max(today.year, future_test_date.year), 12, 31)

    default_name = f"{company_name} Holiday List"
    existing_company_hl = frappe.db.get_value("Company", company_name, "default_holiday_list")

    if existing_company_hl and frappe.db.exists("Holiday List", existing_company_hl):
        hl_name = existing_company_hl
    elif frappe.db.exists("Holiday List", default_name):
        hl_name = default_name
    else:
        hl_doc = frappe.get_doc(
            {
                "doctype": "Holiday List",
                "holiday_list_name": default_name,
                "from_date": start_date.isoformat(),
                "to_date": end_date.isoformat(),
                "holidays": [
                    {
                        "holiday_date": f"{start_date.year}-01-01",
                        "description": "New Year's Day",
                    }
                ],
            }
        )
        hl_doc.insert(ignore_permissions=True)
        hl_name = hl_doc.name

    hl_doc = frappe.get_doc("Holiday List", hl_name)
    cur_from = _coerce_date(hl_doc.from_date) if getattr(hl_doc, "from_date", None) else start_date
    cur_to = _coerce_date(hl_doc.to_date) if getattr(hl_doc, "to_date", None) else end_date
    needs_save = False
    if cur_from > start_date:
        hl_doc.from_date = start_date.isoformat()
        needs_save = True
    if cur_to < end_date:
        hl_doc.to_date = end_date.isoformat()
        needs_save = True
    if needs_save:
        hl_doc.save(ignore_permissions=True)

    if frappe.db.get_value("Company", company_name, "default_holiday_list") != hl_name:
        frappe.db.set_value("Company", company_name, "default_holiday_list", hl_name)
        if hasattr(frappe, "clear_document_cache"):
            frappe.clear_document_cache("Company", company_name)

    emp_candidates = []
    if employee_name:
        emp_candidates.append(employee_name)
    if frappe.db.exists("Employee", "HR-EMP-00001") and "HR-EMP-00001" not in emp_candidates:
        emp_candidates.append("HR-EMP-00001")
    if not emp_candidates:
        emp_candidates.extend(
            frappe.get_all("Employee", filters={"company": company_name}, limit=1, pluck="name")
        )

    for emp_id in emp_candidates:
        if frappe.db.exists("Employee", emp_id):
            emp_hl = frappe.db.get_value("Employee", emp_id, "holiday_list")
            if not emp_hl or not frappe.db.exists("Holiday List", emp_hl):
                frappe.db.set_value("Employee", emp_id, "holiday_list", hl_name)
                if hasattr(frappe, "clear_document_cache"):
                    frappe.clear_document_cache("Employee", emp_id)

    return hl_name


def _ensure_leave_allocation(
    frappe,
    employee_name: str,
    company_name: str,
    year: int,
    leave_type: str = "Casual Leave",
    days: int = 12,
) -> None:
    """Ensure a submitted Leave Allocation exists for `employee_name` covering `year`."""
    if not (frappe.db.exists("DocType", "Leave Type") and frappe.db.exists("DocType", "Leave Allocation")):
        return
    if not frappe.db.exists("Leave Type", leave_type):
        return

    from_date = f"{year}-01-01"
    to_date = f"{year}-12-31"
    existing = frappe.get_all(
        "Leave Allocation",
        filters={
            "employee": employee_name,
            "leave_type": leave_type,
            "docstatus": 1,
            "from_date": ["<=", from_date],
            "to_date": [">=", to_date],
        },
        limit=1,
        pluck="name",
    )
    if not existing:
        alloc = frappe.get_doc(
            {
                "doctype": "Leave Allocation",
                "employee": employee_name,
                "leave_type": leave_type,
                "company": company_name,
                "from_date": from_date,
                "to_date": to_date,
                "new_leaves_allocated": days,
                "total_leaves_allocated": days,
            }
        )
        alloc.insert(ignore_permissions=True)
        alloc.submit()


def _ensure_company_payable_account(frappe, company_name: str) -> None:
    """Ensure Company.default_expense_claim_payable_account is set for HRMS Expense Claims."""
    if not frappe.get_meta("Company").has_field("default_expense_claim_payable_account"):
        return
    if frappe.db.get_value("Company", company_name, "default_expense_claim_payable_account"):
        return
    payable_acc = frappe.db.get_value(
        "Account",
        {"company": company_name, "account_type": "Payable", "is_group": 0},
        "name",
    )
    if payable_acc:
        frappe.db.set_value(
            "Company", company_name, "default_expense_claim_payable_account", payable_acc
        )
        if hasattr(frappe, "clear_document_cache"):
            frappe.clear_document_cache("Company", company_name)


def _is_valid_active_leaf_cost_center(frappe, cost_center: Optional[str], company_name: str) -> bool:
    """Return True if `cost_center` exists, is active (disabled=0), non-group, and belongs to `company_name`."""
    if not cost_center:
        return False
    row = frappe.db.get_value(
        "Cost Center",
        cost_center,
        ["company", "is_group", "disabled"],
        as_dict=True,
    )
    if not row:
        return False
    if isinstance(row, dict):
        cc_company = row.get("company")
        is_group = row.get("is_group")
        disabled = row.get("disabled")
    else:
        cc_company = getattr(row, "company", None)
        is_group = getattr(row, "is_group", 0)
        disabled = getattr(row, "disabled", 0)
    return cc_company == company_name and not int(is_group or 0) and not int(disabled or 0)


def ensure_company_cost_center(frappe, company_name: str) -> str:
    """
    Find or create a valid active non-group Cost Center belonging to `company_name`
    using ERPNext's Cost Center hierarchy, and assign it as the Company's default
    Cost Center if unset or invalid.
    """
    if not company_name or not frappe.db.exists("DocType", "Cost Center"):
        return ""

    company_cc = frappe.db.get_value("Company", company_name, "cost_center")
    if _is_valid_active_leaf_cost_center(frappe, company_cc, company_name):
        return company_cc

    abbr = frappe.db.get_value("Company", company_name, "abbr") or ""
    preferred_leaf = f"Main - {abbr}" if abbr else None
    leaf_cc = None

    if preferred_leaf and _is_valid_active_leaf_cost_center(frappe, preferred_leaf, company_name):
        leaf_cc = preferred_leaf
    else:
        leaf_cc = frappe.db.get_value(
            "Cost Center",
            {"company": company_name, "is_group": 0, "disabled": 0},
            "name",
        )

    if not leaf_cc:
        disabled_leaf = frappe.db.get_value(
            "Cost Center",
            {"company": company_name, "is_group": 0},
            "name",
        )
        if disabled_leaf:
            frappe.db.set_value("Cost Center", disabled_leaf, "disabled", 0)
            leaf_cc = disabled_leaf

    if not leaf_cc:
        group_cc = frappe.db.get_value(
            "Cost Center",
            {"company": company_name, "is_group": 1, "disabled": 0},
            "name",
        )
        if not group_cc:
            disabled_group = frappe.db.get_value(
                "Cost Center",
                {"company": company_name, "is_group": 1},
                "name",
            )
            if disabled_group:
                frappe.db.set_value("Cost Center", disabled_group, "disabled", 0)
                group_cc = disabled_group

        if not group_cc:
            root_doc = frappe.get_doc(
                {
                    "doctype": "Cost Center",
                    "cost_center_name": company_name,
                    "company": company_name,
                    "is_group": 1,
                    "disabled": 0,
                    "parent_cost_center": None,
                }
            )
            if hasattr(root_doc, "flags") and root_doc.flags is not None:
                root_doc.flags.ignore_mandatory = True
            root_doc.insert(ignore_permissions=True)
            group_cc = root_doc.name

        leaf_name = "Main"
        candidate = f"{leaf_name} - {abbr}" if abbr else leaf_name
        if frappe.db.exists("Cost Center", candidate):
            leaf_name = "QA Main"
            candidate = f"{leaf_name} - {abbr}" if abbr else leaf_name
            idx = 2
            while frappe.db.exists("Cost Center", candidate):
                leaf_name = f"QA Main {idx}"
                candidate = f"{leaf_name} - {abbr}" if abbr else leaf_name
                idx += 1

        leaf_doc = frappe.get_doc(
            {
                "doctype": "Cost Center",
                "cost_center_name": leaf_name,
                "company": company_name,
                "is_group": 0,
                "disabled": 0,
                "parent_cost_center": group_cc,
            }
        )
        leaf_doc.insert(ignore_permissions=True)
        leaf_cc = leaf_doc.name

    company_meta = frappe.get_meta("Company") if hasattr(frappe, "get_meta") else None
    for fieldname in ("cost_center", "round_off_cost_center", "depreciation_cost_center"):
        if company_meta and not company_meta.has_field(fieldname):
            continue
        current_val = frappe.db.get_value("Company", company_name, fieldname)
        if not _is_valid_active_leaf_cost_center(frappe, current_val, company_name):
            frappe.db.set_value("Company", company_name, fieldname, leaf_cc)
    if hasattr(frappe, "clear_document_cache"):
        frappe.clear_document_cache("Company", company_name)

    return leaf_cc


def assign_expense_claim_cost_center(frappe, expense_claim_doc, cost_center: str) -> bool:
    """
    Ensure `expense_claim_doc` and every row in `expense_claim_doc.expenses` have a
    valid active non-group Cost Center belonging to `expense_claim_doc.company`.
    Returns True if any field or expense row was updated.
    """
    company_name = getattr(expense_claim_doc, "company", None)
    if not cost_center or not company_name:
        return False

    updated = False
    if not _is_valid_active_leaf_cost_center(
        frappe, getattr(expense_claim_doc, "cost_center", None), company_name
    ):
        expense_claim_doc.cost_center = cost_center
        updated = True

    expenses = (
        expense_claim_doc.get("expenses")
        if hasattr(expense_claim_doc, "get") and callable(expense_claim_doc.get)
        else getattr(expense_claim_doc, "expenses", None)
    ) or []
    for row in expenses:
        row_cc = row.get("cost_center") if isinstance(row, dict) else getattr(row, "cost_center", None)
        if not _is_valid_active_leaf_cost_center(frappe, row_cc, company_name):
            if isinstance(row, dict):
                row["cost_center"] = cost_center
            else:
                row.cost_center = cost_center
            updated = True

    return updated


def _ensure_draft_expense_claim_cost_centers(frappe, company_name: str, cost_center: str) -> int:
    """Backfill valid Cost Center on any Draft Expense Claim rows missing one for `company_name`."""
    if not cost_center or not frappe.db.exists("DocType", "Expense Claim"):
        return 0

    draft_claims = (
        frappe.get_all(
            "Expense Claim",
            filters={"company": company_name, "docstatus": 0},
            pluck="name",
        )
        or []
    )
    updated_count = 0
    for claim_name in draft_claims:
        ec_doc = frappe.get_doc("Expense Claim", claim_name)
        if assign_expense_claim_cost_center(frappe, ec_doc, cost_center):
            ec_doc.save(ignore_permissions=True)
            updated_count += 1
    return updated_count


def _ensure_expense_claim_accounts(frappe, company_name: str) -> int:
    """
    Ensure 'Travel' exists and every Expense Claim Type (including HRMS built-ins like
    Calls, Food, Medical, Others, Travel) has a default Expense account for `company_name`.
    Returns the number of Expense Claim Type records updated or created.
    """
    if not frappe.db.exists("DocType", "Expense Claim Type"):
        return 0

    expense_acc = (
        frappe.db.get_value(
            "Account",
            {"company": company_name, "root_type": "Expense", "is_group": 0, "account_name": "Travel Expenses"},
            "name",
        )
        or frappe.db.get_value(
            "Account",
            {
                "company": company_name,
                "root_type": "Expense",
                "is_group": 0,
                "account_type": ["in", ["", "Expense Account", "Chargeable"]],
            },
            "name",
        )
        or frappe.db.get_value(
            "Account",
            {"company": company_name, "root_type": "Expense", "is_group": 0},
            "name",
        )
    )
    if not expense_acc:
        raise RuntimeError(f"No leaf Expense Account found for Company '{company_name}'.")

    updated = 0
    if not frappe.db.exists("Expense Claim Type", "Travel"):
        ect = frappe.get_doc(
            {
                "doctype": "Expense Claim Type",
                "expense_type": "Travel",
                "accounts": [{"company": company_name, "default_account": expense_acc}],
            }
        )
        ect.insert(ignore_permissions=True)
        updated += 1

    all_types = frappe.get_all("Expense Claim Type", pluck="name") or []
    for ect_name in all_types:
        if not frappe.db.exists("Expense Claim Account", {"parent": ect_name, "company": company_name}):
            ect = frappe.get_doc("Expense Claim Type", ect_name)
            ect.append("accounts", {"company": company_name, "default_account": expense_acc})
            ect.save(ignore_permissions=True)
            updated += 1

    return updated


def main() -> None:
    bench_sites = os.environ.get("SITES_PATH", "/home/frappe/frappe-bench/sites").strip() or "/home/frappe/frappe-bench/sites"
    site_name = os.environ.get("SITE_NAME", "frontend").strip() or "frontend"

    # Frappe's logger resolves `../logs/<file>.log` relative to CWD (expecting CWD=sites/).
    bench_root = os.path.dirname(os.path.abspath(bench_sites))
    os.makedirs(os.path.join(bench_root, "logs"), exist_ok=True)
    os.makedirs(os.path.join(bench_sites, site_name, "logs"), exist_ok=True)
    os.chdir(bench_sites)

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

        if os.environ.get("DAILY_SUMMARY_TIME"):
            settings.daily_summary_time = os.environ["DAILY_SUMMARY_TIME"].strip()

        settings.save(ignore_permissions=True)

        # 2. Ensure Administrator has an active Telegram User Mapping (updated when TELEGRAM_OWNER_CHAT_ID is set)
        owner_chat_env = os.environ.get("TELEGRAM_OWNER_CHAT_ID", "").strip()
        if not frappe.db.exists("Telegram User Mapping", {"user": "Administrator"}):
            from telegram_approvals_alerts.services.mock_telegram_client import generate_virtual_chat_id

            admin_chat_id = owner_chat_env or generate_virtual_chat_id("Administrator")
            mapping = frappe.get_doc(
                {
                    "doctype": "Telegram User Mapping",
                    "user": "Administrator",
                    "telegram_chat_id": admin_chat_id,
                    "telegram_username": "mock_admin_approver" if mock_enabled else "live_admin_approver",
                    "is_active": 1,
                    "can_approve_po": 1,
                    "can_approve_leave": 1,
                    "can_approve_expense": 1,
                    "receive_daily_summary": 1,
                }
            )
            mapping.insert(ignore_permissions=True)
        elif owner_chat_env and hasattr(frappe.db, "get_value"):
            existing_admin_mapping = frappe.db.get_value(
                "Telegram User Mapping", {"user": "Administrator"}, "name"
            )
            if existing_admin_mapping:
                mapping = frappe.get_doc("Telegram User Mapping", existing_admin_mapping)
                mapping.telegram_chat_id = owner_chat_env
                mapping.is_active = 1
                mapping.can_approve_po = 1
                mapping.can_approve_leave = 1
                mapping.can_approve_expense = 1
                mapping.receive_daily_summary = 1
                mapping.save(ignore_permissions=True)

        # 3. Configure Email Account (env-driven Live SMTP when provided, otherwise Mailpit in Mock Mode)
        live_smtp_host = os.environ.get("SMTP_HOST", "").strip()
        live_smtp_pass = os.environ.get("SMTP_PASSWORD", "").strip()
        if live_smtp_host and live_smtp_pass:
            live_smtp_port = int(os.environ.get("SMTP_PORT", "465").strip() or "465")
            live_smtp_user = os.environ.get("SMTP_USER", "").strip()
            live_sender = os.environ.get("SMTP_SENDER_EMAIL", "").strip() or live_smtp_user
            live_use_ssl = 1 if _is_truthy(os.environ.get("SMTP_USE_SSL", "1")) else 0
            live_use_tls = 1 if _is_truthy(os.environ.get("SMTP_USE_TLS", "0")) else 0

            for existing_default in frappe.get_all("Email Account", filters={"default_outgoing": 1}, pluck="name"):
                frappe.db.set_value("Email Account", existing_default, "default_outgoing", 0)

            account_name = "Cloud Live SMTP Outgoing"
            if frappe.db.exists("Email Account", account_name):
                ea = frappe.get_doc("Email Account", account_name)
            else:
                ea = frappe.new_doc("Email Account")
                ea.email_account_name = account_name
            ea.email_id = live_sender
            ea.enable_incoming = 0
            ea.enable_outgoing = 1
            ea.default_outgoing = 1
            ea.always_use_account_email_id_as_sender = 1
            ea.smtp_server = live_smtp_host
            ea.smtp_port = live_smtp_port
            ea.use_ssl = live_use_ssl
            ea.use_tls = live_use_tls
            ea.no_smtp_authentication = 0
            ea.login_id_is_different = 1 if (live_smtp_user and live_smtp_user != live_sender) else 0
            if ea.login_id_is_different:
                ea.login_id = live_smtp_user
            ea.password = live_smtp_pass
            ea.save(ignore_permissions=True)
            print(f"[bootstrap] Configured live SMTP Email Account '{account_name}' ({live_smtp_host}:{live_smtp_port}, ssl={live_use_ssl}, tls={live_use_tls}).")
        elif mock_enabled and not frappe.db.exists("Email Account", {"default_outgoing": 1}):
            try:
                frappe.get_doc(
                    {
                        "doctype": "Email Account",
                        "email_account_name": "Docker Mailpit Outgoing",
                        "email_id": "erp-alerts@example.local",
                        "enable_incoming": 0,
                        "enable_outgoing": 1,
                        "default_outgoing": 1,
                        "always_use_account_email_id_as_sender": 1,
                        "smtp_server": "mailpit",
                        "smtp_port": 1025,
                        "use_tls": 0,
                        "use_ssl": 0,
                        "no_smtp_authentication": 1,
                    }
                ).insert(ignore_permissions=True)
            except Exception as mail_err:
                print(f"[bootstrap] Skipping Mailpit Email Account setup: {mail_err}", file=sys.stderr)

        # Commit core Telegram & Email settings before optional demo master data
        frappe.db.commit()

        # 4. Seed minimal ERPNext Company & Master Data if no Company exists yet,
        # and idempotently ensure QA Holiday List / Leave Allocation coverage.
        if _is_truthy(os.environ.get("SEED_DEMO_DATA", "1")):
            try:
                from erpnext.setup.setup_wizard.operations.install_fixtures import install as install_fixtures
            except Exception:
                install_fixtures = None

            try:
                today = datetime.date.today()
                future_test_date = today + datetime.timedelta(days=90)
                company_name = "Demo Agri Corp"
                emp_name = None

                if not frappe.db.count("Company"):
                    if install_fixtures and not frappe.db.exists("Party Type", "Employee"):
                        install_fixtures("United States")

                    if not frappe.db.exists("Currency", "USD"):
                        frappe.get_doc({"doctype": "Currency", "currency_name": "USD", "enabled": 1}).insert(
                            ignore_permissions=True
                        )
                    else:
                        frappe.db.set_value("Currency", "USD", "enabled", 1)

                    fy_name = _ensure_fiscal_year(frappe, today.year)
                    prev_day = today - datetime.timedelta(days=15)
                    if prev_day.year != today.year:
                        _ensure_fiscal_year(frappe, prev_day.year)
                    if future_test_date.year != today.year:
                        _ensure_fiscal_year(frappe, future_test_date.year)

                    _ensure_price_lists(frappe, currency="USD")

                    company = frappe.get_doc(
                        {
                            "doctype": "Company",
                            "company_name": company_name,
                            "abbr": "DAC",
                            "default_currency": "USD",
                            "country": "United States",
                            "create_chart_of_accounts_based_on": "Standard Template",
                        }
                    )
                    company.insert(ignore_permissions=True)

                    # Set default expense claim payable account for HRMS Expense Claim submissions
                    payable_acc = frappe.db.get_value(
                        "Account",
                        {"company": company_name, "account_type": "Payable", "is_group": 0},
                        "name",
                    )
                    if payable_acc and frappe.get_meta("Company").has_field("default_expense_claim_payable_account"):
                        frappe.db.set_value(
                            "Company", company_name, "default_expense_claim_payable_account", payable_acc
                        )

                    frappe.db.set_single_value("Global Defaults", "default_company", company_name)
                    frappe.db.set_single_value("Global Defaults", "default_currency", "USD")
                    frappe.db.set_single_value("Global Defaults", "current_fiscal_year", fy_name)

                    # Supplier & Item for Purchase Orders (use non-group leaf classifications)
                    if not frappe.db.exists("Supplier Group", "All Supplier Groups"):
                        frappe.get_doc(
                            {"doctype": "Supplier Group", "supplier_group_name": "All Supplier Groups", "is_group": 1}
                        ).insert(ignore_permissions=True)
                    supplier_group_leaf = "Raw Material"
                    if not frappe.db.exists("Supplier Group", supplier_group_leaf):
                        frappe.get_doc(
                            {
                                "doctype": "Supplier Group",
                                "supplier_group_name": supplier_group_leaf,
                                "parent_supplier_group": "All Supplier Groups",
                                "is_group": 0,
                            }
                        ).insert(ignore_permissions=True)
                    if not frappe.db.exists("Supplier", "Fresh Harvest Co-op"):
                        frappe.get_doc(
                            {
                                "doctype": "Supplier",
                                "supplier_name": "Fresh Harvest Co-op",
                                "supplier_group": supplier_group_leaf,
                            }
                        ).insert(ignore_permissions=True)

                    if not frappe.db.exists("Item Group", "All Item Groups"):
                        frappe.get_doc(
                            {"doctype": "Item Group", "item_group_name": "All Item Groups", "is_group": 1}
                        ).insert(ignore_permissions=True)
                    item_group_leaf = "Products"
                    if not frappe.db.exists("Item Group", item_group_leaf):
                        frappe.get_doc(
                            {
                                "doctype": "Item Group",
                                "item_group_name": item_group_leaf,
                                "parent_item_group": "All Item Groups",
                                "is_group": 0,
                            }
                        ).insert(ignore_permissions=True)
                    if not frappe.db.exists("UOM", "Nos"):
                        frappe.get_doc({"doctype": "UOM", "uom_name": "Nos"}).insert(ignore_permissions=True)
                    if not frappe.db.exists("Item", "FERTILIZER-50KG"):
                        frappe.get_doc(
                            {
                                "doctype": "Item",
                                "item_code": "FERTILIZER-50KG",
                                "item_name": "Organic Fertilizer 50KG",
                                "item_group": item_group_leaf,
                                "stock_uom": "Nos",
                                "is_stock_item": 0,
                            }
                        ).insert(ignore_permissions=True)

                    # Customer for Overdue Sales Invoices
                    if not frappe.db.exists("Customer Group", "All Customer Groups"):
                        frappe.get_doc(
                            {"doctype": "Customer Group", "customer_group_name": "All Customer Groups", "is_group": 1}
                        ).insert(ignore_permissions=True)
                    customer_group_leaf = "Commercial"
                    if not frappe.db.exists("Customer Group", customer_group_leaf):
                        frappe.get_doc(
                            {
                                "doctype": "Customer Group",
                                "customer_group_name": customer_group_leaf,
                                "parent_customer_group": "All Customer Groups",
                                "is_group": 0,
                            }
                        ).insert(ignore_permissions=True)
                    if not frappe.db.exists("Territory", "All Territories"):
                        frappe.get_doc(
                            {"doctype": "Territory", "territory_name": "All Territories", "is_group": 1}
                        ).insert(ignore_permissions=True)
                    territory_leaf = "United States"
                    if not frappe.db.exists("Territory", territory_leaf):
                        frappe.get_doc(
                            {
                                "doctype": "Territory",
                                "territory_name": territory_leaf,
                                "parent_territory": "All Territories",
                                "is_group": 0,
                            }
                        ).insert(ignore_permissions=True)
                    if not frappe.db.exists("Customer", "AgriMart Retailers"):
                        frappe.get_doc(
                            {
                                "doctype": "Customer",
                                "customer_name": "AgriMart Retailers",
                                "customer_group": customer_group_leaf,
                                "territory": territory_leaf,
                                "email_id": "billing@agrimart.mock",
                            }
                        ).insert(ignore_permissions=True)

                    # Ensure Gender records exist (normally created by Frappe setup wizard)
                    for gender_name in ("Male", "Female", "Other"):
                        if not frappe.db.exists("Gender", gender_name):
                            frappe.get_doc({"doctype": "Gender", "gender": gender_name}).insert(
                                ignore_permissions=True
                            )

                    # Employee + Expense Claim Type for HRMS testing
                    emp_list = frappe.get_all("Employee", limit=1, pluck="name")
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
                        emp_name = emp.name
                    else:
                        emp_name = emp_list[0]

                    # Seed one overdue submitted Sales Invoice for overdue reminder testing
                    if frappe.db.count("Sales Invoice") == 0:
                        inv = frappe.get_doc(
                            {
                                "doctype": "Sales Invoice",
                                "customer": "AgriMart Retailers",
                                "company": company_name,
                                "currency": "USD",
                                "set_posting_time": 1,
                                "posting_date": (today - datetime.timedelta(days=15)).isoformat(),
                                "due_date": (today - datetime.timedelta(days=5)).isoformat(),
                                "items": [
                                    {
                                        "item_code": "FERTILIZER-50KG",
                                        "qty": 2,
                                        "rate": 150.0,
                                    }
                                ],
                            }
                        )
                        inv.insert(ignore_permissions=True)
                        inv.submit()
                else:
                    if not frappe.db.exists("Company", company_name):
                        company_name = frappe.db.get_single_value("Global Defaults", "default_company") or ""
                    if company_name:
                        emp_list = frappe.get_all("Employee", filters={"company": company_name}, limit=1, pluck="name")
                        emp_name = emp_list[0] if emp_list else None

                # Idempotently ensure Fiscal Years, Holiday List, Leave Allocations, Payable & Expense Claim Accounts
                if company_name and frappe.db.exists("Company", company_name):
                    for yr in sorted({today.year, (today - datetime.timedelta(days=15)).year, future_test_date.year}):
                        _ensure_fiscal_year(frappe, yr)

                    _ensure_company_payable_account(frappe, company_name)
                    cost_center = ensure_company_cost_center(frappe, company_name)
                    ec_cc_updated = _ensure_draft_expense_claim_cost_centers(frappe, company_name, cost_center)
                    print(
                        f"[bootstrap] Cost Center '{cost_center}' ensured for Company '{company_name}' "
                        f"({ec_cc_updated} draft Expense Claim(s) updated)."
                    )
                    ect_updated = _ensure_expense_claim_accounts(frappe, company_name)
                    print(
                        f"[bootstrap] Expense Claim Type accounts ensured for Company '{company_name}' "
                        f"({ect_updated} updated)."
                    )

                    hl_name = _ensure_qa_holiday_list(frappe, company_name, employee_name=emp_name)
                    print(f"[bootstrap] Holiday List '{hl_name}' ensured for Company '{company_name}'.")

                    if emp_name and frappe.db.exists("Employee", emp_name):
                        if frappe.db.exists("DocType", "Leave Type"):
                            for lt_name in ("Casual Leave", "Privilege Leave"):
                                if not frappe.db.exists("Leave Type", lt_name):
                                    frappe.get_doc(
                                        {
                                            "doctype": "Leave Type",
                                            "leave_type_name": lt_name,
                                            "max_leaves_allowed": 12,
                                            "allow_negative": 0,
                                            "include_holiday": 1,
                                        }
                                    ).insert(ignore_permissions=True)

                            for alloc_yr in sorted({today.year, future_test_date.year}):
                                _ensure_leave_allocation(frappe, emp_name, company_name, alloc_yr, leave_type="Casual Leave")
                                _ensure_leave_allocation(frappe, emp_name, company_name, alloc_yr, leave_type="Privilege Leave")

                frappe.db.commit()
            except Exception as seed_err:
                import traceback

                frappe.db.rollback()
                print(f"[bootstrap] Demo seed error: {seed_err}", file=sys.stderr)
                traceback.print_exc(file=sys.stderr)
                raise

        print("[bootstrap] Telegram Settings, User Mapping, and tester environment ready.")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
