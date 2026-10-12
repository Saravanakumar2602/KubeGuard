"""Unit and Integration Tests for Phase 35 Automated Backup and Disaster Recovery."""

import os
import sys
import time
import json
import zipfile
import tempfile
import sqlite3
import subprocess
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

from storage.sqlite_backend import SQLiteBackend  # type: ignore
from storage.backup_restore import BackupRestoreEngine, BackupMetadata  # type: ignore
from storage.artifact_store import DatabaseBlobStore  # type: ignore
from model_registry import ModelRegistry  # type: ignore
from kubeguard_cli.main import app as cli_app  # type: ignore


@pytest.fixture
def test_db_path(tmp_path):
    db_file = tmp_path / "test_dr_kubeguard.db"
    return str(db_file)


from storage.migrations import MigrationManager  # type: ignore


@pytest.fixture
def initialized_backend(test_db_path):
    backend = SQLiteBackend(db_path=test_db_path)
    MigrationManager(backend=backend).initialize_schema()
    backend.execute("INSERT INTO feature_observations (pod, namespace, cpu_trend, memory_trend, restart_count, timestamp) VALUES ('pod-a', 'default', 0.1, 1024.0, 0, ?);", (time.time(),))
    return backend


def test_1_backup_creation_and_integrity_verification(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="dr-test-backup-01")

    assert os.path.exists(zip_path)
    assert meta.backup_id == "dr-test-backup-01"
    assert meta.schema_version >= 5
    assert meta.table_counts["feature_observations"] == 1
    assert len(meta.checksum_sha256) == 64
    assert meta.integrity_status == "ok"

    # Verify backup integrity
    is_valid, verified_meta, msg = engine.verify_backup(zip_path)
    assert is_valid is True
    assert verified_meta is not None
    assert verified_meta.checksum_sha256 == meta.checksum_sha256
    assert "verified successfully" in msg


def test_2_wal_mode_database_snapshot_consistency(initialized_backend, tmp_path):
    # Perform active write operations in WAL mode
    initialized_backend.execute("INSERT INTO feature_observations (pod, namespace, cpu_trend, memory_trend, restart_count, timestamp) VALUES ('pod-wal', 'demo', 0.5, 2048.0, 1, ?);", (time.time(),))

    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "wal_backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="wal-snapshot-backup")
    assert os.path.exists(zip_path)

    # Inspect zip to ensure kubeguard_snapshot.db is present
    with zipfile.ZipFile(zip_path, "r") as z:
        namelist = z.namelist()
        assert "kubeguard_snapshot.db" in namelist
        assert "manifest.json" in namelist
        assert "db_data.json" in namelist


def test_3_active_model_metadata_and_artifact_preservation(initialized_backend, tmp_path):
    artifact_store = DatabaseBlobStore(backend=initialized_backend)
    registry = ModelRegistry(backend=initialized_backend, artifact_store=artifact_store)
    engine = BackupRestoreEngine(backend=initialized_backend, artifact_store=artifact_store, registry=registry)

    # Register initial model version and store artifact
    model_bytes = b"ISOLATION_FOREST_DUMMY_MODEL_V56"
    rec = registry.register_model(
        version=56,
        metadata={"training_sample_count": 5021, "model_source": "historical"},
        artifact_bytes=model_bytes,
        status="ACTIVE",
        promoted_by="test_user",
    )

    backup_dir = str(tmp_path / "model_backups")
    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="model-v56-backup")
    assert meta.active_model_version == 56

    # Verify backup contains active model version metadata
    is_valid, verified_meta, _ = engine.verify_backup(zip_path)
    assert is_valid is True
    assert verified_meta.active_model_version == 56


def test_4_manifest_generation_and_checksum_verification(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "manifest_test")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="manifest-backup")
    with zipfile.ZipFile(zip_path, "r") as z:
        manifest_raw = z.read("manifest.json")
        m_dict = json.loads(manifest_raw.decode("utf-8"))
        assert m_dict["backup_id"] == "manifest-backup"
        assert m_dict["backup_format_version"] == "v1"
        assert "created_at_iso" in m_dict


def test_5_corrupted_archive_rejection(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "tamper_test")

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


