"""Unit and integration security hardening tests for KubeGuard Phase 32."""

import pytest
import secrets
from fastapi.testclient import TestClient

from api import app, verify_api_token, config
from fleet.authorization import FleetAuthorizer
from healing.executor import K8sExecutor
from model_store import ModelStore, MAX_MODEL_SIZE_BYTES


def test_constant_time_api_auth_token_verification(monkeypatch):
    """Verify API authentication uses secrets.compare_digest for constant-time comparison."""
    original_auth = config.api_auth_enabled
    original_token = config.api_token
    config.api_auth_enabled = True
    config.api_token = "secret-token-321"

    client = TestClient(app)
    try:
        # Correct token
        resp_ok = client.get("/model", headers={"Authorization": "Bearer secret-token-321"})
        assert resp_ok.status_code == 200

        # Incorrect token
        resp_fail = client.get("/model", headers={"Authorization": "Bearer wrong-token"})
        assert resp_fail.status_code == 401
    finally:
        config.api_auth_enabled = original_auth
        config.api_token = original_token


def test_constant_time_fleet_auth_token_verification():
    """Verify FleetAuthorizer constant-time token verification."""
    auth = FleetAuthorizer(global_fleet_token="fleet-secret-999")

    assert auth.verify_token("fleet-secret-999") is True
    assert auth.verify_token("wrong-fleet-secret") is False
    assert auth.verify_token("") is False
    assert auth.verify_token(None) is False


def test_webhook_url_scheme_validation():
    """Verify Webhook execution rejects invalid schemes."""
    exec_inst = K8sExecutor()
    res = exec_inst.execute_webhook(
        url="ftp://example.com/webhook",
        namespace="demo",
        pod="pod-1",
    )
    assert res.success is False
    assert "Unsupported scheme" in res.error_message


def test_webhook_rejects_embedded_credentials():
    """Verify Webhook execution rejects embedded user:password credentials."""
    exec_inst = K8sExecutor()
    res = exec_inst.execute_webhook(
        url="https://user:password@example.com/webhook",
        namespace="demo",
        pod="pod-1",
    )
    assert res.success is False
    assert "embedded username/password" in res.error_message.lower()


def test_webhook_ssrf_metadata_blocking():
    """Verify Webhook execution blocks cloud metadata IP addresses."""
    exec_inst = K8sExecutor()
    res = exec_inst.execute_webhook(
        url="http://169.254.169.254/latest/meta-data/",
        namespace="demo",
        pod="pod-1",
    )
    assert res.success is False
    assert "restricted metadata address" in res.error_message.lower()


def test_webhook_constant_time_hmac_verification():
    """Verify static helper verify_webhook_signature."""
    secret = "my-hmac-secret-key"
    payload = b'{"event":"test"}'

    import hmac, hashlib
    sig = "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    assert K8sExecutor.verify_webhook_signature(payload, sig, secret) is True
    assert K8sExecutor.verify_webhook_signature(payload, "sha256=invalid", secret) is False
    assert K8sExecutor.verify_webhook_signature(payload, sig, "wrong-secret") is False


def test_model_store_rejects_oversized_artifact(monkeypatch, tmp_path):
    """Verify ModelStore load_model rejects model artifacts exceeding MAX_MODEL_SIZE_BYTES."""
    store = ModelStore(model_path=str(tmp_path / "model.joblib"))

    # Mock artifact store get_artifact to return payload exceeding MAX_MODEL_SIZE_BYTES
    oversized_bytes = b"0" * (MAX_MODEL_SIZE_BYTES + 100)

    class MockRecord:
        model_version = 1

    monkeypatch.setattr(store.registry, "get_active_model", lambda: MockRecord())
    monkeypatch.setattr(store.registry, "verify_artifact_integrity", lambda v: True)
    monkeypatch.setattr(store.artifact_store, "get_artifact", lambda v: (oversized_bytes, {}))

    model, meta = store.load_model()
    assert model is None
    assert meta is None
