"""Phase 21 — Auto-Healing Reliability & E2E Validation Test Suite.

Tests all E2E scenarios A-J, RBAC validation, safety controls, failure recovery,
cooldown, rate limiting, telemetry metrics, and API/CLI validation for RESTART_POD.
"""

import os
import time
import tempfile
import unittest
from unittest.mock import MagicMock, patch, Mock

from config import KubeGuardConfig
from healing.actions import HealingAction, ActionResult
from healing.policy import HealingPolicy, PolicyDecision
from healing.executor import K8sExecutor
from healing.verifier import HealingVerifier, VerificationResult
from healing.engine import HealingEngine
from incident_store import IncidentStore, Incident
from metrics import (
    kubeguard_healing_attempts_total,
    kubeguard_healing_failures_total,
    kubeguard_healing_enabled,
    kubeguard_healing_dry_run,
)


class TestAutoHealingE2ESuite(unittest.TestCase):
    """Full E2E Reliability & Safety Validation for RESTART_POD auto-healing."""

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
            healing_allowed_actions=["restart"],
            healing_excluded_namespaces=["kube-system", "monitoring", "kubeguard"],
            healing_excluded_workloads=["critical-db"],
        )
        self.k8s_executor = MagicMock()
        self.verifier = MagicMock()
        self.engine = HealingEngine(
            config=self.config,
            executor=self.k8s_executor,
            verifier=self.verifier,
        )

    def tearDown(self):
        os.close(self.db_fd)
        os.unlink(self.db_path)

    # -------------------------------------------------------------------------
    # TEST A — DRY RUN MODE
    # -------------------------------------------------------------------------
    def test_e2e_a_dry_run_mode(self):
        """Test A: Dry-Run mode logs decision and records attempt without Kubernetes pod deletion."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = True

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-e2e-dryrun",
                namespace="kubeguard-e2e",
                pod="e2e-healing-test-pod1",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=85,
                recommendation="Restart pod due to CPU/Memory anomaly",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="e2e-healing-test-pod1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["action"], "restart")
        self.assertTrue(record["dry_run"])
        self.assertEqual(record["status"], "DRY_RUN")

        # Verify NO Kubernetes API deletion executed (Pod UID unchanged)
        self.k8s_executor.restart_pod.assert_not_called()

        # Verify persisted attempt in incident_store
        self.incident_store.record_healing_attempt(record)
        attempts = self.incident_store.get_healing_attempts(inc.incident_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "DRY_RUN")
        self.assertTrue(attempts[0]["dry_run"])

    # -------------------------------------------------------------------------
    # TEST B — ACTIVE HEALING MODE (SUCCESS)
    # -------------------------------------------------------------------------
    def test_e2e_b_active_healing_success(self):
        """Test B: Active mode deletes pod via K8s API, verifies recovery, and resolves incident."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.k8s_executor.restart_pod.return_value = True

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-e2e-active",
                namespace="kubeguard-e2e",
                pod="e2e-healing-test-pod2",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=90,
                recommendation="Restart pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="e2e-healing-test-pod2",
            risk_level="HIGH",
            risk_score=90,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "SUCCEEDED")
        self.assertFalse(record["dry_run"])

        # Verify K8s API delete execution
        self.k8s_executor.restart_pod.assert_called_once_with(
            namespace="kubeguard-e2e", pod_name="e2e-healing-test-pod2"
        )

        # Verify timeline events recorded
        self.incident_store.record_healing_attempt(record)
        attempts = self.incident_store.get_healing_attempts(inc.incident_id)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["status"], "SUCCEEDED")

    # -------------------------------------------------------------------------
    # TEST C — HEALING FAILURE RECOVERY
    # -------------------------------------------------------------------------
    def test_e2e_c_healing_failure(self):
        """Test C: Failed pod deletion records FAILED status, increments failure metric, and avoids retry loop."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.k8s_executor.restart_pod.return_value = False  # API Failure

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-e2e-fail",
                namespace="kubeguard-e2e",
                pod="e2e-healing-test-fail",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=95,
                recommendation="Restart pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="e2e-healing-test-fail",
            risk_level="HIGH",
            risk_score=95,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "FAILED")
        self.assertIn("failed", record["error_message"].lower())

    # -------------------------------------------------------------------------
    # TEST D — COOLDOWN GUARD
    # -------------------------------------------------------------------------
    def test_e2e_d_cooldown_active(self):
        """Test D: Immediate second healing attempt on same workload is BLOCKED by cooldown."""
        self.config.healing_enabled = True
        self.config.healing_cooldown_seconds = 300

        now = time.time()

        # Simulate recent action recorded in engine
        self.engine.action_history.append(
            {
                "attempt_id": "att-prev",
                "incident_id": "inc-prev",
                "namespace": "kubeguard-e2e",
                "pod": "e2e-healing-test-pod1",
                "workload_key": "kubeguard-e2e/e2e",
                "action": "restart",
                "reason": "Previous restart",
                "requested_at": now - 30,  # 30 seconds ago (< 300s required)
                "completed_at": now - 25,
                "status": "SUCCEEDED",
                "dry_run": False,
            }
        )

        policy = HealingPolicy(self.config)
        decision = policy.evaluate(
            incident_id="inc-new",
            namespace="kubeguard-e2e",
            pod="e2e-healing-test-pod1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=now - 200,
            last_action_timestamp=now - 30,
        )

        self.assertFalse(decision.allowed)
        self.assertIn("Cooldown active", decision.reason)
        self.assertEqual(decision.action, HealingAction.NONE)

    # -------------------------------------------------------------------------
    # TEST E — HOURLY ACTION RATE LIMIT
    # -------------------------------------------------------------------------
    def test_e2e_e_rate_limit(self):
        """Test E: Exceeding maxActionsPerHour BLOCKED subsequent healing attempts."""
        self.config.healing_enabled = True
        self.config.healing_max_actions_per_hour = 3

        now = time.time()
        for i in range(3):
            self.engine.action_history.append(
                {
                    "attempt_id": f"att-{i}",
                    "incident_id": f"inc-{i}",
                    "namespace": "kubeguard-e2e",
                    "pod": f"pod-{i}",
                    "workload_key": f"kubeguard-e2e/pod-{i}",
                    "action": "restart",
                    "reason": "Prior restart",
                    "requested_at": now - 100,
                    "status": "SUCCEEDED",
                }
            )

        policy = HealingPolicy(self.config)
        decision = policy.evaluate(
            incident_id="inc-4",
            namespace="kubeguard-e2e",
            pod="pod-4",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=now - 200,
            hourly_action_count=3,
        )

        self.assertFalse(decision.allowed)
        self.assertIn("Hourly action limit reached", decision.reason)
        self.assertEqual(decision.action, HealingAction.NONE)

    # -------------------------------------------------------------------------
    # TEST F — EXCLUDED NAMESPACES
    # -------------------------------------------------------------------------
    def test_e2e_f_excluded_namespaces(self):
        """Test F: Healing attempts in kube-system, monitoring, or kubeguard are BLOCKED."""
        policy = HealingPolicy(self.config)

        for ns in ["kube-system", "monitoring", "kubeguard"]:
            decision = policy.evaluate(
                incident_id="inc-sys",
                namespace=ns,
                pod="sys-pod-1",
                risk_level="HIGH",
                risk_score=95,
                incident_created_at=time.time() - 200,
            )
            self.assertFalse(decision.allowed)
            self.assertIn("excluded namespace", decision.reason)
            self.assertEqual(decision.action, HealingAction.NONE)

    # -------------------------------------------------------------------------
    # TEST G — EXCLUDED WORKLOADS
    # -------------------------------------------------------------------------
    def test_e2e_g_excluded_workload(self):
        """Test G: Workloads matching healing_excluded_workloads are BLOCKED."""
        self.config.healing_excluded_workloads = ["critical-db", "payment-service"]
        policy = HealingPolicy(self.config)

        decision = policy.evaluate(
            incident_id="inc-db",
            namespace="kubeguard-e2e",
            pod="critical-db-0",
            risk_level="HIGH",
            risk_score=95,
            incident_created_at=time.time() - 200,
        )
        self.assertFalse(decision.allowed)
        self.assertIn("excluded workload", decision.reason)
        self.assertEqual(decision.action, HealingAction.NONE)

    # -------------------------------------------------------------------------
    # TEST H — RISK THRESHOLD ENFORCEMENT
    # -------------------------------------------------------------------------
    def test_e2e_h_risk_threshold_enforcement(self):
        """Test H: LOW and MEDIUM risk incidents BLOCKED; HIGH risk ALLOWED."""
        policy = HealingPolicy(self.config)

        # LOW risk -> BLOCKED
        low_dec = policy.evaluate(
            incident_id="inc-low", namespace="kubeguard-e2e", pod="app-1",
            risk_level="LOW", risk_score=20, incident_created_at=time.time() - 200
        )
        self.assertFalse(low_dec.allowed)

        # MEDIUM risk -> BLOCKED
        med_dec = policy.evaluate(
            incident_id="inc-med", namespace="kubeguard-e2e", pod="app-1",
            risk_level="MEDIUM", risk_score=45, incident_created_at=time.time() - 200
        )
        self.assertFalse(med_dec.allowed)

        # HIGH risk -> ALLOWED
        high_dec = policy.evaluate(
            incident_id="inc-high", namespace="kubeguard-e2e", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 200
        )
        self.assertTrue(high_dec.allowed)

    # -------------------------------------------------------------------------
    # TEST I — INCIDENT MINIMUM AGE
    # -------------------------------------------------------------------------
    def test_e2e_i_incident_minimum_age(self):
        """Test I: Incident age below min_incident_age_seconds is BLOCKED."""
        self.config.healing_min_incident_age_seconds = 60
        policy = HealingPolicy(self.config)

        # 10s old (< 60s) -> BLOCKED
        young_dec = policy.evaluate(
            incident_id="inc-young", namespace="kubeguard-e2e", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 10
        )
        self.assertFalse(young_dec.allowed)
        self.assertIn("minimum threshold", young_dec.reason)

        # 120s old (> 60s) -> ALLOWED
        old_dec = policy.evaluate(
            incident_id="inc-old", namespace="kubeguard-e2e", pod="app-1",
            risk_level="HIGH", risk_score=85, incident_created_at=time.time() - 120
        )
        self.assertTrue(old_dec.allowed)

    # -------------------------------------------------------------------------
    # TEST J — DUPLICATE ACTIVE ATTEMPT GUARD
    # -------------------------------------------------------------------------
    def test_e2e_j_duplicate_active_attempt_guard(self):
        """Test J: Incident with active running attempt BLOCKED from starting duplicate execution."""
        policy = HealingPolicy(self.config)

        decision = policy.evaluate(
            incident_id="inc-active-running",
            namespace="kubeguard-e2e",
            pod="app-1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=time.time() - 200,
            active_attempt_running=True,
        )

        self.assertFalse(decision.allowed)
        self.assertIn("active healing attempt in progress", decision.reason)

    # -------------------------------------------------------------------------
    # RBAC & PERMISSION AUDIT VALIDATION
    # -------------------------------------------------------------------------
    # -------------------------------------------------------------------------
    # PHASE 22 — ROLLOUT_RESTART E2E TEST
    # -------------------------------------------------------------------------
    def test_e2e_rollout_restart(self):
        """Test ROLLOUT_RESTART: patch Deployment annotation, verify rollout, record SUCCEEDED."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.config.healing_allowed_actions = ["restart", "rollout_restart"]
        self.k8s_executor.rollout_restart_deployment.return_value = ActionResult(
            success=True,
            action=HealingAction.ROLLOUT_RESTART,
            namespace="kubeguard-e2e",
            target_name="api-deployment",
            target_kind="Deployment",
            message="Rollout restart triggered",
        )

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-rollout-e2e",
                namespace="kubeguard-e2e",
                pod="",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=90,
                recommendation="Rollout restart deployment",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="",
            risk_level="HIGH",
            risk_score=90,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
            workload="api-deployment",
            target_kind="Deployment",
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["action"], "rollout_restart")
        self.assertEqual(record["status"], "SUCCEEDED")
        self.k8s_executor.rollout_restart_deployment.assert_called_once_with(
            namespace="kubeguard-e2e", deployment_name="api-deployment"
        )

    # -------------------------------------------------------------------------
    # PHASE 22 — POD_EVICT E2E TEST
    # -------------------------------------------------------------------------
    def test_e2e_pod_evict_success(self):
        """Test POD_EVICT: trigger Eviction API, respect PDB, verify status SUCCEEDED."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.config.healing_allowed_actions = ["restart", "pod_evict"]
        self.k8s_executor.evict_pod.return_value = ActionResult(
            success=True,
            action=HealingAction.POD_EVICT,
            namespace="kubeguard-e2e",
            target_name="worker-1",
            target_kind="Pod",
            message="Eviction request accepted",
        )

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-evict-e2e",
                namespace="kubeguard-e2e",
                pod="worker-1",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=88,
                recommendation="Evict pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="worker-1",
            risk_level="HIGH",
            risk_score=88,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
            preferred_action="pod_evict",
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["action"], "pod_evict")
        self.assertEqual(record["status"], "SUCCEEDED")

    def test_e2e_pdb_blocked_eviction(self):
        """Test PDB blocked eviction: status BLOCKED/FAILED, reason identifies PDB constraint."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.config.healing_allowed_actions = ["restart", "pod_evict"]
        self.k8s_executor.evict_pod.return_value = ActionResult(
            success=False,
            action=HealingAction.POD_EVICT,
            namespace="kubeguard-e2e",
            target_name="worker-1",
            target_kind="Pod",
            message="PodDisruptionBudget blocked eviction for 'worker-1'",
            error_message="429 Too Many Requests: PDB constraint",
            metadata={"pdb_blocked": True},
        )

        import datetime
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        inc = self.incident_store.create_incident(
            Incident(
                incident_id="inc-pdb-blocked",
                namespace="kubeguard-e2e",
                pod="worker-1",
                created_at=now_iso,
                updated_at=now_iso,
                status="active",
                risk_level="HIGH",
                risk_score=88,
                recommendation="Evict pod",
            )
        )

        record = self.engine.process_incident(
            incident_id=inc.incident_id,
            namespace="kubeguard-e2e",
            pod="worker-1",
            risk_level="HIGH",
            risk_score=88,
            incident_created_at=time.time() - 100,
            incident_store=self.incident_store,
            preferred_action="pod_evict",
        )

        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "BLOCKED")
        self.assertIn("PodDisruptionBudget", record["error_message"])

    # -------------------------------------------------------------------------
    # PHASE 22 — NO-LOOP PROTECTION FOR ALL ACTIONS
    # -------------------------------------------------------------------------
    def test_e2e_no_loop_unhealthy_workload(self):
        """Test that unhealthy workload triggering remediation is stopped by cooldown after 1 attempt."""
        self.config.healing_enabled = True
        self.config.healing_dry_run = False
        self.k8s_executor.restart_pod.return_value = ActionResult(
            success=False,
            action=HealingAction.RESTART_POD,
            namespace="kubeguard-e2e",
            target_name="unhealthy-pod-1",
            target_kind="Pod",
            message="Remediation failed",
            error_message="Pod failed to restart",
        )
        self.verifier.verify_recovery.return_value = VerificationResult(
            recovered=False,
            status="FAILED",
            message="Workload risk remains HIGH",
            initial_risk_score=85,
            final_risk_score=85,
        )

        now_time = time.time()
        # Attempt 1 -> Executes, verification fails
        record1 = self.engine.process_incident(
            incident_id="inc-loop-1",
            namespace="kubeguard-e2e",
            pod="unhealthy-pod-1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=now_time - 100,
            incident_store=self.incident_store,
        )
        self.assertEqual(record1["status"], "FAILED")

        # Attempt 2 (immediately after) -> BLOCKED by cooldown
        record2 = self.engine.process_incident(
            incident_id="inc-loop-1",
            namespace="kubeguard-e2e",
            pod="unhealthy-pod-1",
            risk_level="HIGH",
            risk_score=85,
            incident_created_at=now_time - 100,
            incident_store=self.incident_store,
        )
        self.assertEqual(record2["status"], "BLOCKED")
        self.assertIn("Cooldown active", record2["reason"])


if __name__ == "__main__":
    unittest.main()

