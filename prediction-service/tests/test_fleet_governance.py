"""Comprehensive test suite for Phase 29 Global ML Model Distribution & Declarative Policy Governance."""

from __future__ import annotations

import os
import time
import json
import pytest
import tempfile

from storage.sqlite_backend import SQLiteBackend
from storage.migrations import MigrationManager
from storage.backup_restore import BackupRestoreEngine
from fleet.audit import GovernanceAuditLogger
from fleet.model_distribution import ModelRolloutManager, ModelRolloutStrategy, ModelRolloutStatus, ClusterModelStatus
from fleet.policy_governance import PolicyGovernanceManager, PolicyStatus, ClusterPolicyStatus, compute_canonical_policy_checksum
from fleet.reconciliation import FleetReconciler
from fleet.authorization import FleetAuthorizer
from model_store import ModelStore
from config import KubeGuardConfig


@pytest.fixture
def temp_db_path(tmp_path):
    return str(tmp_path / "test_fleet_gov.db")


@pytest.fixture
def backend(temp_db_path):
    be = SQLiteBackend(temp_db_path)
    mm = MigrationManager(be)
    mm.initialize_schema()
    return be


@pytest.fixture
def audit_logger(backend):
    return GovernanceAuditLogger(backend)


@pytest.fixture
def model_store(backend, tmp_path):
    model_path = str(tmp_path / "model.joblib")
    return ModelStore(model_path=model_path, backend=backend)


@pytest.fixture
def rollout_manager(backend, audit_logger):
    return ModelRolloutManager(backend=backend, audit_logger=audit_logger)


@pytest.fixture
def policy_manager(backend, audit_logger):
    return PolicyGovernanceManager(backend=backend, audit_logger=audit_logger)


@pytest.fixture
def reconciler(backend, rollout_manager, policy_manager):
    return FleetReconciler(backend=backend, model_manager=rollout_manager, policy_manager=policy_manager)


# Helper to populate test model in registry
def _create_test_model(model_store, version=1):
    from sklearn.ensemble import IsolationForest
    clf = IsolationForest(n_estimators=5, random_state=42)
    clf.fit([[0.1]*11, [0.2]*11, [0.9]*11])
    model_store.save_model(clf, training_sample_count=3, model_source="test", model_version=version)


# -------------------------------------------------------------
# 1. Model Distribution & SHA-256 Verification Tests
# -------------------------------------------------------------
def test_model_rollout_lifecycle(backend, model_store, rollout_manager):
    _create_test_model(model_store, version=1)

    # 1. Create rollout
    rollout = rollout_manager.create_rollout(
        model_version=1,
        strategy=ModelRolloutStrategy.ALL_CLUSTERS,
        target_clusters=["cluster-a", "cluster-b"],
        created_by="test-user",
    )
    assert rollout["rollout_id"].startswith("rollout-m-")
    assert rollout["approval_status"] == "PENDING"
    assert rollout["status"] == ModelRolloutStatus.CREATED

    # 2. Approve rollout
    app_rollout = rollout_manager.approve_rollout(rollout["rollout_id"], actor="admin-user")
    assert app_rollout["approval_status"] == "APPROVED"
    assert app_rollout["status"] == ModelRolloutStatus.ROLLING_OUT

    # 3. Pause & Resume
    paused = rollout_manager.pause_rollout(rollout["rollout_id"], actor="admin-user")
    assert paused["status"] == ModelRolloutStatus.PAUSED

    resumed = rollout_manager.resume_rollout(rollout["rollout_id"], actor="admin-user")
    assert resumed["status"] == ModelRolloutStatus.ROLLING_OUT

    # 4. Cancel
    cancelled = rollout_manager.cancel_rollout(rollout["rollout_id"], actor="admin-user")
    assert cancelled["status"] == ModelRolloutStatus.CANCELLED


def test_model_sha256_checksum_verification(model_store):
    _create_test_model(model_store, version=1)
    rec = model_store.registry.get_model(1)
    assert rec.artifact_checksum is not None

    payload_bytes, checksum = model_store.artifact_store.get_artifact(1)
    assert checksum == rec.artifact_checksum

    # Tamper with payload -> checksum fails
    import hashlib
    tampered_bytes = payload_bytes + b"tampered"
    tampered_checksum = hashlib.sha256(tampered_bytes).hexdigest()
    assert tampered_checksum != rec.artifact_checksum


