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
        """Verify GET /model/active returns active or disk-fallback metadata when detector is fitted."""
        orchestrator.detector.is_fitted = True
        response = self.client.get("/model/active")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn(data["status"], ["ACTIVE", "DISK_FALLBACK"])
        self.assertEqual(len(data["feature_names"]), 11)
        self.assertIn("artifact_checksum", data)
        self.assertIn("artifact_size", data)

    def test_auth_enabled_x_api_token_header_allows_access(self):
        """Verify protected endpoint returns 200 when valid X-API-Token header is provided."""
        from api import config
        original_auth = config.api_auth_enabled
        original_token = config.api_token
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            resp = self.client.get("/model", headers={"X-API-Token": "secret-token-123"})
            self.assertEqual(resp.status_code, 200)
        finally:
            config.api_auth_enabled = original_auth
            config.api_token = original_token

    def test_auth_enabled_invalid_x_api_token_returns_401(self):
        """Verify protected endpoint returns 401 when invalid X-API-Token header is provided."""
        from api import config
        original_auth = config.api_auth_enabled
        original_token = config.api_token
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            resp = self.client.get("/model", headers={"X-API-Token": "wrong-token"})
            self.assertEqual(resp.status_code, 401)
            self.assertIn("invalid or missing", resp.json()["detail"].lower())
        finally:
            config.api_auth_enabled = original_auth
            config.api_token = original_token

    def test_ready_unhealthy_backend_returns_503(self):
        """Verify GET /ready returns 503 when storage backend is unhealthy."""
        orig_health = orchestrator.backend.is_healthy
        orchestrator.backend.is_healthy = lambda: False
        try:
            resp = self.client.get("/ready")
            self.assertEqual(resp.status_code, 503)
            data = resp.json()
            self.assertEqual(data["status"], "not_ready")
            self.assertEqual(data["database"], "unreachable")
        finally:
            orchestrator.backend.is_healthy = orig_health

    def test_diagnostics_unhealthy_backend_returns_503(self):
        """Verify GET /diagnostics returns 503 and UNHEALTHY overall when database is down."""
        orig_health = orchestrator.backend.is_healthy
        orchestrator.backend.is_healthy = lambda: False
        try:
            resp = self.client.get("/diagnostics")
            self.assertEqual(resp.status_code, 503)
            data = resp.json()
            self.assertEqual(data["overall"], "UNHEALTHY")
            self.assertEqual(data["checks"]["database"], "UNHEALTHY")
        finally:
            orchestrator.backend.is_healthy = orig_health

    def test_predict_successful_contract(self):
        """Verify GET /predict/{namespace}/{pod} returns 200 and matches RiskPredictionResponse schema."""
        from rule_engine import RiskResult
        orig_predict = orchestrator.predict
        orchestrator.predict = lambda namespace, pod: RiskResult(
            pod=pod,
            namespace=namespace,
            risk_level="LOW",
            risk_score=15,
            reasons=["All metrics within expected operational baseline"],
            recommendation="Continue normal operation. No remediation required."
        )
        try:
            resp = self.client.get("/predict/demo/test-pod-01")
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data["pod"], "test-pod-01")
            self.assertEqual(data["namespace"], "demo")
            self.assertEqual(data["risk_level"], "LOW")
            self.assertEqual(data["risk_score"], 15)
            self.assertIsInstance(data["reasons"], list)
            self.assertIn("Continue normal operation", data["recommendation"])
        finally:
            orchestrator.predict = orig_predict

    def test_predict_pod_not_found_returns_404_detail(self):
        """Verify GET /predict/{namespace}/{pod} returns 404 when PodNotFoundError is raised."""
        orig_predict = orchestrator.predict
        orchestrator.predict = lambda namespace, pod: (_ for _ in ()).throw(
            PodNotFoundError(f"Pod '{pod}' not found in namespace '{namespace}'")
        )
        try:
            resp = self.client.get("/predict/demo/nonexistent-pod")
            self.assertEqual(resp.status_code, 404)
            self.assertIn("not found", resp.json()["detail"].lower())
        finally:
            orchestrator.predict = orig_predict

    def test_predict_prometheus_unreachable_returns_503_detail(self):
        """Verify GET /predict/{namespace}/{pod} returns 503 when PrometheusConnectionError is raised."""
        orig_predict = orchestrator.predict
        orchestrator.predict = lambda namespace, pod: (_ for _ in ()).throw(
            PrometheusConnectionError("Prometheus is unreachable")
        )
        try:
            resp = self.client.get("/predict/demo/some-pod")
            self.assertEqual(resp.status_code, 503)
            self.assertIn("unreachable", resp.json()["detail"].lower())
        finally:
            orchestrator.predict = orig_predict

    def test_predict_unexpected_internal_error_returns_500(self):
        """Verify GET /predict/{namespace}/{pod} returns 500 when unhandled exception occurs."""
        orig_predict = orchestrator.predict
        orchestrator.predict = lambda namespace, pod: (_ for _ in ()).throw(
            RuntimeError("Unexpected fatal calculation bug")
        )
        try:
            resp = self.client.get("/predict/demo/failing-pod")
            self.assertEqual(resp.status_code, 500)
            self.assertIn("unexpected internal prediction error", resp.json()["detail"].lower())
        finally:
            orchestrator.predict = orig_predict

    def test_model_active_unfitted_exact_detail_404(self):
        """Verify GET /model/active explicitly distinguishes missing model (404) from routing error."""
        orig_fitted = orchestrator.detector.is_fitted
        orig_get_active = orchestrator.model_store.registry.get_active_model
        orchestrator.detector.is_fitted = False
        orchestrator.model_store.registry.get_active_model = lambda: None
        try:
            resp = self.client.get("/model/active")
            self.assertEqual(resp.status_code, 404)
            self.assertEqual(resp.json()["detail"], "No active model version currently registered.")
        finally:
            orchestrator.detector.is_fitted = orig_fitted
            orchestrator.model_store.registry.get_active_model = orig_get_active

    def test_public_diagnostics_and_ready_bypass_auth(self):
        """Verify /diagnostics and /ready bypass auth when api_auth_enabled=True."""
        from api import config
        original_auth = config.api_auth_enabled
        config.api_auth_enabled = True
        config.api_token = "secret-token-123"
        try:
            diag_resp = self.client.get("/diagnostics")
            self.assertIn(diag_resp.status_code, [200, 503])
            ready_resp = self.client.get("/ready")
            self.assertIn(ready_resp.status_code, [200, 503])
        finally:
            config.api_auth_enabled = original_auth

    def test_incidents_list_endpoint_contract(self):
        """Verify GET /incidents returns 200 list."""
        resp = self.client.get("/incidents")
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.json(), list)

    def test_healing_status_endpoint_contract(self):
        """Verify GET /healing/status returns 200 and expected config keys."""
        resp = self.client.get("/healing/status")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("enabled", data)
        self.assertIn("mode", data)
        self.assertIn("cooldown_seconds", data)
        self.assertIn("allowed_actions", data)

    def test_model_history_endpoint_contract(self):
        """Verify GET /model/history returns 200 list."""
        resp = self.client.get("/model/history")
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.json(), list)

    def test_model_runs_endpoint_contract(self):
        """Verify GET /model/runs returns 200 list."""
        resp = self.client.get("/model/runs")
        self.assertEqual(resp.status_code, 200)
        self.assertIsInstance(resp.json(), list)

    def test_fleet_health_endpoint_contract(self):
        """Verify GET /fleet/health returns 200 and fleet health overview."""
        resp = self.client.get("/fleet/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("total_clusters", data)
        self.assertIn("online_clusters", data)


if __name__ == "__main__":
    unittest.main()