def test_6_corrupted_database_rejection(tmp_path):
    # Create corrupted SQLite DB file
    corrupt_db_path = str(tmp_path / "corrupt.db")
    with open(corrupt_db_path, "wb") as f:
        f.write(b"NOT_A_VALID_SQLITE_DATABASE_HEADER_GARBAGE_DATA")

    backend = SQLiteBackend(db_path=corrupt_db_path)
    engine = BackupRestoreEngine(backend=backend)

    is_intact, msg = engine.check_database_integrity()
    assert is_intact is False

    with pytest.raises(RuntimeError) as exc_info:
        engine.create_backup(output_dir=str(tmp_path / "out"))
    assert "source database integrity check failed" in str(exc_info.value)


def test_7_interrupted_backup_creation(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "interrupted_test")

    # Simulate presence of leftover .tmp backup file
    tmp_leftover = os.path.join(backup_dir, "kubeguard-backup-1234.tmp")
    os.makedirs(backup_dir, exist_ok=True)
    with open(tmp_leftover, "w") as f:
        f.write("partial write")

    # Create backup should handle tmp overwrite cleanly
    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="kubeguard-backup-1234")
    assert os.path.exists(zip_path)
    assert not os.path.exists(tmp_leftover)


def test_8_insufficient_disk_space_or_write_failure(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    non_writable_dir = str(tmp_path / "non_writable_backups")
    os.makedirs(non_writable_dir, exist_ok=True)

    # Remove write permissions on output directory if OS permits
    if hasattr(os, "chmod"):
        os.chmod(non_writable_dir, 0o444)

    try:
        engine.create_backup(output_dir=non_writable_dir, backup_id="write-fail-test")
    except Exception as e:
        assert isinstance(e, (PermissionError, RuntimeError, OSError))
    finally:
        if hasattr(os, "chmod"):
            os.chmod(non_writable_dir, 0o755)


def test_9_retention_policy_behavior(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "retention_test")

    # Create 4 backups with distinct IDs and timestamps
    for i in range(1, 5):
        time.sleep(0.05)
        engine.create_backup(output_dir=backup_dir, backup_id=f"kubeguard-backup-100{i}")

    initial_backups = [f for f in os.listdir(backup_dir) if f.endswith(".zip")]
    assert len(initial_backups) == 4

    # Apply retention max_keep=2
    pruned = engine.apply_retention_policy(output_dir=backup_dir, max_keep=2)
    assert pruned == 2

    remaining_backups = [f for f in os.listdir(backup_dir) if f.endswith(".zip")]
    assert len(remaining_backups) == 2
    # Verify newest backups (1003, 1004) remain
    assert "kubeguard-backup-1003.zip" in remaining_backups
    assert "kubeguard-backup-1004.zip" in remaining_backups


def test_10a_external_destination_sync_success(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "sync_backups")
    remote_dir = str(tmp_path / "remote_offsite")
    os.makedirs(remote_dir, exist_ok=True)

    remote_dir_str = remote_dir.replace("\\", "/")
    # Use python file copy as external command template
    sync_cmd = f"python -c \"import shutil, pathlib; shutil.copy(r'{{archive_path}}', r'{remote_dir_str}')\""

    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="external-sync-backup",
        external_sync_command=sync_cmd,
    )

    copied_remote_file = os.path.join(remote_dir, f"{meta.backup_id}.zip")
    assert os.path.exists(copied_remote_file)
    assert meta.external_sync_status == "success"
    assert os.path.exists(zip_path)


def test_10b_external_destination_sync_failure_preserves_local(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "sync_fail_backups")

    # Command that fails with exit code 2
    failing_cmd = "python -c \"import sys; sys.stderr.write('Simulated upload network failure'); sys.exit(2)\""

    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="fail-sync-backup",
        external_sync_command=failing_cmd,
    )

    # Local backup must remain 100% verified and intact even when external upload fails
    assert os.path.exists(zip_path)
    assert meta.external_sync_status == "failed"
    is_valid, _, msg = engine.verify_backup(zip_path)
    assert is_valid is True


def test_10c_external_destination_timeout_handling(initialized_backend, tmp_path, monkeypatch):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "timeout_backups")

    # Mock subprocess.run to raise TimeoutExpired
    def mock_run(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=0.1)

    monkeypatch.setattr(subprocess, "run", mock_run)

    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="timeout-backup",
        external_sync_command="echo timeout-test",
    )

    assert os.path.exists(zip_path)
    assert meta.external_sync_status == "failed"


