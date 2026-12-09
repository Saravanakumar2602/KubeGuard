"""Unit tests for the `kubeguard digest` CLI command."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from typer.testing import CliRunner

from kubeguard_cli.main import app

runner = CliRunner()


@contextmanager
def _fake_pf(*args, **kwargs):
    yield "http://127.0.0.1:18000"


def test_cli_digest_latest_reads_stored_summary():
    """`kubeguard digest` fetches /digest/latest and renders summary without generating."""
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "status": "ok",
        "digest": {
            "digest_id": "digest-abc123",
            "window_hours": 6.0,
            "source": "gemini",
            "model_used": "gemini-2.5-flash",
            "created_at_iso": "2026-12-09T06:00:00Z",
            "prompt_tokens": 140,
            "output_tokens": 45,
            "cached": False,
            "summary_text": "Cluster Status: 1 HIGH risk pod.",
        },
    }
    mock_resp.raise_for_status.return_value = None

    with (
        patch("kubeguard_cli.commands.digest.helm.helm_release_exists", return_value=True),
        patch("kubeguard_cli.utils.portforward.PortForwardContext", _fake_pf),
        patch("kubeguard_cli.commands.digest.requests.get", return_value=mock_resp),
    ):
        result = runner.invoke(app, ["digest"])

    assert result.exit_code == 0
    assert "digest-abc123" in result.output
    assert "Cluster Status: 1 HIGH risk pod." in result.output


def test_cli_digest_generate_calls_post():
    """`kubeguard digest --generate --hours 6` calls POST /digest/generate."""
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "status": "ok",
        "digest": {
            "digest_id": "digest-new999",
            "window_hours": 6.0,
            "source": "gemini",
            "model_used": "gemini-2.5-flash",
            "created_at_iso": "2026-12-09T06:10:00Z",
            "prompt_tokens": 180,
            "output_tokens": 60,
            "cached": False,
            "summary_text": "Fresh shift brief.",
        },
    }
    mock_resp.raise_for_status.return_value = None

    with (
        patch("kubeguard_cli.commands.digest.helm.helm_release_exists", return_value=True),
        patch("kubeguard_cli.utils.portforward.PortForwardContext", _fake_pf),
        patch("kubeguard_cli.commands.digest.requests.post", return_value=mock_resp) as mock_post,
    ):
        result = runner.invoke(app, ["digest", "--generate", "--hours", "6"])

    assert result.exit_code == 0
    assert "digest-new999" in result.output
    mock_post.assert_called_once()


def test_cli_summary_alias_and_history_table():
    """`kubeguard summary --history` uses the alias and prints the history table cleanly."""
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "status": "ok",
        "digests": [
            {
                "digest_id": "digest-hist1",
                "window_hours": 6.0,
                "source": "gemini",
                "model_used": "gemini-3.5-flash-lite",
                "prompt_tokens": 200,
                "output_tokens": 50,
                "created_at_iso": "2026-12-09T06:00:00Z",
            }
        ],
    }
    mock_resp.raise_for_status.return_value = None

    with (
        patch("kubeguard_cli.commands.digest.helm.helm_release_exists", return_value=True),
        patch("kubeguard_cli.utils.portforward.PortForwardContext", _fake_pf),
        patch("kubeguard_cli.commands.digest.requests.get", return_value=mock_resp),
    ):
        result = runner.invoke(app, ["summary", "--history"])

    assert result.exit_code == 0
    assert "KubeGuard Shift / Ops Digest History" in result.output
    assert "200/50" in result.output
