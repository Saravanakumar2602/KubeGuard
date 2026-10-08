"""SQLite-backed Incident Store for KubeGuard AI event correlation and history."""

from __future__ import annotations

import os
import sys
import time
import sqlite3
import logging
import threading
from contextlib import contextmanager
from typing import List, Optional, Tuple

logger = logging.getLogger("kubeguard-incident-store")

# Resolve paths to import Incident
current_dir = os.path.dirname(os.path.abspath(__file__))
if current_dir not in sys.path:
    sys.path.append(current_dir)

from incident import Incident, Signal, TimelineEvent, CorrelatedAlert


from storage.database import DatabaseBackend
from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager


class IncidentStore:
    """Repository layer for persistent storage of incidents, signals, timeline events, and alerts using DatabaseBackend."""

    def __init__(self, db_path: Optional[str] = None, backend: Optional[DatabaseBackend] = None) -> None:
        if backend:
            self.backend = backend
        elif db_path:
            self.backend = SQLiteBackend(db_path=db_path)
        else:
            path = os.environ.get("FEATURE_STORE_PATH", "/data/kubeguard.db")
            self.backend = SQLiteBackend(db_path=path)

        MigrationManager(self.backend).initialize_schema()

    @contextmanager
    def _connect(self):
        if hasattr(self.backend, "_connect"):
            with self.backend._connect() as conn:
                yield conn
        else:
            yield None

    def create_incident(self, incident: Incident) -> Incident:
        """Create and store a new Incident record with signals, timeline events, and alerts."""
        now = time.time()
        created_ts = now
        updated_ts = now

        self.backend.execute(
            """
            INSERT INTO incidents (
                incident_id, namespace, pod, created_at, updated_at,
                status, risk_level, risk_score, recommendation
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident.incident_id,
                incident.namespace,
                incident.pod,
                created_ts,
                updated_ts,
                incident.status,
                incident.risk_level,
                incident.risk_score,
                incident.recommendation,
            ),
        )
        self._save_incident_child_records(incident)
        logger.info(f"Created incident '{incident.incident_id}' for pod '{incident.pod}' in '{incident.namespace}'.")
        return incident

    def update_incident(self, incident: Incident) -> Incident:
        """Update an existing Incident record and refresh signals, timeline events, and alerts."""
        now = time.time()
        self.backend.execute(
            """
            UPDATE incidents SET
                updated_at = ?,
                status = ?,
                risk_level = ?,
                risk_score = ?,
                recommendation = ?
            WHERE incident_id = ?
            """,
            (
                now,
                incident.status,
                incident.risk_level,
                incident.risk_score,
                incident.recommendation,
                incident.incident_id,
            ),
        )
        # Re-sync child records
        self.backend.execute("DELETE FROM incident_signals WHERE incident_id = ?", (incident.incident_id,))
        self.backend.execute("DELETE FROM incident_events WHERE incident_id = ?", (incident.incident_id,))
        self.backend.execute("DELETE FROM incident_alerts WHERE incident_id = ?", (incident.incident_id,))
        self._save_incident_child_records(incident)
        return incident

    def _save_incident_child_records(self, incident: Incident) -> None:
        for s in incident.signals:
            self.backend.execute(
                """
                INSERT INTO incident_signals (incident_id, signal_name, severity, value, description, detected_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (incident.incident_id, s.signal_name, s.severity, s.value, s.description, s.detected_at),
            )
        for t in incident.timeline:
            self.backend.execute(
                """
                INSERT INTO incident_events (incident_id, timestamp, event_type, description, severity)
                VALUES (?, ?, ?, ?, ?)
                """,
                (incident.incident_id, t.timestamp, t.event_type, t.description, t.severity),
            )
        for a in incident.alerts:
            self.backend.execute(
                """
                INSERT INTO incident_alerts (incident_id, alert_name, severity, fired_at, resolved_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (incident.incident_id, a.alert_name, a.severity, a.fired_at, a.resolved_at),
            )

    def resolve_incident(self, incident_id: str) -> bool:
        """Transition an active incident status to 'resolved'."""
        now = time.time()
        rowCount = self.backend.execute(
            "UPDATE incidents SET status = 'resolved', updated_at = ? WHERE incident_id = ? AND status = 'active'",
            (now, incident_id),
        )
        return rowCount > 0

    def get_incident(self, incident_id: str) -> Optional[Incident]:
        """Fetch a single Incident by incident_id with full signals, timeline, and alerts."""
        row = self.backend.fetchone("SELECT * FROM incidents WHERE incident_id = ?", (incident_id,))
        if not row:
            return None
        return self._hydrate_incident(row)

    def get_active_incident_for_pod(self, namespace: str, pod: str) -> Optional[Incident]:
        """Fetch the currently active Incident for a (namespace, pod) pair if one exists."""
        row = self.backend.fetchone(
            """
            SELECT * FROM incidents
            WHERE namespace = ? AND pod = ? AND status = 'active'
            ORDER BY created_at DESC LIMIT 1
            """,
            (namespace, pod),
        )
        if not row:
            return None
        return self._hydrate_incident(row)

    def get_incidents(
        self,
        namespace: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 50,
    ) -> List[Incident]:
        """Query recent incidents with optional filtering by namespace and status."""
        query = "SELECT * FROM incidents WHERE 1=1"
        params = []

        if namespace:
            query += " AND namespace = ?"
            params.append(namespace)

        if status:
            query += " AND status = ?"
            params.append(status)

        query += " ORDER BY updated_at DESC LIMIT ?"
        params.append(limit)

        rows = self.backend.fetchall(query, tuple(params))
        incidents = []
        for row in rows:
            incidents.append(self._hydrate_incident(row))
        return incidents

    def _hydrate_incident(self, row: dict) -> Incident:
        inc_id = row["incident_id"]

        # Signals
        s_rows = self.backend.fetchall("SELECT * FROM incident_signals WHERE incident_id = ?", (inc_id,))
        signals = [
            Signal(
                signal_name=r["signal_name"],
                severity=r["severity"],
                value=r["value"] or "",
                description=r["description"] or "",
                detected_at=r["detected_at"],
            )
            for r in s_rows
        ]

        # Timeline
        t_rows = self.backend.fetchall("SELECT * FROM incident_events WHERE incident_id = ? ORDER BY id ASC", (inc_id,))
        timeline = [
            TimelineEvent(
                timestamp=r["timestamp"],
                event_type=r["event_type"],
                description=r["description"] or "",
                severity=r["severity"],
            )
            for r in t_rows
        ]

        # Alerts
        a_rows = self.backend.fetchall("SELECT * FROM incident_alerts WHERE incident_id = ?", (inc_id,))
        alerts = [
            CorrelatedAlert(
                alert_name=r["alert_name"],
                severity=r["severity"],
                fired_at=r["fired_at"],
                resolved_at=r["resolved_at"],
            )
            for r in a_rows
        ]

        c_at = row["created_at"]
        u_at = row["updated_at"]
        c_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(c_at)) if isinstance(c_at, (int, float)) else str(c_at)
        u_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(u_at)) if isinstance(u_at, (int, float)) else str(u_at)

        return Incident(
            incident_id=inc_id,
            namespace=row["namespace"],
            pod=row["pod"],
            created_at=c_str,
            updated_at=u_str,
            status=row["status"],
            risk_level=row["risk_level"],
            risk_score=row["risk_score"],
            recommendation=row["recommendation"],
            signals=signals,
            timeline=timeline,
            alerts=alerts,
        )

    def delete_old_resolved_incidents(self, retention_days: int = 30) -> int:
        """Purge resolved incidents older than retention window. Active incidents are retained."""
        cutoff = time.time() - (retention_days * 86400)
        deleted = self.backend.execute("DELETE FROM incidents WHERE status = 'resolved' AND updated_at < ?", (cutoff,))
        if deleted > 0:
            logger.info(f"Purged {deleted} resolved incidents older than {retention_days} days.")
        return deleted

    def record_healing_attempt(self, attempt: dict) -> None:
        """Persist a healing attempt record into persistent backend."""
        self.backend.execute(
            """
            INSERT INTO healing_attempts (
                attempt_id, incident_id, namespace, pod, action, reason,
                requested_at, completed_at, status, dry_run, verification_result, error_message
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                attempt["attempt_id"],
                attempt["incident_id"],
                attempt["namespace"],
                attempt["pod"],
                attempt["action"],
                attempt["reason"],
                attempt["requested_at"],
                attempt.get("completed_at"),
                attempt["status"],
                1 if attempt.get("dry_run") else 0,
                attempt.get("verification_result", ""),
                attempt.get("error_message", ""),
            ),
        )

    def get_healing_attempts(self, incident_id: Optional[str] = None, limit: int = 50) -> List[dict]:
        """Fetch recent healing attempt records, optionally filtered by incident_id."""
        if incident_id:
            rows = self.backend.fetchall(
                "SELECT * FROM healing_attempts WHERE incident_id = ? ORDER BY requested_at DESC LIMIT ?",
                (incident_id, limit),
            )
        else:
            rows = self.backend.fetchall(
                "SELECT * FROM healing_attempts ORDER BY requested_at DESC LIMIT ?",
                (limit,),
            )

        results = []
        for r in rows:
            results.append(
                {
                    "attempt_id": r["attempt_id"],
                    "incident_id": r["incident_id"],
                    "namespace": r["namespace"],
                    "pod": r["pod"],
                    "action": r["action"],
                    "reason": r["reason"],
                    "requested_at": r["requested_at"],
                    "completed_at": r["completed_at"],
                    "status": r["status"],
                    "dry_run": bool(r["dry_run"]),
                    "verification_result": r["verification_result"],
                    "error_message": r["error_message"],
                }
            )
        return results

    def add_timeline_event(self, incident_id: str, event_type: str, description: str, severity: str = "INFO") -> None:
        """Add a timeline event to an active or resolved incident."""
        now_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.backend.execute(
            """
            INSERT INTO incident_events (incident_id, timestamp, event_type, description, severity)
            VALUES (?, ?, ?, ?, ?)
            """,
            (incident_id, now_str, event_type, description, severity),
        )
        self.backend.execute(
            "UPDATE incidents SET updated_at = ? WHERE incident_id = ?",
            (time.time(), incident_id),
        )