def test_model_rollback(model_store, rollout_manager):
    _create_test_model(model_store, version=1)
    _create_test_model(model_store, version=2)

    # Rollback cluster-a to version 1
    rb = rollout_manager.rollback_model(cluster_id="cluster-a", target_version=1, actor="admin-user")
    assert rb["status"] == ModelRolloutStatus.ROLLED_BACK

    states = rollout_manager.get_cluster_states(cluster_id="cluster-a")
    assert len(states) >= 1
    assert states[0]["desired_model_version"] == 1
    assert states[0]["status"] == ClusterModelStatus.ROLLED_BACK


def test_model_rollback_failure_if_artifact_missing(backend, rollout_manager):
    # Try rolling back to non-existent version
    with pytest.raises(ValueError, match="not found in model registry"):
        rollout_manager.rollback_model(cluster_id="cluster-a", target_version=999, actor="admin-user")


# -------------------------------------------------------------
# 2. Declarative Policy Governance Tests
# -------------------------------------------------------------
def test_policy_schema_validation(policy_manager):
    # Valid policy
    valid_policy = {
        "schema_version": 1,
        "healing": {
            "enabled": False,
            "dryRun": True,
            "cooldown": 300,
            "maxActionsPerHour": 3,
            "allowedActions": ["restart", "evict"],
        },
        "ml": {"retraining": {"enabled": False}, "autoPromotion": False},
    }
    is_valid, reason = policy_manager.validate_policy_schema(valid_policy)
    assert is_valid is True
    assert reason is None

    # Invalid policy: cooldown < 0
    invalid_cooldown = dict(valid_policy)
    invalid_cooldown["healing"] = dict(valid_policy["healing"], cooldown=-10)
    is_valid, reason = policy_manager.validate_policy_schema(invalid_cooldown)
    assert is_valid is False
    assert "cooldown" in reason

    # Invalid policy: maxActionsPerHour < 0
    invalid_rate = dict(valid_policy)
    invalid_rate["healing"] = dict(valid_policy["healing"], maxActionsPerHour=-5)
    is_valid, reason = policy_manager.validate_policy_schema(invalid_rate)
    assert is_valid is False
    assert "maxActionsPerHour" in reason

    # Prohibited action injection: "kubectl_exec"
    prohibited_action = dict(valid_policy)
    prohibited_action["healing"] = dict(valid_policy["healing"], allowedActions=["kubectl_exec"])
    is_valid, reason = policy_manager.validate_policy_schema(prohibited_action)
    assert is_valid is False
    assert "Prohibited or invalid healing action" in reason


def test_local_safety_bounds_validation(policy_manager):
    policy = {
        "schema_version": 1,
        "healing": {
            "allowedActions": ["restart", "evict"],
            "maxActionsPerHour": 10,
        },
    }
    # Local config only allows "restart" and max 3 actions/hr
    class MockConfig:
        healing_allowed_actions = ["restart"]
        healing_max_actions_per_hour = 3

    cfg = MockConfig()
    is_valid, reason = policy_manager.validate_local_safety(policy, cfg)
    assert is_valid is False
    assert "Local cluster safety policy rejects action 'evict'" in reason


def test_policy_canonical_checksum_and_diff(policy_manager):
    p1 = {"schema_version": 1, "healing": {"enabled": False, "cooldown": 300}}
    p2 = {"schema_version": 1, "healing": {"enabled": True, "cooldown": 300}}

    cksum1 = compute_canonical_policy_checksum(p1)
    cksum2 = compute_canonical_policy_checksum(p2)
    assert cksum1 != cksum2

    # Save policy versions
    rec1 = policy_manager.create_policy("test-pol", p1, created_by="user1")
    assert rec1["version"] == 1
    assert rec1["checksum"] == cksum1

    rec2 = policy_manager.create_policy("test-pol", p2, created_by="user1")
    assert rec2["version"] == 2

    # Diff
    diff_res = policy_manager.diff_policy("test-pol", 1, 2)
    assert diff_res["has_changes"] is True
    assert "healing" in diff_res["diff"]


