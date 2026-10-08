"""Fleet Declarative Policy Governance Manager."""

from __future__ import annotations

import time
import json
import uuid
import hashlib
import logging
from typing import Dict, Any, List, Optional, Tuple
from storage.database import DatabaseBackend
from fleet.audit import GovernanceAuditLogger
from metrics import (
    kubeguard_fleet_policy_distributions_total,
    kubeguard_fleet_policy_validation_failures_total,
    kubeguard_fleet_policy_rollouts_total,
    kubeguard_fleet_policy_rollbacks_total,
)

logger = logging.getLogger("kubeguard-fleet-policy-gov")


class PolicyStatus:
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    APPROVED = "APPROVED"
    CANARY = "CANARY"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    ROLLED_BACK = "ROLLED_BACK"
    SUPERSEDED = "SUPERSEDED"


class ClusterPolicyStatus:
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    CANARY = "CANARY"
    ACTIVE = "ACTIVE"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"
    SUPERSEDED = "SUPERSEDED"
    PENDING_OFFLINE = "PENDING_OFFLINE"
    POLICY_DRIFT = "POLICY_DRIFT"


ALLOWED_HEALING_ACTIONS = {"restart", "rollout_restart", "evict", "webhook"}


def compute_canonical_policy_checksum(policy_dict: Dict[str, Any]) -> str:
    """Calculate SHA-256 over canonical JSON representation with sorted keys."""
    canonical_bytes = json.dumps(policy_dict, sort_keys=True).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()


