"""Synchronization Engine for fleet telemetry ingestion, incident aggregation, and idempotency."""

from __future__ import annotations

import json
import time
import logging
from typing import List, Dict, Any, Tuple, Optional

from storage.database import DatabaseBackend
from fleet.protocol import SyncBatchPayload, SyncAckResponse

logger = logging.getLogger("kubeguard-fleet-sync")


class FleetSyncEngine:
    """Ingestion engine handling cluster sync batches, sequence ACK checkpoints, and event deduplication."""

    def __init__(self, backend: DatabaseBackend) -> None:
        self.backend = backend

    def get_last_ack_sequence(self, cluster_id: str) -> int:
        """Get the last acknowledged sync sequence number for a cluster."""
        row = self.backend.fetchone("SELECT last_acknowledged_sequence FROM fleet_sync_state WHERE cluster_id = ?;", (cluster_id,))
        if row and row.get("last_acknowledged_sequence") is not None:
            return int(row["last_acknowledged_sequence"])
        return 0

    def ingest_sync_batch(self, batch: SyncBatchPayload) -> SyncAckResponse:
        """Process an incoming telemetry & incident sync batch idempotently."""
        c_id = batch.cluster_id
        seq = batch.batch_sequence
        now = time.time()

        last_ack = self.get_last_ack_sequence(c_id)
        if seq <= last_ack and seq > 0:
            logger.debug(f"Sync batch seq={seq} for cluster '{c_id}' already acknowledged (last_ack={last_ack}). Returning ACK.")
            return SyncAckResponse(cluster_id=c_id, acknowledged_sequence=last_ack, status="ALREADY_ACKNOWLEDGED")

        # Ingest incidents idempotently
        for inc in batch.incidents:
            self._upsert_fleet_incident(c_id, inc)

        # Ingest telemetry samples
        for tel in batch.telemetry:
            self._insert_fleet_telemetry(c_id, tel)

        # Update sync checkpoint
        sql_checkpoint = """
        INSERT INTO fleet_sync_state (cluster_id, last_received_sequence, last_acknowledged_sequence, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT (cluster_id) DO UPDATE SET
            last_received_sequence = EXCLUDED.last_received_sequence,
            last_acknowledged_sequence = EXCLUDED.last_acknowledged_sequence,
            updated_at = EXCLUDED.updated_at;
        """
        self.backend.execute(sql_checkpoint, (c_id, seq, seq, now))

        logger.info(f"Successfully processed fleet sync batch seq={seq} for cluster '{c_id}' ({len(batch.incidents)} incidents, {len(batch.telemetry)} telemetry).")
        return SyncAckResponse(cluster_id=c_id, acknowledged_sequence=seq, status="SUCCESS")

    def _upsert_fleet_incident(self, cluster_id: str, inc: Dict[str, Any]) -> None:
        """Upsert a fleet incident using unique key (cluster_id, local_incident_id)."""
        local_id = inc.get("local_incident_id") or inc.get("incident_id")
        if not local_id:
            return

        ns = inc.get("namespace", "default")
        wl = inc.get("workload") or inc.get("pod", "unknown")
        rl = inc.get("risk_level", "LOW")
        rs = int(inc.get("risk_score", 0))
        fs = float(inc.get("first_seen") or inc.get("created_at") or time.time())
        ls = float(inc.get("last_seen") or inc.get("updated_at") or time.time())
        st = inc.get("status", "ACTIVE")
        dt_str = json.dumps(inc.get("details", {}))

        sql_upsert = """
        INSERT INTO fleet_incidents (
            cluster_id, local_incident_id, namespace, workload, risk_level,
            risk_score, first_seen, last_seen, status, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (cluster_id, local_incident_id) DO UPDATE SET
            risk_level = EXCLUDED.risk_level,
            risk_score = EXCLUDED.risk_score,
            last_seen = EXCLUDED.last_seen,
            status = EXCLUDED.status,
            details_json = EXCLUDED.details_json;
        """
        self.backend.execute(sql_upsert, (cluster_id, local_id, ns, wl, rl, rs, fs, ls, st, dt_str))

    def _insert_fleet_telemetry(self, cluster_id: str, tel: Dict[str, Any]) -> None:
        """Insert a telemetry summary point for a cluster."""
        ts = float(tel.get("timestamp", time.time()))
        cpu = float(tel.get("cpu_health", 100.0))
        mem = float(tel.get("memory_health", 100.0))
        rc = int(tel.get("restart_count", 0))
        ac = int(tel.get("anomaly_count", 0))
        ic = int(tel.get("incident_count", 0))
        rdist_str = json.dumps(tel.get("risk_distribution", {}))
        dt_str = json.dumps(tel.get("details", {}))

        sql_tel = """
        INSERT INTO fleet_telemetry (
            cluster_id, timestamp, cpu_health, memory_health, restart_count,
            anomaly_count, incident_count, risk_distribution_json, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        self.backend.execute(sql_tel, (cluster_id, ts, cpu, mem, rc, ac, ic, rdist_str, dt_str))

    def list_fleet_incidents(
        self,
        cluster_id: Optional[str] = None,
        risk_level: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """Retrieve aggregated fleet incidents with filtering and pagination."""
        query = "SELECT * FROM fleet_incidents WHERE 1=1"
        params = []
        if cluster_id:
            query += " AND cluster_id = ?"
            params.append(cluster_id)
        if risk_level:
            query += " AND risk_level = ?"
            params.append(risk_level)
        query += " ORDER BY last_seen DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        rows = self.backend.fetchall(query, tuple(params))
        results = []
        for r in rows:
            dt = {}
            if r.get("details_json"):
                try:
                    dt = json.loads(r["details_json"])
                except Exception:
                    dt = {}
            results.append({
                "cluster_id": r["cluster_id"],
                "local_incident_id": r["local_incident_id"],
                "global_incident_id": f"{r['cluster_id']}:{r['local_incident_id']}",
                "namespace": r["namespace"],
                "workload": r["workload"],
                "risk_level": r["risk_level"],
                "risk_score": r["risk_score"],
                "first_seen": r["first_seen"],
                "last_seen": r["last_seen"],
                "status": r["status"],
                "details": dt,
            })
        return results

    def get_fleet_health_summary(self) -> Dict[str, Any]:
        """Compute aggregated fleet health overview."""
        row_c = self.backend.fetchone("SELECT COUNT(*) as total FROM fleet_clusters;")
        total_clusters = row_c["total"] if row_c else 0

        row_on = self.backend.fetchone("SELECT COUNT(*) as cnt FROM fleet_clusters WHERE status = 'ONLINE';")
        online_clusters = row_on["cnt"] if row_on else 0

        row_deg = self.backend.fetchone("SELECT COUNT(*) as cnt FROM fleet_clusters WHERE status = 'DEGRADED';")
        degraded_clusters = row_deg["cnt"] if row_deg else 0

        row_off = self.backend.fetchone("SELECT COUNT(*) as cnt FROM fleet_clusters WHERE status = 'OFFLINE';")
        offline_clusters = row_off["cnt"] if row_off else 0

        row_inc = self.backend.fetchone("SELECT COUNT(*) as total FROM fleet_incidents WHERE status = 'ACTIVE';")
        active_incidents = row_inc["total"] if row_inc else 0

        row_hr = self.backend.fetchone("SELECT COUNT(*) as total FROM fleet_incidents WHERE status = 'ACTIVE' AND risk_level = 'HIGH';")
        high_risk_incidents = row_hr["total"] if row_hr else 0

        return {
            "total_clusters": total_clusters,
            "online_clusters": online_clusters,
            "degraded_clusters": degraded_clusters,
            "offline_clusters": offline_clusters,
            "active_incidents": active_incidents,
            "high_risk_incidents": high_risk_incidents,
        }
