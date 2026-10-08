"""Unit tests for CLI kubeguard model commands."""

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


class TestModelCommandNotInstalled:

    def test_exits_when_not_installed(self, mock_not_installed):
        result = runner.invoke(app, ["model", "status"])
        assert result.exit_code == 1
        assert "not installed" in result.output.lower()


class TestModelStatusCommand:

    @patch("requests.get")
    def test_shows_active_model_status(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "model_version": 2,
            "status": "ACTIVE",
            "algorithm": "IsolationForest",
            "feature_schema_version": "v1",
            "training_sample_count": 50,
            "model_source": "historical",
            "artifact_checksum": "a1b2c3d4e5f67890",
            "trained_at": "2026-10-08T12:00:00Z",
        }
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["model", "status"])
        assert result.exit_code == 0
        assert "v2" in result.output or "2" in result.output
        assert "ACTIVE" in result.output

    @patch("requests.get")
    def test_shows_model_status_json(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        status_data = {
            "model_version": 1,
            "status": "ACTIVE",
            "feature_schema_version": "v1",
        }
        mock_resp.json.return_value = status_data
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["model", "status", "--json"])
        assert result.exit_code == 0
        parsed = json.loads(result.output)
        assert parsed["model_version"] == 1


class TestModelListCommand:

    @patch("requests.get")
    def test_shows_model_history(self, mock_get, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = [
            {
                "model_version": 2,
                "status": "ACTIVE",
                "training_sample_count": 50,
                "model_source": "historical",
                "artifact_checksum": "abc123def4567890",
                "trained_at": "2026-10-08T12:00:00Z",
            },
            {
                "model_version": 1,
                "status": "SUPERSEDED",
                "training_sample_count": 10,
                "model_source": "bootstrap",
                "artifact_checksum": "1234567890abcdef",
                "trained_at": "2026-10-08T10:00:00Z",
            },
        ]
        mock_get.return_value = mock_resp

        result = runner.invoke(app, ["model", "list"])
        assert result.exit_code == 0
        assert "ACTIVE" in result.output
        assert "v1" in result.output


class TestModelRollbackCommand:

    @patch("requests.post")
    def test_rollback_model_success(self, mock_post, mock_installed, mock_portforward):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "status": "success",
            "active_version": 1,
            "previous_version": 2,
            "message": "Successfully rolled back active model to version v1.",
        }
        mock_post.return_value = mock_resp

        result = runner.invoke(app, ["model", "rollback", "--version", "1"])
        assert result.exit_code == 0
        assert "v1" in result.output or "rolled back" in result.output.lower()