def test_policy_rollout_and_rollback(policy_manager):
    p = {"schema_version": 1, "healing": {"enabled": False}}
    policy_manager.create_policy("pol-1", p, created_by="user1")

    # Rollout
    r = policy_manager.create_policy_rollout("pol-1", version=1, strategy="ALL_CLUSTERS", target_clusters=["cluster-a"], created_by="user1")

    assert r["rollout_id"].startswith("rollout-p-")

    # Rollback
    rb = policy_manager.rollback_policy(policy_id="pol-1", cluster_id="cluster-a", target_version=1, actor="user1")
    assert rb["status"] == "ROLLED_BACK"


# -------------------------------------------------------------
# 3. Reconciliation & Drift Detection Tests
# -------------------------------------------------------------
def test_desired_vs_actual_state_reconciliation(backend, model_store, rollout_manager, policy_manager, reconciler):
    _create_test_model(model_store, version=1)

    # Register cluster
    now = time.time()
    backend.execute(
        "INSERT INTO fleet_clusters (cluster_id, cluster_name, region, environment, status, last_seen, registered_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("cluster-online", "Online Cluster", "ap-south-1", "production", "ONLINE", now, now),
    )
    backend.execute(
        "INSERT INTO fleet_clusters (cluster_id, cluster_name, region, environment, status, last_seen, registered_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("cluster-offline", "Offline Cluster", "ap-south-1", "production", "OFFLINE", now - 200, now),
    )

    # Create model rollout
    rollout_manager.create_rollout(
        model_version=1,
        strategy=ModelRolloutStrategy.ALL_CLUSTERS,
        target_clusters=["cluster-online", "cluster-offline"],
        created_by="admin",
        auto_approve=True,
    )

    # Agent on cluster-online reports actual_version = 2 (drift!)
    rollout_manager.update_cluster_state(
        rollout_id="r1",
        cluster_id="cluster-online",
        desired_version=1,
        actual_version=2,
        status=ClusterModelStatus.RECEIVED,
    )

    # Run reconciler sweep
    summary = reconciler.reconcile_fleet_state(offline_timeout_seconds=60.0)
    assert summary["offline_clusters"] == 1
    assert summary["model_drift_count"] >= 1

    # Verify cluster-offline is in PENDING_OFFLINE status
    offline_states = rollout_manager.get_cluster_states(cluster_id="cluster-offline")
    assert offline_states[0]["status"] == ClusterModelStatus.PENDING_OFFLINE


# -------------------------------------------------------------
# 4. Security & Role Authorization Tests
# -------------------------------------------------------------
def test_fleet_authorizer():
    auth = FleetAuthorizer(global_fleet_token="secret-token-123")
    assert auth.verify_token("secret-token-123") is True
    assert auth.verify_token("wrong-token") is False
    assert auth.verify_token("") is False


# -------------------------------------------------------------
# 5. Backup & Restore Integration Test with Phase 29 Tables
# -------------------------------------------------------------
def test_backup_restore_phase29_tables(backend, model_store, rollout_manager, policy_manager, tmp_path):
    _create_test_model(model_store, version=1)

    # Create model rollout & policy
    rollout_manager.create_rollout(1, "ALL_CLUSTERS", ["cluster-a"], "admin")
    policy_manager.create_policy("p1", {"schema_version": 1}, "admin")

    engine = BackupRestoreEngine(backend=backend)
    backup_dir = str(tmp_path / "backups")
    zip_path, meta = engine.create_backup(backup_dir)

    assert os.path.exists(zip_path)
    assert meta.table_counts["fleet_model_rollouts"] >= 1
    assert meta.table_counts["fleet_policy_versions"] >= 1

    # Verify backup
    is_valid, verified_meta, msg = engine.verify_backup(zip_path)
    assert is_valid is True

    # Restore backup cleanly
    success, res_msg = engine.restore_backup(zip_path, force=True)
    assert success is True
