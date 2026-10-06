"""Unit tests for CLI kubeguard healing commands."""

from __future__ import annotations

import json
from unittest.mock import patch, MagicMock

import pytest
from typer.testing import CliRunner

from kubeguard_cli.main import app

runner = CliRunner()


@pytest.fixture
def mock_not_installed():
    with patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=False):
        yield


@pytest.fixture
def mock_installed():
    with patch("kubeguard_cli.utils.helm.helm_release_exists", return_value=True):
        yield


@pytest.fixture
def mock_portforward():
    with patch("kubeguard_cli.utils.portforward.PortForwardContext") as mock_pf:
        ctx_instance = MagicMock()
        ctx_instance.__enter__.return_value = "http://localhost:8000"
        mock_pf.return_value = ctx_instance
        yield mock_pf


class TestHealingCommandNotInstalled:

    def test_exits_when_not_installed(self, mock_not_installed):
        result = runner.invoke(app, ["healing", "status"])
        assert result.exit_code == 1
        assert "not installed" in result.output.lower()


class TestHealingStatusCommand:

    @patch("requests.get")
    def test_shows_healing_status(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "enabled": True,
            "mode": "DRY-RUN",
            "require_high_risk": True,
            "min_incident_age_seconds": 60,
            "cooldown_seconds": 300,
            "max_actions_per_hour": 3,
            "allowed_actions": ["restart"],
            "excluded_namespaces": ["kube-system", "monitoring"],
            "excluded_workloads": [],
        }
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["healing", "status"])
        assert result.exit_code == 0
        assert "ENABLED" in result.output
        assert "DRY-RUN" in result.output

    @patch("requests.get")
    def test_shows_healing_status_json(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        status_data = {
            "enabled": False,
            "mode": "ACTIVE",
            "allowed_actions": ["restart"],
        }
        mock_resp.json.return_value = status_data
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["healing", "status", "--json"])
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["enabled"] is False


class TestHealingHistoryCommand:

    @patch("requests.get")
    def test_shows_healing_history(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = [
            {
                "attempt_id": "att-1234567890",
                "incident_id": "inc-1234567890",
                "namespace": "demo",
                "pod": "memory-growth",
                "action": "RESTART_POD",
                "status": "DRY_RUN",
                "dry_run": True,
                "requested_at": "2026-10-06T10:00:00Z",
            }
        ]
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["healing", "history"])
        assert result.exit_code == 0
        assert "demo" in result.output
        assert "DRY" in result.output

    @patch("requests.get")
    def test_shows_healing_history_empty(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = []
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["healing", "history"])
        assert result.exit_code == 0
        assert "No healing history" in result.output
