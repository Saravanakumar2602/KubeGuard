"""Fleet Model Distribution and Progressive Rollout Manager."""

from __future__ import annotations

import time
import json
import uuid
import logging
from typing import Dict, Any, List, Optional, Tuple
from storage.database import DatabaseBackend
from fleet.audit import GovernanceAuditLogger
from metrics import (
    kubeguard_fleet_model_distributions_total,
    kubeguard_fleet_model_distribution_failures_total,
    kubeguard_fleet_model_validation_total,
    kubeguard_fleet_model_rollouts_total,
    kubeguard_fleet_model_rollbacks_total,
)

logger = logging.getLogger("kubeguard-fleet-model-dist")


class ModelRolloutStrategy:
    SINGLE_CLUSTER = "SINGLE_CLUSTER"
    CANARY = "CANARY"
    PROGRESSIVE = "PROGRESSIVE"
    ALL_CLUSTERS = "ALL_CLUSTERS"


class ModelRolloutStatus:
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    CANARY = "CANARY"
    ROLLING_OUT = "ROLLING_OUT"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class ClusterModelStatus:
    AVAILABLE = "AVAILABLE"
    DISTRIBUTING = "DISTRIBUTING"
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    SHADOW = "SHADOW"
    CANARY = "CANARY"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"
    SUPERSEDED = "SUPERSEDED"
    PENDING_OFFLINE = "PENDING_OFFLINE"
    DRIFT = "DRIFT"


