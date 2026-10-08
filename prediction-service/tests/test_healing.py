"""Unit tests for KubeGuard Auto-Healing subsystem (Phase 20)."""

import os
import time
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from config import KubeGuardConfig
from healing.actions import HealingAction
from healing.policy import HealingPolicy, PolicyDecision
from healing.executor import K8sExecutor
from healing.verifier import HealingVerifier, VerificationResult
from healing.engine import HealingEngine
from incident_store import IncidentStore, Incident


class TestHealingPolicy(unittest.TestCase):
    """Test HealingPolicy safety controls and rule evaluation."""

    def setUp(self):
        self.config = KubeGuardConfig(
            healing_enabled=True,
            healing_dry_run=True,
            healing_require_high_risk=True,
            healing_min_incident_age_seconds=60,
            healing_cooldown_seconds=300,
            healing_max_actions_per_hour=3,
            healing_allowed_actions=["restart"],
            healing_excluded_namespaces=["kube-system", "monitoring", "kubeguard"],
            healing_excluded_workloads=["critical-db"],
        )
        self.policy = HealingPolicy(self.config)

    def test_policy_disabled(self):
        self.config.healing_enabled = False
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 100
        )
        self.assertFalse(decision.allowed)
        self.assertIn("disabled", decision.reason)
        self.assertEqual(decision.action, HealingAction.NONE)

    def test_policy_low_risk_blocked(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="LOW", risk_score=25, incident_created_at=time.time() - 100
        )
        self.assertFalse(decision.allowed)
        self.assertIn("HIGH", decision.reason)

    def test_policy_medium_risk_blocked(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="MEDIUM", risk_score=45, incident_created_at=time.time() - 100
        )
        self.assertFalse(decision.allowed)
        self.assertIn("HIGH", decision.reason)

    def test_policy_excluded_namespace(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="kube-system", pod="apiserver",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 100
        )
        self.assertFalse(decision.allowed)
        self.assertIn("excluded namespace", decision.reason)

    def test_policy_excluded_workload(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="critical-db-0",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 100
        )
        self.assertFalse(decision.allowed)
        self.assertIn("excluded workload", decision.reason)

    def test_policy_incident_too_young(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 10
        )
        self.assertFalse(decision.allowed)
        self.assertIn("minimum threshold", decision.reason)

    def test_policy_cooldown_active(self):
        now = time.time()
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=now - 200,
            last_action_timestamp=now - 50
        )
        self.assertFalse(decision.allowed)
        self.assertIn("Cooldown active", decision.reason)

    def test_policy_hourly_action_limit(self):
        now = time.time()
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=now - 200,
            hourly_action_count=3
        )
        self.assertFalse(decision.allowed)
        self.assertIn("Hourly action limit reached", decision.reason)

    def test_policy_high_risk_allowed(self):
        decision = self.policy.evaluate(
            incident_id="inc-1", namespace="demo", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 200
        )
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.action, HealingAction.RESTART_POD)


