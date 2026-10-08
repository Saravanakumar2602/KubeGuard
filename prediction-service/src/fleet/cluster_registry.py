"""Cluster Registry for managing multi-cluster KubeGuard fleet identities and heartbeats."""

from __future__ import annotations

import json
import time
import logging
from typing import List, Optional, Dict, Any

from storage.database import DatabaseBackend
from fleet.protocol import (
    ClusterStatus,
    ClusterRegistrationRequest,
    ClusterRecord,
    HeartbeatPayload,
)

logger = logging.getLogger("kubeguard-fleet-registry")


class ClusterRegistry:
    """Centralized repository for registered Kubernetes cluster agents and heartbeat statuses."""

    def __init__(self, backend: DatabaseBackend, offline_timeout_seconds: float = 60.0) -> None:
        self.backend = backend
        self.offline_timeout_seconds = offline_timeout_seconds

    def register_cluster(self, req: ClusterRegistrationRequest) -> ClusterRecord:
        """Register or update a cluster agent in the fleet database."""
        now = time.time()
        caps_str = json.dumps(req.capabilities)

        sql_upsert = """
        INSERT INTO fleet_clusters (
            cluster_id, cluster_name, region, environment, kubernetes_version,
            kubeguard_version, status, last_seen, registered_at, agent_version, capabilities_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (cluster_id) DO UPDATE SET
            cluster_name = EXCLUDED.cluster_name,
            region = EXCLUDED.region,
            environment = EXCLUDED.environment,
            kubernetes_version = EXCLUDED.kubernetes_version,
            kubeguard_version = EXCLUDED.kubeguard_version,
            status = EXCLUDED.status,
            last_seen = EXCLUDED.last_seen,
            agent_version = EXCLUDED.agent_version,
            capabilities_json = EXCLUDED.capabilities_json;
        """
        self.backend.execute(
            sql_upsert,
            (
                req.cluster_id,
                req.cluster_name,
                req.region,
                req.environment,
                req.kubernetes_version,
                req.kubeguard_version,
                ClusterStatus.ONLINE.value,
                now,
                now,
                req.kubeguard_version,
                caps_str,
            ),
        )

        logger.info(f"Registered cluster '{req.cluster_id}' ({req.cluster_name}, region={req.region}, env={req.environment})")
        return self.get_cluster(req.cluster_id)  # type: ignore

    def record_heartbeat(self, payload: HeartbeatPayload) -> ClusterStatus:
        """Record an incoming cluster heartbeat and update last_seen timestamp."""
        now = payload.timestamp or time.time()
        details_str = json.dumps(payload.details)

        # Insert heartbeat record
        sql_hb = """
        INSERT INTO fleet_heartbeats (cluster_id, timestamp, agent_version, kubernetes_version, health_status, sync_sequence, details_json)
        VALUES (?, ?, ?, ?, ?, ?, ?);
        """
        self.backend.execute(
            sql_hb,
            (
                payload.cluster_id,
                now,
                payload.agent_version,
                payload.kubernetes_version,
                payload.health_status,
                payload.sync_sequence,
                details_str,
            ),
        )

        # Update cluster status to ONLINE
        sql_update = "UPDATE fleet_clusters SET status = ?, last_seen = ? WHERE cluster_id = ?;"
        self.backend.execute(sql_update, (ClusterStatus.ONLINE.value, now, payload.cluster_id))
        return ClusterStatus.ONLINE

    def update_cluster_statuses(self) -> Dict[str, int]:
        """Evaluate offline timeouts across registered clusters and update status flags."""
        now = time.time()
        offline_ts = now - self.offline_timeout_seconds
        degraded_ts = now - (self.offline_timeout_seconds / 2.0)

        clusters = self.list_clusters()
        counts = {"ONLINE": 0, "DEGRADED": 0, "OFFLINE": 0}

        for c in clusters:
            if c.status == ClusterStatus.DISABLED.value:
                continue

            new_status = c.status
            if c.last_seen < offline_ts:
                new_status = ClusterStatus.OFFLINE.value
            elif c.last_seen < degraded_ts:
                new_status = ClusterStatus.DEGRADED.value
            else:
                new_status = ClusterStatus.ONLINE.value

            if new_status != c.status:
                self.backend.execute("UPDATE fleet_clusters SET status = ? WHERE cluster_id = ?;", (new_status, c.cluster_id))

            counts[new_status] = counts.get(new_status, 0) + 1

        return counts

    def get_cluster(self, cluster_id: str) -> Optional[ClusterRecord]:
        """Retrieve a registered cluster by cluster_id."""
        row = self.backend.fetchone("SELECT * FROM fleet_clusters WHERE cluster_id = ?;", (cluster_id,))
        if not row:
            return None

        caps = []
        if row.get("capabilities_json"):
            try:
                caps = json.loads(row["capabilities_json"])
            except Exception:
                caps = []

        return ClusterRecord(
            cluster_id=row["cluster_id"],
            cluster_name=row["cluster_name"],
            region=row["region"],
            environment=row["environment"],
            kubernetes_version=row.get("kubernetes_version", "v1.28.0"),
            kubeguard_version=row.get("kubeguard_version", "0.1.6"),
            status=row["status"],
            last_seen=float(row["last_seen"]),
            registered_at=float(row.get("registered_at", row["last_seen"])),
            agent_version=row.get("agent_version", "0.1.6"),
            capabilities=caps,
        )

    def list_clusters(self, region: Optional[str] = None, status: Optional[str] = None) -> List[ClusterRecord]:
        """List registered fleet clusters with optional region/status filtering."""
        query = "SELECT * FROM fleet_clusters WHERE 1=1"
        params = []
        if region:
            query += " AND region = ?"
            params.append(region)
        if status:
            query += " AND status = ?"
            params.append(status)
        query += " ORDER BY cluster_id ASC"

        rows = self.backend.fetchall(query, tuple(params))
        result = []
        for r in rows:
            caps = []
            if r.get("capabilities_json"):
                try:
                    caps = json.loads(r["capabilities_json"])
                except Exception:
                    caps = []
            result.append(
                ClusterRecord(
                    cluster_id=r["cluster_id"],
                    cluster_name=r["cluster_name"],
                    region=r["region"],
                    environment=r["environment"],
                    kubernetes_version=r.get("kubernetes_version", "v1.28.0"),
                    kubeguard_version=r.get("kubeguard_version", "0.1.6"),
                    status=r["status"],
                    last_seen=float(r["last_seen"]),
                    registered_at=float(r.get("registered_at", r["last_seen"])),
                    agent_version=r.get("agent_version", "0.1.6"),
                    capabilities=caps,
                )
            )
        return result
