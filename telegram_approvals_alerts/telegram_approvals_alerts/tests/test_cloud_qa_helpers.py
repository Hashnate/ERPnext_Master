"""
Unit tests for cloud QA helper scripts and workflow safety defaults.
All tests run offline using monkeypatched env vars and fake Frappe/HTTP stubs.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent.parent
DOCKER_DIR = PLUGIN_ROOT / "docker"
WORKFLOW_PATH = PLUGIN_ROOT.parent / ".github" / "workflows" / "telegram-live-qa.yml"


def _load_docker_module(name: str):
    path = DOCKER_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_build_sanitized_smtp_summary_excludes_secrets():
    mod = _load_docker_module("verify_live_smtp")
    account_info = {
        "smtp_server": "smtp.example.test",
        "smtp_port": 465,
        "use_ssl": 1,
        "use_tls": 0,
        "email_id": "alerts@example.test",
    }
    rows = [
        {
            "name": "EQ-0001",
            "status": "Sent",
            "reference_doctype": "Purchase Order",
            "reference_name": "PO-001",
            "error": "",
        },
        {
            "name": "EQ-0002",
            "status": "Error",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "error": "Temporary error",
        },
    ]
    summary = mod.build_sanitized_smtp_summary(account_info, "alerts@example.test", rows)
    assert summary["smtp_server"] == "smtp.example.test"
    assert summary["smtp_port"] == 465
    assert summary["use_ssl"] == 1
    assert summary["use_tls"] == 0
    assert summary["sent_count"] == 1
    assert summary["total_checked"] == 2
    serialized = json.dumps(summary)
    assert "password" not in serialized.lower()


def test_forward_update_to_erpnext_webhook_passes_secret_header():
    mod = _load_docker_module("verify_live_telegram_bridge")
    fake_http = MagicMock()
    fake_http.post_json.return_value = (200, {"message": {"status": "ok"}})
    update = {"update_id": 101, "callback_query": {"id": "cb1", "data": "app:PO:PO-1"}}

    status_code, resp = mod.forward_update_to_erpnext_webhook(
        fake_http, update, webhook_secret="unit-test-secret"
    )
    assert status_code == 200
    assert resp["message"]["status"] == "ok"
    fake_http.post_json.assert_called_once_with(
        "/api/method/telegram_approvals_alerts.api.webhook.telegram_webhook",
        update,
        headers={
            "Content-Type": "application/json",
            "X-Telegram-Bot-Api-Secret-Token": "unit-test-secret",
        },
    )


def test_bootstrap_configures_env_driven_ssl_smtp_without_hardcoding(tmp_path, monkeypatch):
    bench_dir = tmp_path / "frappe-bench"
    sites_dir = bench_dir / "sites"
    (sites_dir / "frontend").mkdir(parents=True)

    mod = _load_docker_module("bootstrap_tester_data")
    created_docs = []

    class _FakeDoc:
        def __init__(self, doctype, **kwargs):
            self.doctype = doctype
            for k, v in kwargs.items():
                setattr(self, k, v)

        def insert(self, ignore_permissions=False):
            created_docs.append(self)
            return self

        def save(self, ignore_permissions=False):
            created_docs.append(self)
            return self

    fake_settings = _FakeDoc(
        "Telegram Settings",
        enabled=0,
        mock_mode=0,
        bot_username="",
        owner_chat_id="",
        accounts_chat_id="",
    )

    def fake_get_doc(arg, name=None):
        if isinstance(arg, dict):
            return _FakeDoc(arg.get("doctype", ""), **arg)
        return _FakeDoc(arg, name=name)

    fake_frappe = SimpleNamespace(
        init=lambda site=None, sites_path=None: None,
        connect=lambda: None,
        destroy=lambda: None,
        get_single=lambda _dt: fake_settings,
        get_doc=fake_get_doc,
        new_doc=lambda dt: _FakeDoc(dt),
        get_all=lambda dt, **kwargs: [],
        db=SimpleNamespace(
            exists=lambda dt, filters=None: False if dt == "Email Account" else True,
            count=lambda _dt: 1,
            set_value=MagicMock(),
            commit=MagicMock(),
        ),
    )

    monkeypatch.setenv("SITES_PATH", str(sites_dir))
    monkeypatch.setenv("SITE_NAME", "frontend")
    monkeypatch.setenv("SEED_DEMO_DATA", "0")
    monkeypatch.setenv("MOCK_TELEGRAM_MODE", "1")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USE_SSL", "1")
    monkeypatch.setenv("SMTP_USE_TLS", "0")
    monkeypatch.setenv("SMTP_USER", "user@example.test")
    monkeypatch.setenv("SMTP_PASSWORD", "dummy-ci-password")
    monkeypatch.setitem(__import__("sys").modules, "frappe", fake_frappe)

    mod.main()

    email_accounts = [d for d in created_docs if getattr(d, "doctype", "") == "Email Account"]
    assert len(email_accounts) == 1
    ea = email_accounts[0]
    assert ea.smtp_server == "smtp.example.test"
    assert ea.smtp_port == 465
    assert ea.use_ssl == 1
    assert ea.use_tls == 0
    assert ea.no_smtp_authentication == 0
    assert ea.default_outgoing == 1


def test_telegram_live_qa_workflow_keeps_mock_default_and_gates_live_runs():
    if not WORKFLOW_PATH.exists():
        pytest.skip("Repo-root .github/workflows is not present in isolated plugin test container")
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    # PyYAML parses bare `on:` as boolean True
    on_block = data.get("on") if "on" in data else data.get(True)
    dispatch_inputs = on_block["workflow_dispatch"]["inputs"]

    assert dispatch_inputs["run_app_installer_e2e"]["default"] is True
    assert dispatch_inputs["run_live_smtp"]["default"] is False
    assert dispatch_inputs["run_live_telegram"]["default"] is False

    steps = data["jobs"]["live-erpnext-hrms-qa"]["steps"]
    live_smtp_step = next(s for s in steps if "Live SMTP" in s["name"])
    live_tg_step = next(s for s in steps if "Live Telegram" in s["name"])
    assert "workflow_dispatch" in live_smtp_step["if"]
    assert "inputs.run_live_smtp == true" in live_smtp_step["if"]
    assert "workflow_dispatch" in live_tg_step["if"]
    assert "inputs.run_live_telegram == true" in live_tg_step["if"]


def test_start_sh_falls_back_to_frappe_app_before_plugin_install():
    start_sh = (DOCKER_DIR / "start.sh").read_text(encoding="utf-8")
    assert 'WSGI_APP="frappe.app:application"' in start_sh
    assert "import telegram_approvals_alerts.wsgi" in start_sh
    assert 'WSGI_APP="telegram_approvals_alerts.wsgi:application"' in start_sh
    assert '"$WSGI_APP"' in start_sh


def test_setup_site_sh_matches_first_column_of_list_apps():
    setup_sh = (DOCKER_DIR / "setup-site.sh").read_text(encoding="utf-8")
    assert "is_site_app_installed()" in setup_sh
    assert "awk '{print $1}'" in setup_sh
    assert 'list-apps | grep -qx' not in setup_sh


def test_verify_app_installer_live_wait_polls_mariadb_until_installed(tmp_path, monkeypatch):
    mod = _load_docker_module("verify_app_installer_live")
    out_log = tmp_path / "install.log"
    states = iter(
        [
            {"name": "Telegram Approvals Alerts", "status": "Installing", "log": "Step 1..."},
            {"name": "Telegram Approvals Alerts", "status": "Installed", "installed_version": "0.0.1", "log": "Done!"},
        ]
    )
    monkeypatch.setattr(mod, "_query_app_installer_row", lambda *a, **kw: next(states))
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    row = mod.wait_for_app_installer_job(str(tmp_path), "frontend", "Telegram Approvals Alerts", 30, str(out_log))
    assert row["status"] == "Installed"
    assert out_log.read_text(encoding="utf-8") == "Done!"


def test_live_qa_workflow_restarts_containers_and_runs_desk_ui_test():
    if not WORKFLOW_PATH.exists():
        pytest.skip("Repo-root .github/workflows is not present in isolated plugin test container")
    content = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "verify_app_installer_ui.py --phase install" in content
    assert "verify_app_installer_live.py --phase wait" in content
    assert "restart backend queue-short queue-long scheduler websocket" in content
    assert "import telegram_approvals_alerts as t" in content
    assert "verify_app_installer_live.py --phase verify" in content
    assert "verify_app_installer_ui.py --phase verify" in content


def test_verify_app_installer_ui_install_waits_for_add_new_app_not_list_row():
    ui_script = (DOCKER_DIR / "verify_app_installer_ui.py").read_text(encoding="utf-8")
    install_section = ui_script.split("def run_install_phase", 1)[1].split("def run_verify_phase", 1)[0]
    assert ".list-row-container" not in install_section
    assert "to_be_visible" in install_section
    assert "to_be_enabled" in install_section
    assert 'to_contain_text("Add New App"' in install_section
    assert "Add & Install" in install_section


def test_collect_outbound_delivery_evidence_both_chats_succeed():
    mod = _load_docker_module("verify_live_telegram_bridge")
    owner_chat = "111111"
    accounts_chat = "222222"
    logs = [
        {
            "name": "TL-1",
            "status": "Success",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": owner_chat,
            "response_payload": json.dumps({"message_id": 501}),
        },
        {
            "name": "TL-2",
            "status": "Success",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": accounts_chat,
            "response_payload": json.dumps({"message_id": 502}),
        },
    ]
    targets = [
        ("Overdue Invoice Reminder", "Telegram Settings", "Overdue Reminder", [owner_chat, accounts_chat]),
    ]
    deliveries, unauthorized = mod.collect_outbound_delivery_evidence(
        logs, targets, {owner_chat, accounts_chat}
    )
    assert not unauthorized
    assert len(deliveries) == 1
    assert deliveries[0]["success"] is True
    assert deliveries[0]["delivery_count"] == 2
    assert deliveries[0]["message_ids"] == [501, 502]
    assert deliveries[0]["expected_chat_ids"] == [owner_chat, accounts_chat]
    assert deliveries[0]["missing_chat_ids"] == []


def test_collect_outbound_delivery_evidence_owner_succeeds_accounts_fails():
    mod = _load_docker_module("verify_live_telegram_bridge")
    owner_chat = "111111"
    accounts_chat = "222222"
    logs = [
        {
            "name": "TL-1",
            "status": "Success",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": owner_chat,
            "response_payload": json.dumps({"message_id": 501}),
        },
        {
            "name": "TL-2",
            "status": "Failed",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": accounts_chat,
            "response_payload": json.dumps({"error_code": 400, "description": "Bad Request: chat not found"}),
        },
    ]
    targets = [
        ("Overdue Invoice Reminder", "Telegram Settings", "Overdue Reminder", [owner_chat, accounts_chat]),
    ]
    deliveries, unauthorized = mod.collect_outbound_delivery_evidence(
        logs, targets, {owner_chat, accounts_chat}
    )
    assert not unauthorized
    assert deliveries[0]["success"] is False
    assert deliveries[0]["missing_chat_ids"] == [accounts_chat]
    assert deliveries[0]["message_ids"] == [501]
    assert deliveries[0]["errors"] == ["Bad Request: chat not found"]


def test_collect_outbound_delivery_evidence_accounts_succeeds_owner_fails():
    mod = _load_docker_module("verify_live_telegram_bridge")
    owner_chat = "111111"
    accounts_chat = "222222"
    logs = [
        {
            "name": "TL-1",
            "status": "Failed",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": owner_chat,
            "response_payload": json.dumps({"error_code": 403, "description": "Forbidden: bot was blocked by the user"}),
        },
        {
            "name": "TL-2",
            "status": "Success",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": accounts_chat,
            "response_payload": json.dumps({"message_id": 502}),
        },
    ]
    targets = [
        ("Overdue Invoice Reminder", "Telegram Settings", "Overdue Reminder", [owner_chat, accounts_chat]),
    ]
    deliveries, unauthorized = mod.collect_outbound_delivery_evidence(
        logs, targets, {owner_chat, accounts_chat}
    )
    assert not unauthorized
    assert deliveries[0]["success"] is False
    assert deliveries[0]["missing_chat_ids"] == [owner_chat]
    assert deliveries[0]["message_ids"] == [502]
    assert deliveries[0]["errors"] == ["Forbidden: bot was blocked by the user"]


def test_collect_outbound_delivery_evidence_identical_chat_ids_avoids_duplicate_check():
    mod = _load_docker_module("verify_live_telegram_bridge")
    shared_chat = "111111"
    logs = [
        {
            "name": "TL-1",
            "status": "Success",
            "reference_doctype": "Telegram Settings",
            "reference_name": "Overdue Reminder",
            "telegram_chat_id": shared_chat,
            "response_payload": json.dumps({"message_id": 601}),
        },
    ]
    targets = [
        ("Overdue Invoice Reminder", "Telegram Settings", "Overdue Reminder", [shared_chat, shared_chat]),
    ]
    deliveries, unauthorized = mod.collect_outbound_delivery_evidence(
        logs, targets, {shared_chat}
    )
    assert not unauthorized
    assert deliveries[0]["success"] is True
    assert deliveries[0]["delivery_count"] == 1
    assert deliveries[0]["expected_chat_ids"] == [shared_chat]
    assert deliveries[0]["missing_chat_ids"] == []
    assert deliveries[0]["message_ids"] == [601]


def test_telegram_live_qa_workflow_callback_wait_defaults_false():
    if not WORKFLOW_PATH.exists():
        pytest.skip("Repo-root .github/workflows is not present in isolated plugin test container")
    yaml = pytest.importorskip("yaml")
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    on_block = data.get("on") if "on" in data else data.get(True)
    dispatch_inputs = on_block["workflow_dispatch"]["inputs"]
    assert dispatch_inputs["telegram_wait_for_callbacks"]["default"] is False
    content = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "TELEGRAM_WAIT_FOR_CALLBACKS=" in content
    assert "TELEGRAM_ACCOUNTS_CHAT_ID=" in content