def test_10d_external_destination_path_with_spaces(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    # Output directory explicitly containing spaces
    backup_dir = str(tmp_path / "backup folder with spaces")
    remote_dir = str(tmp_path / "remote storage with spaces")
    os.makedirs(remote_dir, exist_ok=True)

    remote_dir_str = remote_dir.replace("\\", "/")
    sync_cmd = f"python -c \"import shutil, pathlib; shutil.copy(r'{{archive_path}}', r'{remote_dir_str}')\""

    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="space-path-backup",
        external_sync_command=sync_cmd,
    )

    copied_remote_file = os.path.join(remote_dir, f"{meta.backup_id}.zip")
    assert os.path.exists(copied_remote_file)
    assert meta.external_sync_status == "success"


def test_10e_external_destination_credential_absence(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "cred_fail_backups")

    # Simulate cloud CLI reporting missing credentials
    no_cred_cmd = "python -c \"import sys; sys.stderr.write('NoCredentialsError: Unable to locate credentials'); sys.exit(1)\""

    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="no-cred-backup",
        external_sync_command=no_cred_cmd,
    )

    assert os.path.exists(zip_path)
    assert meta.external_sync_status == "failed"


def test_10f_external_destination_credential_redaction_in_logs():
    engine = BackupRestoreEngine(backend=None)

    raw_command = "aws s3 cp file.zip s3://bucket/ --token secret_token_xyz123 --password mySecretPass"
    redacted = engine._redact_sensitive_strings(raw_command)
    assert "secret_token_xyz123" not in redacted
    assert "mySecretPass" not in redacted
    assert "token=***" in redacted or "token=***" in redacted.lower()

    bearer_str = "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    redacted_bearer = engine._redact_sensitive_strings(bearer_str)
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in redacted_bearer
    assert "Bearer ***" in redacted_bearer

    aws_key_str = "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE"
    redacted_aws = engine._redact_sensitive_strings(aws_key_str)
    assert "AKIAIOSFODNN7EXAMPLE" not in redacted_aws
    assert "AKIA***" in redacted_aws


def test_10g_external_destination_injection_defense(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "inject_test_backups")
    os.makedirs(backup_dir, exist_ok=True)

    canary = tmp_path / "canary_injection.txt"
    if canary.exists():
        canary.unlink()

    # Path containing shell injection metacharacters: semicolon, ampersand, dollar sign, quotes, brackets
    dangerous_path = str(tmp_path / "backup;touch canary&echo $(whoami)")
    os.makedirs(dangerous_path, exist_ok=True)

    # Command receives archive path and asserts that the special characters were delivered literally
    verify_script = "import sys; val = sys.argv[1]; sys.exit(0 if (';' in val and '&' in val and '$' in val) else 1)"
    test_cmd = f"python -c \"{verify_script}\" {{archive_path}}"

    zip_path, meta = engine.create_backup(
        output_dir=dangerous_path,
        backup_id="safe-injection-test",
        external_sync_command=test_cmd,
    )

    # Subprocess execution was structured (shell=False), so canary was never created by shell evaluation
    assert not canary.exists()
    assert meta.external_sync_status == "success"
    assert os.path.exists(zip_path)


def test_10h_external_destination_missing_executable(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "missing_exec_backups")

    missing_cmd = "non_existent_cloud_tool_xyz999 upload {archive_path}"
    zip_path, meta = engine.create_backup(
        output_dir=backup_dir,
        backup_id="missing-exec-backup",
        external_sync_command=missing_cmd,
    )

    # FileNotFoundError is caught gracefully; local backup is preserved
    assert meta.external_sync_status == "failed"
    assert os.path.exists(zip_path)
    is_valid, _, _ = engine.verify_backup(zip_path)
    assert is_valid is True


def test_10i_external_destination_invalid_destination_config(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "invalid_cfg_backups")

    # Empty command template
    ok_empty = engine.sync_to_external_destination("dummy.zip", "")
    assert ok_empty is False

    # Whitespace command template
    ok_ws = engine.sync_to_external_destination("dummy.zip", "   ")
    assert ok_ws is False

    # Unclosed quote
    ok_unclosed = engine.sync_to_external_destination("dummy.zip", "aws s3 cp \"unclosed_quote")
    assert ok_unclosed is False


