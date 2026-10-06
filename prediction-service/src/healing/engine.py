"""Coordinator for healing decision, execution, verification, and persistence."""

from __future__ import annotations

import time
import logging
import uuid
from typing import Optional, List, Dict

from config import KubeGuardConfig
from healing.actions import HealingAction
from healing.policy import HealingPolicy, PolicyDecision
from healing.executor import K8sExecutor
from healing.verifier import HealingVerifier, VerificationResult

logger = logging.getLogger("kubeguard-healing-engine")


class HealingEngine:
    """Orchestrates healing policy evaluation, dry-run logging, execution, and verification."""

    def __init__(
        self,
        config: KubeGuardConfig,
        executor: Optional[K8sExecutor] = None,
        verifier: Optional[HealingVerifier] = None,
    ) -> None:
        self.config = config
        self.policy = HealingPolicy(config)
        self.executor = executor or K8sExecutor()
        self.verifier = verifier or HealingVerifier()
        self.action_history: List[Dict] = []

    def _get_last_action_timestamp(self, namespace: str, pod: str) -> Optional[float]:
        """Find the timestamp of the last executed action for this workload/namespace."""
        workload_key = f"{namespace}/{pod.split('-')[0]}"
        timestamps = [
            a["requested_at"]
            for a in self.action_history
            if a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED")
            and (a["namespace"] == namespace or a.get("workload_key") == workload_key)
        ]
        return max(timestamps) if timestamps else None

    def _get_hourly_action_count(self) -> int:
        """Count executed actions in the last 3600 seconds."""
        cutoff = time.time() - 3600
        return sum(
            1
            for a in self.action_history
            if a["requested_at"] >= cutoff and a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED")
        )

    def process_incident(
        self,
        incident_id: str,
        namespace: str,
        pod: str,
        risk_level: str,
        risk_score: int,
        incident_created_at: float,
        incident_store: Optional[object] = None,
    ) -> Optional[Dict]:
        """Evaluate policy and execute healing if permitted."""
        last_action_ts = self._get_last_action_timestamp(namespace, pod)
        hourly_count = self._get_hourly_action_count()

        # Active attempt check
        active_running = any(
            a for a in self.action_history if a["incident_id"] == incident_id and a["status"] == "EXECUTING"
        )

        decision: PolicyDecision = self.policy.evaluate(
            incident_id=incident_id,
            namespace=namespace,
            pod=pod,
            risk_level=risk_level,
            risk_score=risk_score,
            incident_created_at=incident_created_at,
            last_action_timestamp=last_action_ts,
            hourly_action_count=hourly_count,
            active_attempt_running=active_running,
        )

        attempt_id = f"heal-{uuid.uuid4().hex[:8]}"
        now = time.time()
        workload_key = f"{namespace}/{pod.split('-')[0]}"

        if not decision.allowed:
            # Record skipped attempt
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": decision.action.value,
                "reason": decision.reason,
                "requested_at": now,
                "completed_at": now,
                "status": "SKIPPED",
                "dry_run": decision.dry_run,
                "verification_result": "Skipped by policy.",
                "error_message": "",
            }
            return attempt_record

        # Policy allowed
        if decision.dry_run:
            logger.info(
                f"[DRY-RUN HEALING] Recommended action '{decision.action.value}' for pod '{pod}' in namespace '{namespace}' (Risk: {risk_level}/{risk_score}). Reason: {decision.reason}"
            )
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": decision.action.value,
                "reason": f"[DRY-RUN] {decision.reason}",
                "requested_at": now,
                "completed_at": now,
                "status": "DRY_RUN",
                "dry_run": True,
                "verification_result": "Dry-run recommendation recorded. No cluster changes performed.",
                "error_message": "",
            }
            self.action_history.append(attempt_record)

            if incident_store and hasattr(incident_store, "add_timeline_event"):
                incident_store.add_timeline_event(
                    incident_id,
                    "healing_dry_run",
                    f"Dry-run healing recommendation: {decision.action.value} for pod '{pod}' ({decision.reason}).",
                )
            return attempt_record

        # Real Execution Mode (dry_run = False)
        logger.info(
            f"[HEALING EXECUTION] Initiating action '{decision.action.value}' for pod '{pod}' in namespace '{namespace}'."
        )
        attempt_record = {
            "attempt_id": attempt_id,
            "incident_id": incident_id,
            "namespace": namespace,
            "pod": pod,
            "workload_key": workload_key,
            "action": decision.action.value,
            "reason": decision.reason,
            "requested_at": now,
            "completed_at": None,
            "status": "EXECUTING",
            "dry_run": False,
            "verification_result": "Pending verification",
            "error_message": "",
        }
        self.action_history.append(attempt_record)

        if incident_store and hasattr(incident_store, "add_timeline_event"):
            incident_store.add_timeline_event(
                incident_id,
                "healing_initiated",
                f"Auto-healing initiated: Executing {decision.action.value} for pod '{pod}'.",
            )

        # Execute
        success = self.executor.restart_pod(namespace=namespace, pod_name=pod)
        completed_ts = time.time()
        attempt_record["completed_at"] = completed_ts

        if not success:
            attempt_record["status"] = "FAILED"
            attempt_record["error_message"] = "Kubernetes API pod deletion failed."
            attempt_record["verification_result"] = "Execution failed."
            if incident_store and hasattr(incident_store, "add_timeline_event"):
                incident_store.add_timeline_event(
                    incident_id,
                    "healing_failed",
                    f"Auto-healing failed: Pod restart command returned error.",
                )
            return attempt_record

        attempt_record["status"] = "SUCCEEDED"
        attempt_record["verification_result"] = "Pod restart command executed successfully."
        if incident_store and hasattr(incident_store, "add_timeline_event"):
            incident_store.add_timeline_event(
                incident_id,
                "healing_executed",
                f"Auto-healing executed: Replacement pod requested for '{pod}'.",
            )
        return attempt_record