class TestK8sExecutor(unittest.TestCase):
    """Test Kubernetes executor for pod restart action."""

    @patch("kubernetes.client.CoreV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_restart_pod_success(self, mock_k8s_config, mock_core_v1):
        mock_v1_inst = MagicMock()
        mock_core_v1.return_value = mock_v1_inst

        executor = K8sExecutor()
        res = executor.restart_pod("demo", "memory-growth-xyz")

        self.assertTrue(res)
        mock_v1_inst.delete_namespaced_pod.assert_called_once_with(
            name="memory-growth-xyz",
            namespace="demo",
            grace_period_seconds=5,
        )

    @patch("kubernetes.client.CoreV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_restart_pod_not_found(self, mock_k8s_config, mock_core_v1):
        mock_v1_inst = MagicMock()
        mock_core_v1.return_value = mock_v1_inst
        mock_v1_inst.delete_namespaced_pod.side_effect = Exception("Not Found")

        executor = K8sExecutor()
        res = executor.restart_pod("demo", "nonexistent-pod")

        self.assertFalse(res)


class TestHealingVerifier(unittest.TestCase):
    """Test verifier logic after remediation."""

    def test_verification_success(self):
        verifier = HealingVerifier()
        res = verifier.verify_recovery(
            namespace="demo",
            pod="app-1",
            initial_risk_score=85,
            latest_risk_score=20,
            latest_risk_level="LOW",
            pod_running_and_ready=True,
        )

        self.assertTrue(res.recovered)
        self.assertEqual(res.status, "SUCCEEDED")
        self.assertEqual(res.final_risk_score, 20)

    def test_verification_failure_still_high(self):
        verifier = HealingVerifier()
        res = verifier.verify_recovery(
            namespace="demo",
            pod="app-1",
            initial_risk_score=85,
            latest_risk_score=90,
            latest_risk_level="HIGH",
            pod_running_and_ready=True,
        )

        self.assertFalse(res.recovered)
        self.assertEqual(res.status, "FAILED")
        self.assertEqual(res.final_risk_score, 90)


class TestHealingEngine(unittest.TestCase):
    """Test overall HealingEngine coordination."""

    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp()
        self.incident_store = IncidentStore(db_path=self.db_path)
        self.config = KubeGuardConfig(
            healing_enabled=True,
            healing_dry_run=True,
            healing_require_high_risk=True,
            healing_min_incident_age_seconds=0,
            healing_cooldown_seconds=300,
            healing_max_actions_per_hour=3,
        )
        self.k8s = MagicMock()
        self.verifier = MagicMock()
        self.engine = HealingEngine(
            config=self.config,
            executor=self.k8s,
            verifier=self.verifier,
        )

    def tearDown(self):
        os.close(self.db_fd)
        os.unlink(self.db_path)

    def test_process_incident_dry_run(self):
        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-dryrun-1",
                namespace="demo",
                pod="app-1",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=85,
                recommendation="Restart pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="demo",
            pod="app-1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["action"], "restart")
        self.assertTrue(record["dry_run"])
        self.assertEqual(record["status"], "DRY_RUN")
        self.k8s.restart_pod.assert_not_called()

    def test_process_incident_active_healing(self):
        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self.config.healing_dry_run = False
        self.k8s.restart_pod.return_value = True

        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-active-1",
                namespace="demo",
                pod="app-1",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=85,
                recommendation="Restart pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="demo",
            pod="app-1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "SUCCEEDED")
        self.k8s.restart_pod.assert_called_once_with(namespace="demo", pod_name="app-1")


class TestActionSelector(unittest.TestCase):
    """Test safe ActionSelector layer."""

    def test_select_pod_restart_default(self):
        from healing.policy import ActionSelector
        selector = ActionSelector()
        action = selector.select_action(
            risk_level="HIGH",
            pod="app-1",
            workload="app",
            allowed_actions=["restart", "rollout_restart", "pod_evict"],
        )
        self.assertEqual(action, HealingAction.RESTART_POD)

    def test_select_rollout_restart(self):
        from healing.policy import ActionSelector
        selector = ActionSelector()
        action = selector.select_action(
            risk_level="HIGH",
            pod="",
            workload="api-deployment",
            target_kind="Deployment",
            allowed_actions=["restart", "rollout_restart", "pod_evict"],
        )
        self.assertEqual(action, HealingAction.ROLLOUT_RESTART)

    def test_select_pod_evict(self):
        from healing.policy import ActionSelector
        selector = ActionSelector()
        action = selector.select_action(
            risk_level="HIGH",
            pod="worker-1",
            workload="",
            preferred_action="pod_evict",
            allowed_actions=["restart", "rollout_restart", "pod_evict"],
        )
        self.assertEqual(action, HealingAction.POD_EVICT)

    def test_action_not_in_allowlist_fallback(self):
        from healing.policy import ActionSelector
        selector = ActionSelector()
        action = selector.select_action(
            risk_level="HIGH",
            pod="app-1",
            allowed_actions=["restart"],
            preferred_action="pod_evict",
        )
        self.assertEqual(action, HealingAction.RESTART_POD)


class TestMultiActionExecutor(unittest.TestCase):
    """Test Rollout Restart and Pod Eviction in K8sExecutor."""

    @patch("kubernetes.client.AppsV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_rollout_restart_success(self, mock_k8s_config, mock_apps_v1):
        mock_apps_inst = MagicMock()
        mock_apps_v1.return_value = mock_apps_inst

        executor = K8sExecutor()
        res = executor.rollout_restart_deployment("demo", "api-deployment")

        self.assertTrue(res.success)
        mock_apps_inst.patch_namespaced_deployment.assert_called_once()
        args, kwargs = mock_apps_inst.patch_namespaced_deployment.call_args
        self.assertEqual(kwargs.get("name"), "api-deployment")
        self.assertEqual(kwargs.get("namespace"), "demo")

    @patch("kubernetes.client.AppsV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_rollout_restart_not_found(self, mock_k8s_config, mock_apps_v1):
        mock_apps_inst = MagicMock()
        mock_apps_v1.return_value = mock_apps_inst
        mock_apps_inst.patch_namespaced_deployment.side_effect = Exception("Deployment not found")

        executor = K8sExecutor()
        res = executor.rollout_restart_deployment("demo", "nonexistent-deployment")

        self.assertFalse(res.success)

    @patch("kubernetes.client.CoreV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_pod_eviction_success(self, mock_k8s_config, mock_core_v1):
        mock_v1_inst = MagicMock()
        mock_core_v1.return_value = mock_v1_inst

        executor = K8sExecutor()
        res = executor.evict_pod("demo", "worker-1")

        self.assertTrue(res.success)
        mock_v1_inst.create_namespaced_pod_eviction.assert_called_once()

    @patch("kubernetes.client.CoreV1Api")
    @patch("kubernetes.config.load_incluster_config")
    def test_pod_eviction_pdb_blocked(self, mock_k8s_config, mock_core_v1):
        from kubernetes.client.exceptions import ApiException
        mock_v1_inst = MagicMock()
        mock_core_v1.return_value = mock_v1_inst
        # Simulate PDB 429 Too Many Requests
        mock_v1_inst.create_namespaced_pod_eviction.side_effect = ApiException(status=429, reason="Cannot evict pod due to PDB")

        executor = K8sExecutor()
        res = executor.evict_pod("demo", "worker-1")

        self.assertFalse(res.success)
        self.assertTrue(res.metadata.get("pdb_blocked"))


class TestActionVerifier(unittest.TestCase):
    """Test action-aware verification in HealingVerifier."""

    def test_verify_rollout_restart_success(self):
        verifier = HealingVerifier()
        res = verifier.verify_rollout_restart(
            namespace="demo",
            deployment="api-deployment",
            initial_risk_score=85,
            latest_risk_score=20,
            latest_risk_level="LOW",
            deployment_ready=True,
        )
        self.assertTrue(res.recovered)
        self.assertEqual(res.status, "SUCCEEDED")

    def test_verify_rollout_restart_failure(self):
        verifier = HealingVerifier()
        res = verifier.verify_rollout_restart(
            namespace="demo",
            deployment="api-deployment",
            initial_risk_score=85,
            latest_risk_score=80,
            latest_risk_level="HIGH",
            deployment_ready=False,
        )
        self.assertFalse(res.recovered)
        self.assertEqual(res.status, "FAILED")

    def test_verify_pod_eviction_success(self):
        verifier = HealingVerifier()
        res = verifier.verify_pod_eviction(
            namespace="demo",
            pod="worker-1",
            initial_risk_score=85,
            latest_risk_score=15,
            latest_risk_level="LOW",
            pod_running_and_ready=True,
        )
        self.assertTrue(res.recovered)
        self.assertEqual(res.status, "SUCCEEDED")


if __name__ == "__main__":
    unittest.main()

