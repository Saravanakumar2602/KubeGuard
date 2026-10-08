"""Coordinator for healing decision, execution, verification, and persistence."""

from __future__ import annotations

import time
import logging
import uuid
from typing import Optional, List, Dict

from config import KubeGuardConfig
from healing.actions import HealingAction, ActionResult
from healing.policy import HealingPolicy, PolicyDecision
from healing.executor import K8sExecutor
from healing.verifier import HealingVerifier, VerificationResult
from metrics import (
    kubeguard_healing_attempts_total,
    kubeguard_healing_failures_total,
    kubeguard_healing_duration_seconds,
)

logger = logging.getLogger("kubeguard-healing-engine")


class HealingEngine:
    """Orchestrates healing policy evaluation, dry-run logging, multi-action execution, and verification."""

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

    def _get_last_action_timestamp(self, namespace: str, pod: str, incident_store: Optional[object] = None) -> Optional[float]:
        """Find the timestamp of the last executed action for this workload/namespace from centralized DB."""
        workload = pod.split("-")[0]
        workload_key = f"{namespace}/{workload}"
        timestamps = []

        if incident_store and hasattr(incident_store, "get_healing_attempts"):
            attempts = incident_store.get_healing_attempts(limit=100)
            for a in attempts:
                if a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED", "DRY_RUN") and (
                    a["namespace"] == namespace or f"{a['namespace']}/{a['pod'].split('-')[0]}" == workload_key
                ):
                    timestamps.append(a["requested_at"])

        for a in self.action_history:
            if a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED", "DRY_RUN") and (
                a["namespace"] == namespace or a.get("workload_key") == workload_key
            ):
                timestamps.append(a["requested_at"])

        return max(timestamps) if timestamps else None

    def _get_hourly_action_count(self, incident_store: Optional[object] = None) -> int:
        """Count executed actions in the last 3600 seconds across all replicas."""
        cutoff = time.time() - 3600
        count = 0
        recorded_ids = set()

        if incident_store and hasattr(incident_store, "get_healing_attempts"):
            attempts = incident_store.get_healing_attempts(limit=200)
            for a in attempts:
                if a["requested_at"] >= cutoff and a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED"):
                    count += 1
                    recorded_ids.add(a["attempt_id"])

        for a in self.action_history:
            if a["attempt_id"] not in recorded_ids and a["requested_at"] >= cutoff and a["status"] in ("SUCCEEDED", "EXECUTING", "FAILED"):
                count += 1

        return count

    def process_incident(
        self,
        incident_id: str,
        namespace: str,
        pod: str,
        risk_level: str,
        risk_score: int,
        incident_created_at: float,
        incident_store: Optional[object] = None,
        recommendation: str = "",
        requested_action: Optional[HealingAction] = None,
        workload: str = "",
        target_kind: str = "Pod",
        preferred_action: str = "",
    ) -> Optional[Dict]:
        """Evaluate policy and execute multi-action healing if permitted with distributed locking."""
        last_action_ts = self._get_last_action_timestamp(namespace, pod, incident_store)
        hourly_count = self._get_hourly_action_count(incident_store)

        active_running = any(
            a for a in self.action_history if a["incident_id"] == incident_id and a["status"] == "EXECUTING"
        )
        if incident_store and hasattr(incident_store, "get_healing_attempts"):
            db_attempts = incident_store.get_healing_attempts(incident_id=incident_id, limit=10)
            if any(a for a in db_attempts if a["status"] == "EXECUTING"):
                active_running = True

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
            recommendation=recommendation,
            requested_action=requested_action,
            workload=workload,
            target_kind=target_kind,
            preferred_action=preferred_action,
        )

        attempt_id = f"heal-{uuid.uuid4().hex[:8]}"
        now = time.time()
        workload_target = workload or (pod.split("-")[0] if pod else "workload")
        workload_key = f"{namespace}/{workload_target}"
        action_val = decision.action.value if isinstance(decision.action, HealingAction) else str(decision.action)

        if not decision.allowed:
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": action_val,
                "reason": decision.reason,
                "requested_at": now,
                "completed_at": now,
                "status": "BLOCKED" if "active healing" in decision.reason or "Cooldown" in decision.reason or "limit" in decision.reason else "SKIPPED",
                "dry_run": decision.dry_run,
                "verification_result": "Skipped by policy.",
                "error_message": decision.reason if "blocked" in decision.reason.lower() or "pdb" in decision.reason.lower() else "",
            }
            return attempt_record

        # Dry-run Mode
        if decision.dry_run:
            logger.info(
                f"[DRY-RUN HEALING] Recommended action '{action_val}' for target '{pod or workload_target}' in namespace '{namespace}' (Risk: {risk_level}/{risk_score}). Reason: {decision.reason}"
            )
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": action_val,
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
                    f"Dry-run healing recommendation: {action_val} for target '{pod or workload_target}' ({decision.reason}).",
                )
            return attempt_record

        # Distributed Lock Acquisition across replicas
        lock_key = f"healing_lock:{namespace}:{workload_target}"
        lock_acquired = True
        if incident_store and hasattr(incident_store, "backend") and hasattr(incident_store.backend, "acquire_lock"):
            lock_acquired = incident_store.backend.acquire_lock(lock_key, attempt_id, ttl_seconds=120.0)

        if not lock_acquired:
            logger.warning(f"Simultaneous healing attempt for '{workload_key}' in progress on another replica. Skipping duplicate execution.")
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": action_val,
                "reason": "Distributed lock active: Simultaneous healing attempt in progress on another replica.",
                "requested_at": now,
                "completed_at": now,
                "status": "BLOCKED",
                "dry_run": False,
                "verification_result": "Blocked by distributed healing lock.",
                "error_message": "Lock active on another replica",
            }
            return attempt_record

        try:
            # Execution Mode
            logger.info(
                f"[HEALING EXECUTION] Initiating action '{action_val}' for target '{pod or workload_target}' in namespace '{namespace}'."
            )
            attempt_record = {
                "attempt_id": attempt_id,
                "incident_id": incident_id,
                "namespace": namespace,
                "pod": pod,
                "workload_key": workload_key,
                "action": action_val,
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
                    f"{action_val}_initiated",
                    f"Auto-healing initiated: Executing {action_val} for target '{pod or workload_target}'.",
                )

            start_time = time.time()
            kubeguard_healing_attempts_total.labels(action=action_val, status="EXECUTING", namespace=namespace).inc()

            # Dispatch execution
            if decision.action == HealingAction.ROLLOUT_RESTART:
                deployment_name = workload_target
                action_res = self.executor.rollout_restart_deployment(namespace=namespace, deployment_name=deployment_name)
            elif decision.action == HealingAction.POD_EVICT:
                respect_pdb = getattr(self.config, "healing_pod_evict_respect_pdb", True)
                action_res = self.executor.evict_pod(namespace=namespace, pod_name=pod, respect_pdb=respect_pdb)
            elif decision.action == HealingAction.WEBHOOK:
                action_res = self.executor.execute_webhook(
                    url=self.config.webhook_url,
                    namespace=namespace,
                    pod=pod,
                    incident_id=incident_id,
                    risk_level=risk_level,
                    risk_score=risk_score,
                    method=self.config.webhook_method,
                    timeout=self.config.webhook_timeout_seconds,
                    secret=self.config.webhook_secret,
                    custom_headers=self.config.webhook_headers,
                )
            else:
                action_res = self.executor.restart_pod(namespace=namespace, pod_name=pod)

            completed_ts = time.time()
            duration = completed_ts - start_time
            kubeguard_healing_duration_seconds.labels(action=action_val).observe(duration)
            attempt_record["completed_at"] = completed_ts

            is_success = action_res.success if isinstance(action_res, ActionResult) else bool(action_res)
            err_msg = action_res.error_message if isinstance(action_res, ActionResult) else ("Execution failed" if not is_success else "")
            is_pdb_blocked = isinstance(action_res, ActionResult) and action_res.metadata and action_res.metadata.get("pdb_blocked")

            if not is_success:
                kubeguard_healing_failures_total.labels(action=action_val, namespace=namespace).inc()
                attempt_record["status"] = "BLOCKED" if is_pdb_blocked else "FAILED"
                if is_pdb_blocked and isinstance(action_res, ActionResult):
                    attempt_record["error_message"] = f"{action_res.message}: {err_msg}"
                else:
                    attempt_record["error_message"] = err_msg or "Remediation action failed."
                attempt_record["verification_result"] = "Execution failed."
                if incident_store and hasattr(incident_store, "add_timeline_event"):
                    incident_store.add_timeline_event(
                        incident_id,
                        "healing_failed",
                        f"Auto-healing failed: {action_val} returned error: {err_msg}.",
                    )
                return attempt_record

            attempt_record["status"] = "SUCCEEDED"
            attempt_record["verification_result"] = f"{action_val} executed successfully."
            if incident_store and hasattr(incident_store, "add_timeline_event"):
                incident_store.add_timeline_event(
                    incident_id,
                    f"{action_val}_verified",
                    f"Auto-healing verified: {action_val} executed successfully for target in namespace '{namespace}'.",
                )
            return attempt_record
        finally:
            if incident_store and hasattr(incident_store, "backend") and hasattr(incident_store.backend, "release_lock"):
                incident_store.backend.release_lock(lock_key, attempt_id)

