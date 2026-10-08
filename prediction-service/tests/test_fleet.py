"""Unit and Integration Tests for Phase 28 Multi-Cluster Fleet Observability & Edge Synchronization."""

import os
import sys
import time
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

# Ensure prediction-service/src and cli are in Python path
current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../src"))
cli_dir = os.path.abspath(os.path.join(current_dir, "../../cli"))

if src_dir not in sys.path:
    sys.path.insert(0, src_dir)
if cli_dir not in sys.path:
    sys.path.insert(0, cli_dir)

from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from fleet.protocol import (
    ClusterStatus,
    ClusterRegistrationRequest,
    HeartbeatPayload,
    FleetTelemetryPayload,
    FleetIncidentRecord,
    SyncBatchPayload,
)
from fleet.cluster_registry import ClusterRegistry
from fleet.synchronization import FleetSyncEngine
from fleet.buffer import LocalEventBuffer
from fleet.authorization import FleetAuthorizer
from api import app, orchestrator
from kubeguard_cli.main import app as cli_app


@pytest.fixture
def test_db_path(tmp_path):
    return str(tmp_path / "test_fleet.db")


@pytest.fixture
def initialized_backend(test_db_path):
    backend = SQLiteBackend(db_path=test_db_path)
    MigrationManager(backend=backend).initialize_schema()
    return backend


def test_cluster_registration_and_status_tracking(initialized_backend):
    registry = ClusterRegistry(backend=initialized_backend, offline_timeout_seconds=0.2)

    req = ClusterRegistrationRequest(
        cluster_id="cluster-chennai-01",
        cluster_name="Chennai Prod Cluster",
        region="ap-south-1",
        environment="production",
    )

    rec = registry.register_cluster(req)
    assert rec.cluster_id == "cluster-chennai-01"
    assert rec.status == ClusterStatus.ONLINE.value
    assert rec.region == "ap-south-1"

    # Verify listing
    clusters = registry.list_clusters(region="ap-south-1")
    assert len(clusters) == 1
    assert clusters[0].cluster_id == "cluster-chennai-01"

    # Simulate heartbeat timeout -> DEGRADED -> OFFLINE
    time.sleep(0.12)
    statuses = registry.update_cluster_statuses()
    assert statuses.get("DEGRADED", 0) >= 1 or statuses.get("OFFLINE", 0) >= 1

    time.sleep(0.12)
    statuses_offline = registry.update_cluster_statuses()
    assert statuses_offline.get("OFFLINE", 0) == 1


def test_fleet_heartbeat_processing(initialized_backend):
    registry = ClusterRegistry(backend=initialized_backend)
    req = ClusterRegistrationRequest(cluster_id="cluster-mumbai-01", cluster_name="Mumbai Cluster", region="ap-south-1")
    registry.register_cluster(req)

    hb = HeartbeatPayload(
        cluster_id="cluster-mumbai-01",
        timestamp=time.time(),
        health_status="HEALTHY",
        sync_sequence=10,
    )
    st = registry.record_heartbeat(hb)
    assert st == ClusterStatus.ONLINE

    c = registry.get_cluster("cluster-mumbai-01")
    assert c is not None
    assert c.status == ClusterStatus.ONLINE.value


def test_fleet_synchronization_and_deduplication(initialized_backend):
    sync_engine = FleetSyncEngine(backend=initialized_backend)

    batch = SyncBatchPayload(
        cluster_id="cluster-a",
        batch_sequence=1,
        incidents=[
            {
                "local_incident_id": "inc-1001",
                "namespace": "default",
                "workload": "nginx-pod",
                "risk_level": "HIGH",
                "risk_score": 85,
                "status": "ACTIVE",
            }
        ],
        telemetry=[
            {
                "timestamp": time.time(),
                "cpu_health": 90.0,
                "memory_health": 85.0,
                "anomaly_count": 1,
            }
        ],
    )

    ack = sync_engine.ingest_sync_batch(batch)
    assert ack.status == "SUCCESS"
    assert ack.acknowledged_sequence == 1

    # Verify incident stored
    incidents = sync_engine.list_fleet_incidents(cluster_id="cluster-a")
    assert len(incidents) == 1
    assert incidents[0]["local_incident_id"] == "inc-1001"
    assert incidents[0]["risk_level"] == "HIGH"

    # Send exact duplicate batch (idempotency check)
    dup_ack = sync_engine.ingest_sync_batch(batch)
    assert dup_ack.status == "ALREADY_ACKNOWLEDGED"

    # Verify no duplicate incident records created
    incidents_after = sync_engine.list_fleet_incidents(cluster_id="cluster-a")
    assert len(incidents_after) == 1


