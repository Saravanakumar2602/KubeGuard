"""Unit and Integration Tests for Phase 27 Disaster Recovery and Production Reliability."""

import os
import sys
import time
import json
import zipfile
import tempfile
import pytest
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
from storage.backup_restore import BackupRestoreEngine, BackupMetadata
from storage.artifact_store import DatabaseBlobStore
from model_registry import ModelRegistry
from kubeguard_cli.main import app as cli_app


@pytest.fixture
def test_db_path(tmp_path):
    db_file = tmp_path / "test_dr_kubeguard.db"
    return str(db_file)


from storage.migrations import MigrationManager


@pytest.fixture
def initialized_backend(test_db_path):
    backend = SQLiteBackend(db_path=test_db_path)
    MigrationManager(backend=backend).initialize_schema()
    backend.execute("INSERT INTO feature_observations (pod, namespace, cpu_trend, memory_trend, restart_count, timestamp) VALUES ('pod-a', 'default', 0.1, 1024.0, 0, ?);", (time.time(),))
    return backend


def test_backup_creation_and_integrity_verification(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="dr-test-backup-01")

    assert os.path.exists(zip_path)
    assert meta.backup_id == "dr-test-backup-01"
    assert meta.schema_version == 3
    assert meta.table_counts["feature_observations"] == 1
    assert len(meta.checksum_sha256) == 64

    # Verify backup integrity
    is_valid, verified_meta, msg = engine.verify_backup(zip_path)
    assert is_valid is True
    assert verified_meta is not None
    assert verified_meta.checksum_sha256 == meta.checksum_sha256
    assert "verified successfully" in msg


def test_backup_verification_detects_tampering(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="tampered-backup")

    # Corrupt data inside the ZIP package
    corrupted_zip = str(tmp_path / "corrupted_backup.zip")
    with zipfile.ZipFile(zip_path, "r") as src_zip:
        manifest_bytes = src_zip.read("manifest.json")
    
    with zipfile.ZipFile(corrupted_zip, "w") as dst_zip:
        dst_zip.writestr("manifest.json", manifest_bytes)
        dst_zip.writestr("db_data.json", b"{\"corrupted\": true}")

    is_valid, verified_meta, msg = engine.verify_backup(corrupted_zip)
    assert is_valid is False
    assert verified_meta is None
    assert "Checksum mismatch" in msg


def test_database_restore_workflow(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="restore-test")

    # Mutate database state (simulate corruption/data loss)
    initialized_backend.execute("DELETE FROM feature_observations;")
    count_before = initialized_backend.fetchone("SELECT COUNT(*) as cnt FROM feature_observations;")["cnt"]
    assert count_before == 0

    # Attempt restore without force (must fail for safety)
    success, msg = engine.restore_backup(zip_path, force=False)
    assert success is False
    assert "force parameter must be True" in msg

    # Execute restore with force=True
    success, msg = engine.restore_backup(zip_path, force=True)
    assert success is True
    assert "Successfully restored" in msg

    # Verify data is restored
    count_after = initialized_backend.fetchone("SELECT COUNT(*) as cnt FROM feature_observations;")["cnt"]
    assert count_after == 1


def test_lock_recovery_after_simulated_pod_crash(initialized_backend):
    # Replica 1 acquires lock with short TTL (0.1 second)
    lock_key = "healing_lock_default_pod-a"
    owner_1 = "replica-pod-1"
    owner_2 = "replica-pod-2"

    acquired_1 = initialized_backend.acquire_lock(lock_key, owner_id=owner_1, ttl_seconds=0.1)
    assert acquired_1 is True

    # Immediate attempt by Replica 2 fails
    acquired_2_immediate = initialized_backend.acquire_lock(lock_key, owner_id=owner_2, ttl_seconds=60.0)
    assert acquired_2_immediate is False

    # Simulate Replica 1 crash & TTL expiry
    time.sleep(0.15)

    # Reclaim stale locks explicitly
    reclaimed = initialized_backend.reclaim_stale_locks()
    assert reclaimed >= 1

    # Replica 2 can now successfully acquire the lock
    acquired_2_after = initialized_backend.acquire_lock(lock_key, owner_id=owner_2, ttl_seconds=60.0)
    assert acquired_2_after is True

    # Clean up
    released = initialized_backend.release_lock(lock_key, owner_id=owner_2)
    assert released is True


def test_model_artifact_recovery_integrity(initialized_backend, tmp_path):
    artifact_store = DatabaseBlobStore(backend=initialized_backend)
    registry = ModelRegistry(backend=initialized_backend, artifact_store=artifact_store)
    engine = BackupRestoreEngine(backend=initialized_backend, artifact_store=artifact_store, registry=registry)

    # Register initial model version and store artifact
    model_bytes = b"ISOLATION_FOREST_DUMMY_MODEL_V1"
    rec = registry.register_model(
        version=1,
        metadata={"training_sample_count": 500, "model_source": "retrained"},
        artifact_bytes=model_bytes,
        promoted_by="test_user",
    )

    # Create backup package
    backup_dir = str(tmp_path / "backups")
    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="model-dr-backup")

    # Simulate database reset / new instance
    initialized_backend.execute("DELETE FROM model_versions;")
    initialized_backend.execute("DELETE FROM model_artifacts;")
    initialized_backend.execute("DELETE FROM active_model;")

    # Restore from backup
    success, msg = engine.restore_backup(zip_path, force=True)
    assert success is True

    # Verify model registry state and artifact SHA-256 integrity
    restored_model = registry.get_model(rec.model_version)
    assert restored_model is not None
    assert restored_model.model_version == rec.model_version

    retrieved_bytes, checksum = artifact_store.get_artifact(rec.model_version)
    assert retrieved_bytes == model_bytes
    assert checksum == restored_model.artifact_checksum


def test_cli_backup_commands(tmp_path, test_db_path):
    runner = CliRunner()
    backup_dir = str(tmp_path / "cli_backups")
    os.makedirs(backup_dir, exist_ok=True)

    # Test `kubeguard backup create`
    create_res = runner.invoke(
        cli_app,
        ["backup", "create", "--output-dir", backup_dir, "--db-path", test_db_path, "--json"],
    )
    assert create_res.exit_code == 0
    assert "backup_id" in create_res.stdout
    backup_json = json.loads(create_res.stdout)
    backup_id = backup_json["backup_id"]
    zip_file_path = os.path.join(backup_dir, f"{backup_id}.zip")

    # Test `kubeguard backup verify`
    verify_res = runner.invoke(
        cli_app,
        ["backup", "verify", zip_file_path, "--json"],
    )
    assert verify_res.exit_code == 0
    assert "valid" in verify_res.stdout
    verify_json = json.loads(verify_res.stdout)
    assert verify_json["valid"] is True

    # Test `kubeguard backup restore` without --force
    restore_no_force = runner.invoke(
        cli_app,
        ["backup", "restore", zip_file_path, "--db-path", test_db_path],
    )
    assert restore_no_force.exit_code != 0

    # Test `kubeguard backup restore` with --force
    restore_force = runner.invoke(
        cli_app,
        ["backup", "restore", zip_file_path, "--db-path", test_db_path, "--force"],
    )
    assert restore_force.exit_code == 0
    assert "restore completed successfully" in restore_force.stdout.lower()
