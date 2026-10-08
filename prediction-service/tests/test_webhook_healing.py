"""Unit tests for Phase 24 Enterprise Observability & Custom Webhook Remediation."""

import json
import hmac
import hashlib
import time
import pytest
from unittest.mock import MagicMock, patch

from config import KubeGuardConfig
from healing.actions import HealingAction, ActionResult
from healing.policy import HealingPolicy
from healing.executor import K8sExecutor
from healing.engine import HealingEngine


def test_webhook_config_defaults(monkeypatch):
    """Test webhook configuration defaults and environment overrides."""
    monkeypatch.delenv("WEBHOOK_ENABLED", raising=False)
    monkeypatch.delenv("WEBHOOK_URL", raising=False)
    monkeypatch.delenv("WEBHOOK_SECRET", raising=False)

    cfg = KubeGuardConfig.from_env()
    assert cfg.webhook_enabled is False
    assert cfg.webhook_url == ""
    assert cfg.webhook_method == "POST"
    assert cfg.webhook_secret == ""

    monkeypatch.setenv("WEBHOOK_ENABLED", "true")
    monkeypatch.setenv("WEBHOOK_URL", "https://remediation.internal/api/v1/heal")
    monkeypatch.setenv("WEBHOOK_METHOD", "PUT")
    monkeypatch.setenv("WEBHOOK_SECRET", "super-secret-hmac-key")
    monkeypatch.setenv("WEBHOOK_HEADERS", "X-Custom-Auth: Bearer 12345, X-Cluster: prod-us-east")

    cfg_custom = KubeGuardConfig.from_env()
    assert cfg_custom.webhook_enabled is True
    assert cfg_custom.webhook_url == "https://remediation.internal/api/v1/heal"
    assert cfg_custom.webhook_method == "PUT"
    assert cfg_custom.webhook_secret == "super-secret-hmac-key"
    assert "X-Custom-Auth" in cfg_custom.webhook_headers


def test_webhook_policy_evaluation():
    """Test policy evaluation when action is WEBHOOK."""
    # Webhook disabled globally / action not allowed
    cfg_disabled = KubeGuardConfig(
        healing_enabled=True,
        healing_dry_run=False,
        healing_allowed_actions=["restart"],
        webhook_enabled=False,
    )
    policy_disabled = HealingPolicy(cfg_disabled)
    dec_disabled = policy_disabled.evaluate(
        incident_id="inc-1",
        namespace="default",
        pod="app-pod-1234",
        risk_level="HIGH",
        risk_score=85,
        incident_created_at=time.time() - 120,
        requested_action=HealingAction.WEBHOOK,
    )
    assert dec_disabled.allowed is False
    assert len(dec_disabled.reason) > 0

    # Webhook enabled and allowed
    cfg_enabled = KubeGuardConfig(
        healing_enabled=True,
        healing_dry_run=False,
        healing_allowed_actions=["restart", "webhook"],
        webhook_enabled=True,
        webhook_url="http://localhost:8080/hook",
    )
    policy_enabled = HealingPolicy(cfg_enabled)
    dec_enabled = policy_enabled.evaluate(
        incident_id="inc-2",
        namespace="default",
        pod="app-pod-1234",
        risk_level="HIGH",
        risk_score=90,
        incident_created_at=time.time() - 120,
        requested_action=HealingAction.WEBHOOK,
    )
    assert dec_enabled.allowed is True
    assert dec_enabled.action == HealingAction.WEBHOOK


@patch("requests.request")
def test_executor_webhook_success(mock_request):
    """Test successful webhook HTTP execution with HMAC signature calculation."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = '{"status": "remediation_triggered"}'
    mock_request.return_value = mock_resp

    executor = K8sExecutor()
    res = executor.execute_webhook(
        url="https://hooks.internal/remediate",
        namespace="default",
        pod="payment-service-6789-xyz",
        incident_id="inc-100",
        risk_level="HIGH",
        risk_score=95,
        method="POST",
        secret="my-signing-secret",
        custom_headers="X-Cluster-Env: production",
    )

    assert res.success is True
    assert res.action == HealingAction.WEBHOOK
    assert res.metadata["status_code"] == 200

    # Verify requests payload and headers
    mock_request.assert_called_once()
    kwargs = mock_request.call_args[1]
    assert kwargs["method"] == "POST"
    assert kwargs["url"] == "https://hooks.internal/remediate"

    headers = kwargs["headers"]
    assert headers["X-Cluster-Env"] == "production"
    assert "X-KubeGuard-Signature" in headers
    assert headers["X-KubeGuard-Signature"].startswith("sha256=")

    # Verify payload content and signature validity
    body_bytes = kwargs["data"]
    sig = hmac.new(b"my-signing-secret", body_bytes, hashlib.sha256).hexdigest()
    assert headers["X-KubeGuard-Signature"] == f"sha256={sig}"

    payload = json.loads(body_bytes.decode("utf-8"))
    assert payload["event"] == "kubeguard.remediation.webhook"
    assert payload["incident_id"] == "inc-100"
    assert payload["namespace"] == "default"
    assert payload["pod"] == "payment-service-6789-xyz"
    assert payload["risk_level"] == "HIGH"
    assert payload["risk_score"] == 95


@patch("requests.request")
def test_executor_webhook_failure(mock_request):
    """Test webhook HTTP failure (500 Internal Server Error)."""
    mock_resp = MagicMock()
    mock_resp.status_code = 500
    mock_resp.text = "Internal Remediation Error"
    mock_request.return_value = mock_resp

    executor = K8sExecutor()
    res = executor.execute_webhook(
        url="https://hooks.internal/remediate",
        namespace="default",
        pod="cart-service-1234",
        incident_id="inc-101",
    )

    assert res.success is False
    assert "500" in res.error_message


def test_executor_webhook_missing_url():
    """Test webhook execution fails cleanly when URL is missing."""
    executor = K8sExecutor()
    res = executor.execute_webhook(
        url="",
        namespace="default",
        pod="cart-service-1234",
    )
    assert res.success is False
    assert "Missing WEBHOOK_URL" in res.error_message


@patch("requests.request")
def test_healing_engine_webhook_pipeline(mock_request):
    """Test end-to-end webhook execution flow through HealingEngine with timeline audit."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.text = '{"status": "ok"}'
    mock_request.return_value = mock_resp

    cfg = KubeGuardConfig(
        healing_enabled=True,
        healing_dry_run=False,
        healing_allowed_actions=["webhook"],
        webhook_enabled=True,
        webhook_url="https://hooks.internal/remediate",
        webhook_secret="test-secret",
    )
    engine = HealingEngine(cfg)

    mock_store = MagicMock()
    mock_store.get_healing_attempts.return_value = []

    res = engine.process_incident(
        incident_id="inc-webhook-99",
        namespace="default",
        pod="auth-service-5678-abc",
        risk_level="HIGH",
        risk_score=92,
        incident_created_at=time.time() - 120,
        incident_store=mock_store,
        requested_action=HealingAction.WEBHOOK,
    )

    assert res["status"] == "SUCCEEDED"
    assert res["action"] == "webhook"
    assert res["dry_run"] is False

    # Check timeline events generated
    assert mock_store.add_timeline_event.call_count >= 2