class PolicyGovernanceManager:
    """Manages versioning, validation, rollout, and rollback of declarative fleet policies."""

    def __init__(self, backend: DatabaseBackend, audit_logger: GovernanceAuditLogger) -> None:
        self.backend = backend
        self.audit = audit_logger

    @staticmethod
    def validate_policy_schema(policy_dict: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        """Strictly validate schema, field types, bounds, and forbidden actions."""
        if not isinstance(policy_dict, dict):
            return False, "Policy payload must be a JSON object"

        schema_version = policy_dict.get("schema_version", 1)
        if schema_version != 1:
            return False, f"Unsupported policy schema_version '{schema_version}'. Only schema_version: 1 is supported."

        # Validate healing section if present
        if "healing" in policy_dict:
            healing = policy_dict["healing"]
            if not isinstance(healing, dict):
                return False, "'healing' block must be a JSON object"

            if "cooldown" in healing:
                val = healing["cooldown"]
                if not isinstance(val, (int, float)) or val < 0:
                    return False, f"Invalid healing.cooldown '{val}'. Must be a non-negative number."

            if "maxActionsPerHour" in healing:
                val = healing["maxActionsPerHour"]
                if not isinstance(val, int) or val < 0:
                    return False, f"Invalid healing.maxActionsPerHour '{val}'. Must be a non-negative integer."

            if "allowedActions" in healing:
                actions = healing["allowedActions"]
                if not isinstance(actions, list):
                    return False, "healing.allowedActions must be a list of action strings."
                for act in actions:
                    if not isinstance(act, str) or act.lower() not in ALLOWED_HEALING_ACTIONS:
                        return False, f"Prohibited or invalid healing action '{act}'. Allowed actions: {sorted(list(ALLOWED_HEALING_ACTIONS))}"

        # Validate ml section if present
        if "ml" in policy_dict:
            ml = policy_dict["ml"]
            if not isinstance(ml, dict):
                return False, "'ml' block must be a JSON object"
            if "retraining" in ml and isinstance(ml["retraining"], dict):
                if "enabled" in ml["retraining"] and not isinstance(ml["retraining"]["enabled"], bool):
                    return False, "ml.retraining.enabled must be a boolean"
            if "autoPromotion" in ml and not isinstance(ml["autoPromotion"], bool):
                return False, "ml.autoPromotion must be a boolean"

        return True, None

    @staticmethod
    def validate_local_safety(policy_dict: Dict[str, Any], local_config: Any) -> Tuple[bool, Optional[str]]:
        """Validate proposed policy against local cluster immutable safety bounds."""
        if "healing" in policy_dict:
            healing = policy_dict["healing"]
            # Check prohibited actions against local allowed actions
            if "allowedActions" in healing and hasattr(local_config, "healing_allowed_actions"):
                local_allowed = set(local_config.healing_allowed_actions)
                for act in healing["allowedActions"]:
                    if act.lower() not in local_allowed:
                        return False, f"Local cluster safety policy rejects action '{act}' (not in local allowedActions: {sorted(list(local_allowed))})"

            # Check maxActionsPerHour limit
            if "maxActionsPerHour" in healing and hasattr(local_config, "healing_max_actions_per_hour"):
                if healing["maxActionsPerHour"] > local_config.healing_max_actions_per_hour:
                    return False, f"Policy maxActionsPerHour ({healing['maxActionsPerHour']}) exceeds local hard safety limit ({local_config.healing_max_actions_per_hour})"

        return True, None

    def create_policy(self, policy_id: str, policy_dict: Dict[str, Any], created_by: str) -> Dict[str, Any]:
        """Create and store a new version of a policy."""
        is_valid, reason = self.validate_policy_schema(policy_dict)
        if not is_valid:
            kubeguard_fleet_policy_validation_failures_total.inc()
            self.audit.log_event(
                entity_type="POLICY",
                entity_id=policy_id,
                version=0,
                action="POLICY_REJECTED",
                actor=created_by,
                result="REJECTED",
                reason=reason,
            )
            raise ValueError(f"Policy validation failed: {reason}")

        # Determine next version number for policy_id
        res = self.backend.fetchone(
            "SELECT MAX(version) as max_ver FROM fleet_policy_versions WHERE policy_id = ?", (policy_id,)
        )
        current_max = res["max_ver"] if (res and res.get("max_ver") is not None) else 0
        new_version = current_max + 1

        checksum = compute_canonical_policy_checksum(policy_dict)
        now = time.time()
        policy_json = json.dumps(policy_dict, sort_keys=True)

        self.backend.execute(
            """
            INSERT INTO fleet_policy_versions (
                policy_id, version, checksum, schema_version, policy_json,
                status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                policy_id,
                new_version,
                checksum,
                policy_dict.get("schema_version", 1),
                policy_json,
                PolicyStatus.VALIDATED,
                created_by,
                now,
                now,
            ),
        )

        self.audit.log_event(
            entity_type="POLICY",
            entity_id=policy_id,
            version=new_version,
            action="POLICY_CREATED",
            actor=created_by,
            result="SUCCESS",
            details={"checksum": checksum},
        )
        return self.get_policy(policy_id, new_version)

    def diff_policy(self, policy_id: str, version1: int, version2: int) -> Dict[str, Any]:
        """Compare two policy versions and produce a dictionary diff."""
        p1 = self.get_policy(policy_id, version1)
        p2 = self.get_policy(policy_id, version2)
        if not p1 or not p2:
            raise ValueError(f"One or both policy versions ({version1}, {version2}) for '{policy_id}' not found")

        dict1 = p1["policy"]
        dict2 = p2["policy"]

        changes = {}
        all_keys = set(dict1.keys()) | set(dict2.keys())
        for k in all_keys:
            if k not in dict1:
                changes[k] = {"added": dict2[k]}
            elif k not in dict2:
                changes[k] = {"removed": dict1[k]}
            elif dict1[k] != dict2[k]:
                changes[k] = {"old": dict1[k], "new": dict2[k]}

        return {
            "policy_id": policy_id,
            "version1": version1,
            "version2": version2,
            "has_changes": len(changes) > 0,
            "diff": changes,
        }

    def create_policy_rollout(
        self,
        policy_id: str,
        version: int,
        strategy: str,
        target_clusters: List[str],
        created_by: str = "admin",
        auto_approve: bool = False,
    ) -> Dict[str, Any]:

        """Create a rollout for a policy version."""
        p = self.get_policy(policy_id, version)
        if not p:
            raise ValueError(f"Policy '{policy_id}' version {version} does not exist")

        rollout_id = f"rollout-p-{uuid.uuid4().hex[:8]}"
        now = time.time()
        approval_status = "APPROVED" if auto_approve else "PENDING"
        status = "CANARY" if strategy == "CANARY" else "ROLLING_OUT" if auto_approve else "CREATED"

        self.backend.execute(
            """
            INSERT INTO fleet_policy_rollouts (
                rollout_id, policy_id, version, strategy, status,
                target_clusters_json, approval_status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rollout_id,
                policy_id,
                version,
                strategy,
                status,
                json.dumps(target_clusters),
                approval_status,
                created_by,
                now,
                now,
            ),
        )

        for cid in target_clusters:
            self.backend.execute(
                """
                INSERT INTO fleet_policy_cluster_state (
                    rollout_id, cluster_id, policy_id, desired_version, status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(rollout_id, cluster_id) DO UPDATE SET
                    desired_version = excluded.desired_version,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (rollout_id, cid, policy_id, version, ClusterPolicyStatus.RECEIVED, now),
            )

        kubeguard_fleet_policy_rollouts_total.labels(strategy=strategy, status=status).inc()
        self.audit.log_event(
            entity_type="POLICY",
            entity_id=policy_id,
            version=version,
            action="POLICY_APPROVED" if auto_approve else "POLICY_CREATED",
            actor=created_by,
            result="SUCCESS",
            details={"rollout_id": rollout_id, "strategy": strategy, "target_clusters": target_clusters},
        )
        return self.get_policy_rollout(rollout_id)

    def approve_policy_rollout(self, rollout_id: str, actor: str) -> Dict[str, Any]:
        """Approve a policy rollout."""
        r = self.get_policy_rollout(rollout_id)
        if not r:
            raise ValueError(f"Policy rollout '{rollout_id}' not found")

        now = time.time()
        self.backend.execute(
            """
            UPDATE fleet_policy_rollouts
            SET approval_status = 'APPROVED', status = 'ROLLING_OUT', updated_at = ?
            WHERE rollout_id = ?
            """,
            (now, rollout_id),
        )

        self.audit.log_event(
            entity_type="POLICY",
            entity_id=r["policy_id"],
            version=r["version"],
            action="POLICY_APPROVED",
            actor=actor,
            result="SUCCESS",
        )
        return self.get_policy_rollout(rollout_id)

    def update_cluster_policy_state(
        self,
        rollout_id: str,
        cluster_id: str,
        policy_id: str,
        desired_version: int,
        actual_version: Optional[int],
        status: str,
        validation_reason: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Update cluster-specific policy rollout state."""
        now = time.time()
        details_json = json.dumps(details) if details else None

        self.backend.execute(
            """
            INSERT INTO fleet_policy_cluster_state (
                rollout_id, cluster_id, policy_id, desired_version, actual_version,
                status, validation_reason, updated_at, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(rollout_id, cluster_id) DO UPDATE SET
                desired_version = excluded.desired_version,
                actual_version = excluded.actual_version,
                status = excluded.status,
                validation_reason = excluded.validation_reason,
                updated_at = excluded.updated_at,
                details_json = excluded.details_json
            """,
            (
                rollout_id,
                cluster_id,
                policy_id,
                desired_version,
                actual_version,
                status,
                validation_reason,
                now,
                details_json,
            ),
        )

        if status in {ClusterPolicyStatus.REJECTED, ClusterPolicyStatus.FAILED}:
            kubeguard_fleet_policy_validation_failures_total.inc()

    def rollback_policy(self, policy_id: str, cluster_id: str, target_version: int, actor: str) -> Dict[str, Any]:
        """Perform a cluster-specific rollback to a target policy version."""
        p = self.get_policy(policy_id, target_version)
        if not p:
            raise ValueError(f"Target policy '{policy_id}' version {target_version} not found for rollback")

        rollback_rollout_id = f"rollout-prb-{uuid.uuid4().hex[:8]}"
        now = time.time()

        self.backend.execute(
            """
            INSERT INTO fleet_policy_rollouts (
                rollout_id, policy_id, version, strategy, status,
                target_clusters_json, approval_status, created_by, created_at, updated_at
            ) VALUES (?, ?, ?, 'SINGLE_CLUSTER', 'ROLLED_BACK', ?, 'APPROVED', ?, ?, ?)
            """,
            (
                rollback_rollout_id,
                policy_id,
                target_version,
                json.dumps([cluster_id]),
                actor,
                now,
                now,
            ),
        )

        self.update_cluster_policy_state(
            rollout_id=rollback_rollout_id,
            cluster_id=cluster_id,
            policy_id=policy_id,
            desired_version=target_version,
            actual_version=target_version,
            status=ClusterPolicyStatus.ROLLED_BACK,
            validation_reason="Explicit policy rollback requested",
        )

        kubeguard_fleet_policy_rollbacks_total.inc()
        self.audit.log_event(
            entity_type="POLICY",
            entity_id=policy_id,
            version=target_version,
            action="POLICY_ROLLED_BACK",
            actor=actor,
            target_cluster=cluster_id,
            result="SUCCESS",
        )
        return self.get_policy_rollout(rollback_rollout_id)

    def get_policy(self, policy_id: str, version: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if version is not None:
            sql = "SELECT * FROM fleet_policy_versions WHERE policy_id = ? AND version = ?"
            row = self.backend.fetchone(sql, (policy_id, version))
        else:
            sql = "SELECT * FROM fleet_policy_versions WHERE policy_id = ? ORDER BY version DESC LIMIT 1"
            row = self.backend.fetchone(sql, (policy_id,))

        if not row:
            return None
        r = dict(row)
        if r.get("policy_json"):
            try:
                r["policy"] = json.loads(r["policy_json"])
            except Exception:
                r["policy"] = {}
        return r

    def list_policies(self, policy_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if policy_id:
            sql = "SELECT * FROM fleet_policy_versions WHERE policy_id = ? ORDER BY version DESC"
            rows = self.backend.fetchall(sql, (policy_id,))
        else:
            sql = "SELECT * FROM fleet_policy_versions ORDER BY policy_id ASC, version DESC"
            rows = self.backend.fetchall(sql)

        results = []
        for r in rows:
            rd = dict(r)
            if rd.get("policy_json"):
                try:
                    rd["policy"] = json.loads(rd["policy_json"])
                except Exception:
                    rd["policy"] = {}
            results.append(rd)
        return results

    def get_policy_rollout(self, rollout_id: str) -> Optional[Dict[str, Any]]:
        row = self.backend.fetchone("SELECT * FROM fleet_policy_rollouts WHERE rollout_id = ?", (rollout_id,))
        if not row:
            return None
        r = dict(row)
        if r.get("target_clusters_json"):
            try:
                r["target_clusters"] = json.loads(r["target_clusters_json"])
            except Exception:
                r["target_clusters"] = []
        return r

    def get_cluster_policy_states(self, rollout_id: Optional[str] = None, cluster_id: Optional[str] = None) -> List[Dict[str, Any]]:
        conditions = []
        params = []
        if rollout_id:
            conditions.append("rollout_id = ?")
            params.append(rollout_id)
        if cluster_id:
            conditions.append("cluster_id = ?")
            params.append(cluster_id)

        where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        sql = f"SELECT * FROM fleet_policy_cluster_state{where_clause} ORDER BY updated_at DESC"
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