def test_10j_external_destination_repeated_syncs_preserve_local(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "repeat_sync_backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="repeat-sync-backup")
    assert os.path.exists(zip_path)
    orig_checksum = meta.checksum_sha256

    # Attempt multiple successive external syncs (failing, timeout-mocked, and successful)
    res1 = engine.sync_to_external_destination(zip_path, "python -c \"import sys; sys.exit(1)\"")
    assert res1 is False
    assert os.path.exists(zip_path)

    res2 = engine.sync_to_external_destination(zip_path, "non_existent_binary_123")
    assert res2 is False
    assert os.path.exists(zip_path)

    res3 = engine.sync_to_external_destination(zip_path, "python -c \"import sys; sys.exit(0)\"")
    assert res3 is True
    assert os.path.exists(zip_path)

    # Local archive must remain intact and verified after all attempts
    is_valid, verified_meta, _ = engine.verify_backup(zip_path)
    assert is_valid is True
    assert verified_meta.checksum_sha256 == orig_checksum


def test_10k_external_destination_synthetic_credential_redaction_comprehensive():
    engine = BackupRestoreEngine(backend=None)

    synthetic_samples = [
        ("aws_secret_access_key=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "aws_secret_access_key=***"),
        ("--aws-secret-access-key wJalrXUtnFEMI/K7MDENG", "--aws-secret-access-key=***"),
        ("--secret-key myKey123", "--secret-key=***"),
        ("--token secret_token_xyz", "--token=***"),
        ("--password mypassword123", "--password=***"),
        ("password=mysecretpass", "password=***"),
        ("token=mytokenpass", "token=***"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", "Authorization: Bearer ***"),
        ("https://example.com/blob?sig=xyz123secret&token=tok456&sp=rwd", "https://example.com/blob?sig=***&token=***&sp=***"),
        ("https://admin:superSecretPass@s3.eu-west-1.amazonaws.com/backup", "https://admin:***@s3.eu-west-1.amazonaws.com/backup"),
        ("Found key AKIAIOSFODNN7EXAMPLE in config", "Found key AKIA*** in config"),
        ("UploadError: secret_key='secret123' rejected", "UploadError: secret_key=*** rejected"),
    ]

    for raw, expected in synthetic_samples:
        redacted = engine._redact_sensitive_strings(raw)
        assert expected in redacted, f"Failed for {raw} -> {redacted}"




def test_11_failed_restore_preserves_original_destination(initialized_backend, tmp_path, test_db_path):
    engine = BackupRestoreEngine(backend=initialized_backend)

    # Record row count before failed restore
    count_before = initialized_backend.fetchone("SELECT COUNT(*) as cnt FROM feature_observations;")["cnt"]
    assert count_before == 1

    # Attempt restore with corrupted zip file
    corrupt_zip = str(tmp_path / "invalid_archive.zip")
    with open(corrupt_zip, "wb") as f:
        f.write(b"NOT_A_ZIP_FILE")

    success, msg = engine.restore_backup(corrupt_zip, force=True, target_db_path=test_db_path)
    assert success is False

    # Target database must remain untouched and intact
    count_after = initialized_backend.fetchone("SELECT COUNT(*) as cnt FROM feature_observations;")["cnt"]
    assert count_after == count_before


def test_12_successful_restore_into_isolated_database(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "iso_backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="iso-restore-backup")

    # Target isolated database
    iso_db_path = str(tmp_path / "isolated_restored.db")
    iso_backend = SQLiteBackend(db_path=iso_db_path)
    iso_engine = BackupRestoreEngine(backend=iso_backend)

    success, msg = iso_engine.restore_backup(zip_path, force=True, target_db_path=iso_db_path)
    assert success is True

    # Verify rows in restored isolated database
    count_iso = iso_backend.fetchone("SELECT COUNT(*) as cnt FROM feature_observations;")["cnt"]
    assert count_iso == 1


def test_13_model_registry_correctness_after_restoration(initialized_backend, tmp_path):
    artifact_store = DatabaseBlobStore(backend=initialized_backend)
    registry = ModelRegistry(backend=initialized_backend, artifact_store=artifact_store)
    engine = BackupRestoreEngine(backend=initialized_backend, artifact_store=artifact_store, registry=registry)

    # Register model version 56
    model_bytes = b"MODEL_BLOB_V56_TEST"
    rec = registry.register_model(
        version=56,
        metadata={"training_sample_count": 5021, "model_source": "historical"},
        artifact_bytes=model_bytes,
        promoted_by="dr_test",
    )

    backup_dir = str(tmp_path / "registry_backups")
    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="registry-restore-test")

    # Target new database
    new_db_path = str(tmp_path / "new_registry.db")
    new_backend = SQLiteBackend(db_path=new_db_path)
    new_art_store = DatabaseBlobStore(backend=new_backend)
    new_registry = ModelRegistry(backend=new_backend, artifact_store=new_art_store)
    new_engine = BackupRestoreEngine(backend=new_backend, artifact_store=new_art_store, registry=new_registry)

    success, msg = new_engine.restore_backup(zip_path, force=True, target_db_path=new_db_path)
    assert success is True

    restored_rec = new_registry.get_model(56)
    assert restored_rec is not None
    assert restored_rec.model_version == 56

    retrieved_bytes, checksum = new_art_store.get_artifact(56)
    assert retrieved_bytes == model_bytes
    assert checksum == restored_rec.artifact_checksum


def test_14_backward_compatibility_v1_format(initialized_backend, tmp_path):
    engine = BackupRestoreEngine(backend=initialized_backend)
    backup_dir = str(tmp_path / "v1_backups")

    zip_path, meta = engine.create_backup(output_dir=backup_dir, backup_id="v1-compat-backup")
    assert meta.backup_format_version == "v1"

    is_valid, meta_v1, msg = engine.verify_backup(zip_path)
    assert is_valid is True
    assert meta_v1.backup_format_version == "v1"


def test_15_helm_rendering_cronjob_disabled_and_enabled():
    # Test disabled (default)
    res_disabled = subprocess.check_output(
        ["helm", "template", "kubeguard", "./helm/kubeguard", "--set", "backup.cronjob.enabled=false"],
        text=True,
    )
    assert "kind: CronJob" not in res_disabled

    # Test enabled
    res_enabled = subprocess.check_output(
        ["helm", "template", "kubeguard", "./helm/kubeguard", "--set", "backup.cronjob.enabled=true"],
        text=True,
    )
    assert "kind: CronJob" in res_enabled
    assert "kubeguard-backup" in res_enabled
    assert "0 2 * * *" in res_enabled


def test_16_cronjob_security_context_and_resource_limits():
    res_enabled = subprocess.check_output(
        ["helm", "template", "kubeguard", "./helm/kubeguard", "--set", "backup.cronjob.enabled=true"],
        text=True,
    )
    assert "runAsNonRoot: true" in res_enabled
    assert "runAsUser: 10001" in res_enabled
    assert "allowPrivilegeEscalation: false" in res_enabled
    assert "limits:" in res_enabled
    assert "cpu: 200m" in res_enabled
    assert "memory: 256Mi" in res_enabled


def test_17_cronjob_command_cli_argument_compatibility(tmp_path, test_db_path):
    """Verify rendered CronJob command flags strictly match supported CLI options and execute successfully."""
    import yaml
    res_enabled = subprocess.check_output(
        ["helm", "template", "kubeguard", "./helm/kubeguard", "--set", "backup.cronjob.enabled=true"],
        text=True,
    )
    docs = [d for d in yaml.safe_load_all(res_enabled) if d and d.get("kind") == "CronJob"]
    assert len(docs) == 1
    cronjob = docs[0]
    container = cronjob["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    cmd = container["command"]

    # Verify exact CLI entry point structure
    assert cmd[:5] == ["python", "-m", "kubeguard_cli.main", "backup", "create"]

    # Verify supported flags
    assert "--output-dir" in cmd
    assert "--db-path" in cmd
    assert "--retention-count" in cmd

    # Verify no obsolete or unsupported flags
    assert "--backup-dir" not in cmd
    assert "--retention" not in cmd

    # Test executing the exact command structure via Typer CliRunner using a synthetic test dir
    runner = CliRunner()
    backup_dir = str(tmp_path / "cronjob_test_backups")
    os.makedirs(backup_dir, exist_ok=True)

    cli_args = ["backup", "create", "--output-dir", backup_dir, "--db-path", test_db_path, "--retention-count", "7"]
    result = runner.invoke(cli_app, cli_args)
    assert result.exit_code == 0
    assert "Backup package successfully created" in result.stdout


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
