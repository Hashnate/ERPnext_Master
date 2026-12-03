"""Tests for MOCK_TELEGRAM_MODE env var fallback and System Manager mock testing API."""

from unittest.mock import MagicMock

import pytest

from telegram_approvals_alerts.api.mock_testing import (
    get_mock_status,
    get_mock_telegram_logs,
    simulate_approval_action,
    trigger_daily_summary,
    trigger_overdue_reminders,
)
from telegram_approvals_alerts.services.mock_telegram_client import (
    generate_virtual_chat_id,
    reset_shared_mock_client,
)
from telegram_approvals_alerts.services.telegram_service import is_mock_mode_enabled
from telegram_approvals_alerts.tests.conftest import MockFrappeDoc


def test_mock_telegram_mode_env_var_supported(mock_frappe_env, monkeypatch):
    """Both MOCK_TELEGRAM_MODE and TELEGRAM_MOCK_MODE control mock mode cleanly."""
    monkeypatch.delenv("TELEGRAM_MOCK_MODE", raising=False)
    monkeypatch.setenv("MOCK_TELEGRAM_MODE", "1")
    settings = MockFrappeDoc("Telegram Settings", enabled=1, mock_mode=0)
    mock_frappe_env.get_single.return_value = settings
    assert is_mock_mode_enabled(settings) is True

    monkeypatch.setenv("MOCK_TELEGRAM_MODE", "0")
    settings.mock_mode = 1
    assert is_mock_mode_enabled(settings) is False


def test_mock_testing_api_requires_mock_mode(mock_frappe_env, monkeypatch):
    """Simulation endpoints refuse execution when mock mode is disabled."""
    monkeypatch.setenv("TELEGRAM_MOCK_MODE", "0")
    monkeypatch.setenv("MOCK_TELEGRAM_MODE", "0")
    mock_frappe_env.only_for = MagicMock()
    mock_frappe_env.throw = MagicMock(side_effect=RuntimeError("Disabled"))
    mock_frappe_env.get_single.return_value = MockFrappeDoc("Telegram Settings", enabled=1, mock_mode=0)

    with pytest.raises(RuntimeError, match="Disabled"):
        simulate_approval_action("Purchase Order", "PO-001", "approve")


def test_mock_testing_api_simulates_approval_and_triggers_tasks(mock_frappe_env, tmp_path, monkeypatch):
    """System Manager mock endpoints simulate PO approval, daily summary, overdue alerts, and logs."""
    monkeypatch.setenv("MOCK_TELEGRAM_MODE", "1")
    monkeypatch.setenv("TELEGRAM_MOCK_LOG_DIR", str(tmp_path))
    reset_shared_mock_client(log_dir=tmp_path, persist_logs=True)

    mock_frappe_env.only_for = MagicMock()
    settings = MockFrappeDoc(
        "Telegram Settings",
        enabled=1,
        mock_mode=1,
        enable_po_approval=1,
        enable_daily_summary=1,
        enable_overdue_reminders=1,
        enable_customer_email_reminders=0,
    )
    mock_frappe_env.get_single.return_value = settings
    mock_frappe_env.db.get_value.return_value = 1

    chat_id = generate_virtual_chat_id("tester@example.com")
    mock_frappe_env.get_all.return_value = [
        {
            "user": "tester@example.com",
            "telegram_chat_id": chat_id,
            "telegram_username": "qa_tester",
            "can_approve_po": 1,
        }
    ]
    po_doc = MockFrappeDoc("Purchase Order", name="PO-API-001", supplier="Test Supplier", grand_total=1200.0)
    mock_frappe_env.get_doc.return_value = po_doc

    status = get_mock_status()
    assert status["mode"] == "MOCK_TELEGRAM_API"
    assert status["mock_mode_enabled"] is True

    sim_res = simulate_approval_action("Purchase Order", "PO-API-001", "approve")
    assert sim_res["simulated"] is True
    assert sim_res["result"]["success"] is True
    assert po_doc.docstatus == 1

    mock_frappe_env.db.sql.return_value = []
    sum_res = trigger_daily_summary()
    ovd_res = trigger_overdue_reminders()
    assert sum_res["status"] == "executed"
    assert ovd_res["status"] == "executed"

    logs_res = get_mock_telegram_logs(limit=10)
    assert logs_res["active_mode"] == "MOCK_TELEGRAM_API"
    assert logs_res["mock_file_events_count"] >= 1