def test_edge_local_event_buffer_and_fifo_eviction(tmp_path):
    buf_path = str(tmp_path / "test_buffer.db")
    buffer = LocalEventBuffer(db_path=buf_path, max_events=3)

    assert buffer.size() == 0

    buffer.push_event("telemetry", 1, {"data": "point-1"})
    buffer.push_event("telemetry", 2, {"data": "point-2"})
    buffer.push_event("telemetry", 3, {"data": "point-3"})
    assert buffer.size() == 3

    # Pushing 4th item triggers FIFO eviction of 1st item
    buffer.push_event("telemetry", 4, {"data": "point-4"})
    assert buffer.size() == 3

    items = buffer.peek_batch(limit=10)
    assert len(items) == 3
    assert items[0]["sequence_num"] == 2  # Item 1 evicted

    # Ack batch up to 2nd item
    buffer.ack_batch(max_id=items[0]["id"])
    assert buffer.size() == 2


def test_fleet_authorization():
    authorizer = FleetAuthorizer(global_fleet_token="secret-fleet-token-123")

    assert authorizer.verify_token("secret-fleet-token-123") is True
    assert authorizer.verify_token("invalid-token") is False
    assert authorizer.verify_token(None) is False


def test_safety_hub_cannot_execute_remote_healing():
    """CRITICAL SAFETY TEST: Verify that Fleet Hub API explicitly excludes remote healing actions."""
    client = TestClient(app)

    # Inspect OpenAPI endpoints schema to verify no remote execution endpoint exists
    schema = app.openapi()
    paths = schema.get("paths", {})

    forbidden_action_endpoints = [
        "/fleet/heal",
        "/fleet/restart_pod",
        "/fleet/rollout_restart",
        "/fleet/pod_evict",
        "/fleet/execute",
    ]

    for ep in forbidden_action_endpoints:
        assert ep not in paths, f"Safety violation: Forbidden cross-cluster execution endpoint '{ep}' found!"


def test_fleet_rest_api_endpoints(initialized_backend):
    # Wire orchestrator backend to test fixture backend
    orchestrator.backend = initialized_backend
    orchestrator.fleet_registry.backend = initialized_backend
    orchestrator.fleet_sync.backend = initialized_backend

    client = TestClient(app)

    # 1. Register cluster
    reg_resp = client.post(
        "/fleet/clusters/register",
        json={
            "cluster_id": "api-cluster-01",
            "cluster_name": "API Test Cluster",
            "region": "us-east-1",
            "environment": "staging",
            "kubernetes_version": "v1.28.0",
            "kubeguard_version": "0.1.6",
            "capabilities": ["telemetry"],
        },
    )
    assert reg_resp.status_code == 200
    assert reg_resp.json()["cluster_id"] == "api-cluster-01"

    # 2. Heartbeat
    hb_resp = client.post(
        "/fleet/clusters/api-cluster-01/heartbeat",
        json={
            "cluster_id": "api-cluster-01",
            "health_status": "HEALTHY",
            "sync_sequence": 1,
        },
    )
    assert hb_resp.status_code == 200
    assert hb_resp.json()["status"] == "ONLINE"

    # 3. List clusters
    list_resp = client.get("/fleet/clusters")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) >= 1

    # 4. Fleet health summary
    health_resp = client.get("/fleet/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["total_clusters"] >= 1


def test_fleet_cli_commands():
    runner = CliRunner()

    # Run `kubeguard fleet status` / `health` help check
    res = runner.invoke(cli_app, ["fleet", "--help"])
    assert res.exit_code == 0
    assert "clusters" in res.stdout
    assert "health" in res.stdout
    assert "incidents" in res.stdout