class ModelRolloutManager:
    """Manages fleet-wide model distribution, progressive rollout, promotion and rollback."""

    def __init__(self, backend: DatabaseBackend, audit_logger: GovernanceAuditLogger) -> None:
        self.backend = backend
        self.audit = audit_logger

    def create_rollout(
        self,
        model_version: int,
        strategy: str,
        target_clusters: List[str],
        created_by: str,
        rollout_percentage: int = 100,
        auto_approve: bool = False,
    ) -> Dict[str, Any]:
        """Create a new fleet model rollout."""
        valid_strategies = {
            ModelRolloutStrategy.SINGLE_CLUSTER,
            ModelRolloutStrategy.CANARY,
            ModelRolloutStrategy.PROGRESSIVE,
            ModelRolloutStrategy.ALL_CLUSTERS,
        }
        if strategy not in valid_strategies:
            raise ValueError(f"Invalid strategy '{strategy}'. Must be one of {sorted(list(valid_strategies))}")

        # Check if model_version exists in model_versions table
        model_row = self.backend.fetchone("SELECT * FROM model_versions WHERE model_version = ?", (model_version,))
        if not model_row:
            raise ValueError(f"Model version {model_version} does not exist in model registry")

        rollout_id = f"rollout-m-{uuid.uuid4().hex[:8]}"
        now = time.time()
        approval_status = "APPROVED" if auto_approve else "PENDING"
        initial_status = ModelRolloutStatus.CREATED

        target_json = json.dumps(target_clusters)

        sql = """
        INSERT INTO fleet_model_rollouts (
            rollout_id, model_version, strategy, status, target_clusters_json,
            rollout_percentage, stage, approval_status, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
        """
        self.backend.execute(
            sql,
            (
                rollout_id,
                model_version,
                strategy,
                initial_status,
                target_json,
                rollout_percentage,
                approval_status,
                created_by,
                now,
                now,
            ),
        )

        # Initialize cluster state entries
        for cid in target_clusters:
            self.backend.execute(
                """
                INSERT INTO fleet_model_cluster_state (
                    rollout_id, cluster_id, desired_model_version, status, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(rollout_id, cluster_id) DO UPDATE SET
                    desired_model_version = excluded.desired_model_version,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (rollout_id, cid, model_version, ClusterModelStatus.AVAILABLE, now),
            )

        kubeguard_fleet_model_rollouts_total.labels(strategy=strategy, status=initial_status).inc()
        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollout_id,
            version=model_version,
            action="MODEL_DISTRIBUTION_STARTED",
            actor=created_by,
            result="SUCCESS",
            details={"strategy": strategy, "target_clusters": target_clusters, "approval": approval_status},
        )

        return self.get_rollout(rollout_id)

    def approve_rollout(self, rollout_id: str, actor: str) -> Dict[str, Any]:
        """Approve a pending rollout for distribution/activation."""
        rollout = self.get_rollout(rollout_id)
        if not rollout:
            raise ValueError(f"Rollout '{rollout_id}' not found")

        if rollout["approval_status"] == "APPROVED":
            return rollout

        now = time.time()
        new_status = ModelRolloutStatus.CANARY if rollout["strategy"] == ModelRolloutStrategy.CANARY else ModelRolloutStatus.ROLLING_OUT

        self.backend.execute(
            """
            UPDATE fleet_model_rollouts
            SET approval_status = 'APPROVED', status = ?, updated_at = ?
            WHERE rollout_id = ?
            """,
            (new_status, now, rollout_id),
        )

        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollout_id,
            version=rollout["model_version"],
            action="MODEL_ROLLOUT_APPROVED",
            actor=actor,
            result="SUCCESS",
        )
        return self.get_rollout(rollout_id)

    def pause_rollout(self, rollout_id: str, actor: str) -> Dict[str, Any]:
        """Pause an ongoing rollout."""
        rollout = self.get_rollout(rollout_id)
        if not rollout:
            raise ValueError(f"Rollout '{rollout_id}' not found")

        now = time.time()
        self.backend.execute(
            "UPDATE fleet_model_rollouts SET status = ?, updated_at = ? WHERE rollout_id = ?",
            (ModelRolloutStatus.PAUSED, now, rollout_id),
        )
        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollout_id,
            version=rollout["model_version"],
            action="MODEL_ROLLOUT_PAUSED",
            actor=actor,
            result="SUCCESS",
        )
        return self.get_rollout(rollout_id)

    def resume_rollout(self, rollout_id: str, actor: str) -> Dict[str, Any]:
        """Resume a paused rollout."""
        rollout = self.get_rollout(rollout_id)
        if not rollout:
            raise ValueError(f"Rollout '{rollout_id}' not found")

        if rollout["status"] != ModelRolloutStatus.PAUSED:
            raise ValueError(f"Cannot resume rollout '{rollout_id}' in state '{rollout['status']}'")

        now = time.time()
        new_status = ModelRolloutStatus.ROLLING_OUT
        self.backend.execute(
            "UPDATE fleet_model_rollouts SET status = ?, updated_at = ? WHERE rollout_id = ?",
            (new_status, now, rollout_id),
        )
        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollout_id,
            version=rollout["model_version"],
            action="MODEL_ROLLOUT_RESUMED",
            actor=actor,
            result="SUCCESS",
        )
        return self.get_rollout(rollout_id)

    def cancel_rollout(self, rollout_id: str, actor: str) -> Dict[str, Any]:
        """Cancel a rollout. Already activated clusters remain on their version unless rolled back."""
        rollout = self.get_rollout(rollout_id)
        if not rollout:
            raise ValueError(f"Rollout '{rollout_id}' not found")

        now = time.time()
        self.backend.execute(
            "UPDATE fleet_model_rollouts SET status = ?, updated_at = ? WHERE rollout_id = ?",
            (ModelRolloutStatus.CANCELLED, now, rollout_id),
        )
        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollout_id,
            version=rollout["model_version"],
            action="MODEL_ROLLOUT_CANCELLED",
            actor=actor,
            result="SUCCESS",
        )
        return self.get_rollout(rollout_id)

    def update_cluster_state(
        self,
        rollout_id: str,
        cluster_id: str,
        desired_version: int,
        actual_version: Optional[int],
        status: str,
        validation_reason: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Update cluster-specific rollout state reported by agent or reconciler."""
        now = time.time()
        details_json = json.dumps(details) if details else None

        sql = """
        INSERT INTO fleet_model_cluster_state (
            rollout_id, cluster_id, desired_model_version, actual_model_version,
            status, validation_reason, updated_at, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(rollout_id, cluster_id) DO UPDATE SET
            desired_model_version = excluded.desired_model_version,
            actual_model_version = excluded.actual_model_version,
            status = excluded.status,
            validation_reason = excluded.validation_reason,
            updated_at = excluded.updated_at,
            details_json = excluded.details_json
        """
        self.backend.execute(
            sql,
            (
                rollout_id,
                cluster_id,
                desired_version,
                actual_version,
                status,
                validation_reason,
                now,
                details_json,
            ),
        )

        if status in {ClusterModelStatus.REJECTED, ClusterModelStatus.FAILED}:
            kubeguard_fleet_model_validation_total.labels(result="FAIL").inc()
            kubeguard_fleet_model_distribution_failures_total.inc()
        elif status in {ClusterModelStatus.VALIDATED, ClusterModelStatus.ACTIVE}:
            kubeguard_fleet_model_validation_total.labels(result="PASS").inc()

    def rollback_model(self, cluster_id: str, target_version: int, actor: str) -> Dict[str, Any]:
        """Perform a cluster-specific rollback to a target model version."""
        # Verify target_version exists in model_versions
        target_model = self.backend.fetchone("SELECT * FROM model_versions WHERE model_version = ?", (target_version,))
        if not target_model:
            raise ValueError(f"Rollback target model version {target_version} not found in model registry")

        # Verify artifact available
        art = self.backend.fetchone("SELECT * FROM model_artifacts WHERE model_version = ?", (target_version,))
        if not art:
            raise ValueError(f"Rollback target model version {target_version} artifact data unavailable. Rollback aborted safely.")

        rollback_rollout_id = f"rollout-rb-{uuid.uuid4().hex[:8]}"
        now = time.time()

        # Create explicit rollback rollout record
        self.backend.execute(
            """
            INSERT INTO fleet_model_rollouts (
                rollout_id, model_version, strategy, status, target_clusters_json,
                rollout_percentage, stage, approval_status, created_by, created_at, updated_at
            ) VALUES (?, ?, 'SINGLE_CLUSTER', ?, ?, 100, 1, 'APPROVED', ?, ?, ?)
            """,
            (
                rollback_rollout_id,
                target_version,
                ModelRolloutStatus.ROLLED_BACK,
                json.dumps([cluster_id]),
                actor,
                now,
                now,
            ),
        )

        self.update_cluster_state(
            rollout_id=rollback_rollout_id,
            cluster_id=cluster_id,
            desired_version=target_version,
            actual_version=target_version,
            status=ClusterModelStatus.ROLLED_BACK,
            validation_reason="Explicit rollback requested",
        )

        kubeguard_fleet_model_rollbacks_total.inc()
        self.audit.log_event(
            entity_type="MODEL",
            entity_id=rollback_rollout_id,
            version=target_version,
            action="MODEL_ROLLED_BACK",
            actor=actor,
            target_cluster=cluster_id,
            result="SUCCESS",
        )
        return self.get_rollout(rollback_rollout_id)

    def get_rollout(self, rollout_id: str) -> Optional[Dict[str, Any]]:
        row = self.backend.fetchone("SELECT * FROM fleet_model_rollouts WHERE rollout_id = ?", (rollout_id,))
        if not row:
            return None
        r = dict(row)
        if r.get("target_clusters_json"):
            try:
                r["target_clusters"] = json.loads(r["target_clusters_json"])
            except Exception:
                r["target_clusters"] = []
        return r

    def list_rollouts(self) -> List[Dict[str, Any]]:
        rows = self.backend.fetchall("SELECT * FROM fleet_model_rollouts ORDER BY created_at DESC")
        results = []
        for r in rows:
            r_dict = dict(r)
            if r_dict.get("target_clusters_json"):
                try:
                    r_dict["target_clusters"] = json.loads(r_dict["target_clusters_json"])
                except Exception:
                    r_dict["target_clusters"] = []
            results.append(r_dict)
        return results

    def get_cluster_states(self, rollout_id: Optional[str] = None, cluster_id: Optional[str] = None) -> List[Dict[str, Any]]:
        conditions = []
        params = []
        if rollout_id:
            conditions.append("rollout_id = ?")
            params.append(rollout_id)
        if cluster_id:
            conditions.append("cluster_id = ?")
            params.append(cluster_id)

        where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        sql = f"SELECT * FROM fleet_model_cluster_state{where_clause} ORDER BY updated_at DESC"
        rows = self.backend.fetchall(sql, tuple(params))
        results = []
        for r in rows:
            rd = dict(r)
            if rd.get("details_json"):
                try:
                    rd["details"] = json.loads(rd["details_json"])
                except Exception:
                    rd["details"] = {}
            results.append(rd)
        return results
