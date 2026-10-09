"""Unit tests for kubeguard diagnostics and health CLI commands."""

from unittest.mock import patch, MagicMock
from typer.testing import CliRunner
from kubeguard_cli.main import app

runner = CliRunner()


@patch("requests.get")
def test_diagnostics_json_with_override_url(mock_get):
    """Test kubeguard diagnostics --json --api-url with mock API."""
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.json.return_value = {
        "overall": "HEALTHY",
        "checks": {"api": "HEALTHY", "database": "HEALTHY"},
    }
    mock_get.return_value = mock_resp

    result = runner.invoke(app, ["diagnostics", "--json", "--api-url", "http://mock-api:8000"])
    assert result.exit_code == 0
    assert '"overall": "HEALTHY"' in result.output


@patch("requests.get")
def test_health_json_with_override_url(mock_get):
    """Test kubeguard health --json --api-url with mock API."""
    mock_resp = MagicMock()
    mock_resp.ok = True
    mock_resp.json.return_value = {"status": "healthy", "worker": "healthy"}
    mock_get.return_value = mock_resp

    result = runner.invoke(app, ["health", "--json", "--api-url", "http://mock-api:8000"])
    assert result.exit_code == 0
    assert '"status": "healthy"' in result.output
