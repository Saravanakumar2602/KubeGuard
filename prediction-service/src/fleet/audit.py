"""Fleet Governance Audit Trail Logger."""

from __future__ import annotations

import time
import json
import logging
from typing import Dict, Any, List, Optional
from storage.database import DatabaseBackend

logger = logging.getLogger("kubeguard-fleet-audit")


class GovernanceAuditLogger:
    """Records audit events for model distribution and policy governance operations."""

    def __init__(self, backend: DatabaseBackend) -> None:
        self.backend = backend

    def log_event(
        self,
        entity_type: str,
        entity_id: str,
        version: int,
        action: str,
        actor: str,
        result: str = "SUCCESS",
        target_cluster: Optional[str] = None,
        reason: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record an auditable governance event in database."""
        now = time.time()
        details_json = json.dumps(details) if details else None

        sql = """
        INSERT INTO fleet_governance_audit (
            entity_type, entity_id, version, action, actor,
            target_cluster, result, reason, timestamp, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        try:
            self.backend.execute(
                sql,
                (
                    entity_type,
                    entity_id,
                    version,
                    action,
                    actor,
                    target_cluster,
                    result,
                    reason,
                    now,
                    details_json,
                ),
            )
            logger.info(
                f"AUDIT [{entity_type} {entity_id}:v{version}] Action: {action} | Actor: {actor} | "
                f"Result: {result} | Target: {target_cluster or 'all'}"
            )
        except Exception as e:
            logger.error(f"Failed to record governance audit event: {e}")

    def get_audit_trail(
        self,
        entity_type: Optional[str] = None,
        entity_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        """Retrieve audit trail records filtered by entity."""
        conditions = []
        params = []
        if entity_type:
            conditions.append("entity_type = ?")
            params.append(entity_type)
        if entity_id:
            conditions.append("entity_id = ?")
            params.append(entity_id)

        where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""
        sql = f"SELECT * FROM fleet_governance_audit{where_clause} ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        rows = self.backend.fetchall(sql, tuple(params))
        results = []
        for r in rows:
            r_dict = dict(r)
            if r_dict.get("details_json"):
                try:
                    r_dict["details"] = json.loads(r_dict["details_json"])
                except Exception:
                    r_dict["details"] = {}
            results.append(r_dict)
        return results
