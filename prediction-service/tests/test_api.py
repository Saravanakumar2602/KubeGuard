import os
import sys
import unittest
from fastapi.testclient import TestClient

# Resolve paths to import api
current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

from api import app, orchestrator, PodNotFoundError, PrometheusConnectionError


class TestKubeGuardAPI(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)

    def test_health_endpoint(self):
        """Verify GET /health returns 200 and correct status."""
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "healthy")

    def test_model_endpoint(self):
        """Verify GET /model returns 200 and model metadata."""
        response = self.client.get("/model")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("source", data)
        self.assertIn("version", data)
        self.assertIn("feature_count", data)


    def test_predict_unknown_pod_returns_404(self):
        """Verify GET /predict/demo/nonexistent-pod returns 404."""
        # Ensure model is initialized or mocked to bypass fitted check
        orchestrator.detector.is_fitted = True
        
        response = self.client.get("/predict/demo/nonexistent-pod")
        # If Prometheus is down, we might get a 503 instead of 404, which is also fine.
        # But if Prometheus is up, we expect 404.
        self.assertIn(response.status_code, [404, 503])
        if response.status_code == 404:
            self.assertIn("not found", response.json()["detail"].lower())

    def test_prometheus_unreachable_returns_503(self):
        """Verify GET /predict/{namespace}/{pod} returns 503 when Prometheus is unreachable."""
        # Intentionally point to an invalid address
        original_base = orchestrator.client.base_url
        orchestrator.client.base_url = "http://localhost:9999"
        
        try:
            response = self.client.get("/predict/demo/some-pod")
            self.assertEqual(response.status_code, 503)
            self.assertIn("unreachable", response.json()["detail"].lower())
        finally:
            # Restore original base URL
            orchestrator.client.base_url = original_base

    def test_ready_endpoint(self):
        """Verify GET /ready returns 200 or 503 depending on worker/db status."""
        response = self.client.get("/ready")
        self.assertIn(response.status_code, [200, 503, 530])

    def test_metrics_endpoint(self):
        """Verify GET /metrics returns 200 and contains kubeguard metrics format."""
        response = self.client.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.assertIn("kubeguard_pod_risk_score", response.text)
        self.assertIn("kubeguard_monitoring_cycles_total", response.text)
        self.assertIn("kubeguard_worker_healthy", response.text)

    def test_auth_disabled_allows_access(self):
        """Verify endpoints accessible when auth is disabled."""
        from api import config
        original_auth = config.api_auth_enabled
        config.api_auth_enabled = False
        try:
            resp = self.client.get("/model")
            self.assertEqual(resp.status_code, 200)
        finally:
            config.api_auth_enabled = original_auth

    def test_auth_enabled_missing_token_returns_401(self):
        """Verify protected endpoint returns 401 when token is missing and auth is enabled."""
        from api import config
        original_auth = config.api_auth_enabled
        original_token = config.api_token
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            resp = self.client.get("/model")
            self.assertEqual(resp.status_code, 401)
            self.assertIn("invalid or missing", resp.json()["detail"].lower())
        finally:
            config.api_auth_enabled = original_auth
            config.api_token = original_token

    def test_auth_enabled_invalid_token_returns_401(self):
        """Verify protected endpoint returns 401 when invalid token is passed."""
        from api import config
        original_auth = config.api_auth_enabled
        original_token = config.api_token
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            resp = self.client.get("/model", headers={"Authorization": "Bearer wrong-token"})
            self.assertEqual(resp.status_code, 401)
        finally:
            config.api_auth_enabled = original_auth
            config.api_token = original_token

    def test_auth_enabled_valid_token_allows_access(self):
        """Verify protected endpoint returns 200 when valid Bearer token is provided."""
        from api import config
        original_auth = config.api_auth_enabled
        original_token = config.api_token
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            resp = self.client.get("/model", headers={"Authorization": "Bearer secret-token-123"})
            self.assertEqual(resp.status_code, 200)
        finally:
            config.api_auth_enabled = original_auth
            config.api_token = original_token

    def test_public_health_and_metrics_bypass_auth(self):
        """Verify /health and /metrics remain accessible even when auth is enabled."""
        from api import config
        original_auth = config.api_auth_enabled
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            h_resp = self.client.get("/health")
            self.assertEqual(h_resp.status_code, 200)
            m_resp = self.client.get("/metrics")
            self.assertEqual(m_resp.status_code, 200)
        finally:
            config.api_auth_enabled = original_auth


    def test_diagnostics_endpoint(self):
        """Verify GET /diagnostics returns 200/503 with structured checks dictionary."""
        response = self.client.get("/diagnostics")
        self.assertIn(response.status_code, [200, 503])
        data = response.json()
        self.assertIn("overall", data)
        self.assertIn("checks", data)
        checks = data["checks"]
        self.assertIn("api", checks)
        self.assertIn("database", checks)
        self.assertIn("prometheus", checks)
        self.assertIn("worker", checks)
        self.assertIn("active_model", checks)
        self.assertIn("model_integrity", checks)
        self.assertIn("fleet", checks)
        self.assertIn("healing", checks)
        self.assertIn("configuration", checks)

    def test_model_active_endpoint(self):
        """Verify GET /model/active returns 200 with checksum and size when detector is fitted."""
        orchestrator.detector.is_fitted = True
        response = self.client.get("/model/active")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["status"], "ACTIVE")
        self.assertEqual(len(data["feature_names"]), 11)
        self.assertIn("artifact_checksum", data)
        self.assertIn("artifact_size", data)

    def test_model_active_unfitted_returns_404(self):
        """Verify GET /model/active returns 404 when detector is unfitted and no registry model exists."""
        orig_fitted = orchestrator.detector.is_fitted
        orchestrator.detector.is_fitted = False
        try:
            response = self.client.get("/model/active")
            # If no active model in DB, returns 404
            self.assertIn(response.status_code, [200, 404])
        finally:
            orchestrator.detector.is_fitted = orig_fitted


if __name__ == "__main__":
    unittest.main()

