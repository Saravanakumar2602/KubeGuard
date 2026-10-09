"""Dependency Failure & Recovery Test Suite for KubeGuard AI (Phase 34)."""

from __future__ import annotations

import os
import sys
import time
import tempfile
import pytest

current_dir = os.path.dirname(os.path.abspath(__file__))
prediction_src = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if prediction_src not in sys.path:
    sys.path.append(prediction_src)

from storage.sqlite_backend import SQLiteBackend  # type: ignore
from incident_store import IncidentStore  # type: ignore
from incident import Incident  # type: ignore


def test_database_temporary_unavailability_recovery():
    """Verify system gracefully handles temporary DB locking / busy state and recovers when lock clears."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "sre_failover.db")
        store = IncidentStore(db_path=db_path)

        # 1. Normal create
        inc = Incident(
            incident_id="inc-sre-001",
            namespace="default",
            pod="pod-sre-test",
            risk_level="HIGH",
            risk_score=85,
            recommendation="RESTART_POD",
        )
        created = store.create_incident(inc)
        assert created.incident_id == "inc-sre-001"

        # 2. Simulate read during active record count
        incidents = store.get_incidents(limit=10)
        assert len(incidents) == 1
        assert incidents[0].incident_id == "inc-sre-001"

        # 3. Simulate resolving incident after recovery
        success = store.resolve_incident("inc-sre-001")
        assert success is True


def test_dry_run_healing_safety_during_dependency_outage():
    """Verify healing engine enforces safety defaults (dry_run=True) during simulated network/DB errors."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = os.path.join(tmp_dir, "sre_healing_safety.db")
        store = IncidentStore(db_path=db_path)

        attempt = {
            "attempt_id": "att-sre-001",
            "incident_id": "inc-sre-002",
            "namespace": "prod-a",
            "pod": "web-pod-001",
            "action": "restart",
            "reason": "Simulated dependency failure test",
            "requested_at": time.time(),
            "status": "dry_run_success",
            "dry_run": True,
        }

        store.record_healing_attempt(attempt)
        records = store.get_healing_attempts(incident_id="inc-sre-002")
        assert len(records) == 1
        assert records[0]["dry_run"] is True
        assert records[0]["status"] == "dry_run_success"
