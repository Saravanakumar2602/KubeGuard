"""Fleet Desired State vs Actual State Reconciliation and Drift Detection Engine."""

from __future__ import annotations

import time
import logging
from typing import Dict, Any, List
from storage.database import DatabaseBackend
from fleet.model_distribution import ModelRolloutManager, ClusterModelStatus
from fleet.policy_governance import PolicyGovernanceManager, ClusterPolicyStatus
from metrics import kubeguard_fleet_drift_total

logger = logging.getLogger("kubeguard-fleet-reconciler")


class FleetReconciler:
    """Engine that reconciles Fleet Hub desired states with Cluster Agent actual states."""

    def __init__(
        self,
        backend: DatabaseBackend,
        model_manager: ModelRolloutManager,
        policy_manager: PolicyGovernanceManager,
    ) -> None:
        self.backend = backend
        self.model_manager = model_manager
        self.policy_manager = policy_manager

    def reconcile_fleet_state(self, offline_timeout_seconds: float = 60.0) -> Dict[str, Any]:
        """Perform reconciliation sweep across model rollouts and policy rollouts."""
        now = time.time()
        summary = {
            "timestamp": now,
            "model_reconciled": 0,
            "model_drift_count": 0,
            "policy_reconciled": 0,
            "policy_drift_count": 0,
            "offline_clusters": 0,
        }

        # 1. Identify offline clusters
        offline_clusters = set()
        cluster_rows = self.backend.fetchall("SELECT cluster_id, last_seen, status FROM fleet_clusters")
        for crow in cluster_rows:
            cid = crow["cluster_id"]
            last_seen = float(crow["last_seen"]) if crow.get("last_seen") else 0.0
            if (now - last_seen) > offline_timeout_seconds or crow.get("status") == "OFFLINE":
                offline_clusters.add(cid)

        summary["offline_clusters"] = len(offline_clusters)

        # 2. Reconcile Model States
        model_states = self.backend.fetchall("SELECT * FROM fleet_model_cluster_state")
        for ms in model_states:
            summary["model_reconciled"] += 1
            cid = ms["cluster_id"]
            rid = ms["rollout_id"]
            desired_ver = ms["desired_model_version"]
            actual_ver = ms.get("actual_model_version")
            curr_status = ms["status"]

            if cid in offline_clusters and curr_status != ClusterModelStatus.PENDING_OFFLINE:
                self.model_manager.update_cluster_state(
                    rollout_id=rid,
                    cluster_id=cid,
                    desired_version=desired_ver,
                    actual_version=actual_ver,
                    status=ClusterModelStatus.PENDING_OFFLINE,
                    validation_reason="Cluster is currently offline; reconciliation pending return",
                )
            elif cid not in offline_clusters:
                # Check for state drift if actual version != desired version
                if actual_ver is not None and actual_ver != desired_ver and curr_status not in {ClusterModelStatus.REJECTED, ClusterModelStatus.FAILED, ClusterModelStatus.ROLLED_BACK}:
                    self.model_manager.update_cluster_state(
                        rollout_id=rid,
                        cluster_id=cid,
                        desired_version=desired_ver,
                        actual_version=actual_ver,
                        status=ClusterModelStatus.DRIFT,
                        validation_reason=f"Model version drift detected: desired v{desired_ver}, actual v{actual_ver}",
                    )
                    summary["model_drift_count"] += 1
                    kubeguard_fleet_drift_total.labels(type="model").inc()
                elif actual_ver == desired_ver and curr_status in {ClusterModelStatus.DISTRIBUTING, ClusterModelStatus.RECEIVED, ClusterModelStatus.VALIDATED, ClusterModelStatus.DRIFT}:
                    # Agent converged to desired state
                    self.model_manager.update_cluster_state(
                        rollout_id=rid,
                        cluster_id=cid,
                        desired_version=desired_ver,
                        actual_version=actual_ver,
                        status=ClusterModelStatus.ACTIVE,
                        validation_reason="Desired state in sync",
                    )

        # 3. Reconcile Policy States
        policy_states = self.backend.fetchall("SELECT * FROM fleet_policy_cluster_state")
        for ps in policy_states:
            summary["policy_reconciled"] += 1
            cid = ps["cluster_id"]
            rid = ps["rollout_id"]
            pid = ps["policy_id"]
            desired_ver = ps["desired_version"]
            actual_ver = ps.get("actual_version")
            curr_status = ps["status"]

            if cid in offline_clusters and curr_status != ClusterPolicyStatus.PENDING_OFFLINE:
                self.policy_manager.update_cluster_policy_state(
                    rollout_id=rid,
                    cluster_id=cid,
                    policy_id=pid,
                    desired_version=desired_ver,
                    actual_version=actual_ver,
                    status=ClusterPolicyStatus.PENDING_OFFLINE,
                    validation_reason="Cluster is currently offline; policy sync pending return",
                )
            elif cid not in offline_clusters:
                if actual_ver is not None and actual_ver != desired_ver and curr_status not in {ClusterPolicyStatus.REJECTED, ClusterPolicyStatus.FAILED, ClusterPolicyStatus.ROLLED_BACK}:
                    self.policy_manager.update_cluster_policy_state(
                        rollout_id=rid,
                        cluster_id=cid,
                        policy_id=pid,
                        desired_version=desired_ver,
                        actual_version=actual_ver,
                        status=ClusterPolicyStatus.POLICY_DRIFT,
                        validation_reason=f"Policy version drift detected: desired v{desired_ver}, actual v{actual_ver}",
                    )
                    summary["policy_drift_count"] += 1
                    kubeguard_fleet_drift_total.labels(type="policy").inc()
                elif actual_ver == desired_ver and curr_status in {ClusterPolicyStatus.RECEIVED, ClusterPolicyStatus.VALIDATED, ClusterPolicyStatus.POLICY_DRIFT}:
                    self.policy_manager.update_cluster_policy_state(
                        rollout_id=rid,
                        cluster_id=cid,
                        policy_id=pid,
                        desired_version=desired_ver,
                        actual_version=actual_ver,
                        status=ClusterPolicyStatus.ACTIVE,
                        validation_reason="Desired policy state in sync",
                    )

        logger.info(
            f"Fleet Reconciliation Completed: Model Reconciled: {summary['model_reconciled']} (Drift: {summary['model_drift_count']}), "
            f"Policy Reconciled: {summary['policy_reconciled']} (Drift: {summary['policy_drift_count']}), Offline Clusters: {summary['offline_clusters']}"
        )
        return summary
