"""Tests for kubeguard backup commands (create, verify, restore)."""

import os
import json
import time
import zipfile
import pytest
from typer.testing import CliRunner

from kubeguard_cli.main import app
from kubeguard_cli.storage.sqlite_backend import SQLiteBackend
from kubeguard_cli.storage.migrations import MigrationManager

runner = CliRunner()


@pytest.fixture
def seeded_db(tmp_path):
    db_file = tmp_path / "test_kubeguard.db"
    backend = SQLiteBackend(db_path=str(db_file))
    MigrationManager(backend=backend).initialize_schema()
    backend.execute(
        "INSERT INTO feature_observations (pod, namespace, cpu_trend, memory_trend, restart_count, timestamp) VALUES (?, ?, ?, ?, ?, ?);",
        ("test-pod-1", "kubeguard", 0.05, 512.0, 0, time.time()),
    )
    return str(db_file)


def test_backup_create_human_readable(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    result = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
    ])

    assert result.exit_code == 0
    assert "Backup package successfully created" in result.stdout
    assert "SHA-256 Checksum" in result.stdout

    archives = list(backup_dir.glob("*.zip"))
    assert len(archives) == 1


def test_backup_create_json(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_json"
    backup_dir.mkdir(parents=True, exist_ok=True)

    result = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--json",
    ])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert "backup_id" in data
    assert "checksum_sha256" in data
    assert data["backend_type"] == "sqlite"
    assert data["schema_version"] >= 5


def test_backup_verify_positional_and_archive_flag(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_verify"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Create backup
    create_res = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--json",
    ])
    assert create_res.exit_code == 0
    data = json.loads(create_res.stdout)
    archive_path = str(backup_dir / f"{data['backup_id']}.zip")

    # 1. Verify via positional argument
    res_pos = runner.invoke(app, ["backup", "verify", archive_path])
    assert res_pos.exit_code == 0
    assert "Backup archive integrity verified successfully" in res_pos.stdout

    # 2. Verify via --archive option
    res_opt = runner.invoke(app, ["backup", "verify", "--archive", archive_path])
    assert res_opt.exit_code == 0
    assert "Backup archive integrity verified successfully" in res_opt.stdout

    # 3. Verify via --json output
    res_json = runner.invoke(app, ["backup", "verify", archive_path, "--json"])
    assert res_json.exit_code == 0
    verify_data = json.loads(res_json.stdout)
    assert verify_data["valid"] is True


def test_backup_verify_tampered_fails(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_tamper"
    backup_dir.mkdir(parents=True, exist_ok=True)

    create_res = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--json",
    ])
    archive_path = backup_dir / f"{json.loads(create_res.stdout)['backup_id']}.zip"

    # Corrupt the ZIP archive
    with open(archive_path, "wb") as f:
        f.write(b"NOT_A_VALID_ZIP_HEADER_CORRUPTED")

    res = runner.invoke(app, ["backup", "verify", str(archive_path)])
    assert res.exit_code != 0
    err_text = (res.output or "") + (getattr(res, "stderr", None) or "")
    assert "failed" in err_text.lower() or "error" in err_text.lower()


def test_backup_restore_force_requirement(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_restore"
    backup_dir.mkdir(parents=True, exist_ok=True)

    create_res = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--json",
    ])
    archive_path = str(backup_dir / f"{json.loads(create_res.stdout)['backup_id']}.zip")

    restore_target = tmp_path / "restored.db"

    # Restore without --force must fail
    res_no_force = runner.invoke(app, [
        "backup", "restore", archive_path,
        "--db-path", str(restore_target),
    ])
    assert res_no_force.exit_code != 0
    err_text = (res_no_force.output or "") + (getattr(res_no_force, "stderr", None) or "")
    assert "--force" in err_text


def test_backup_restore_positional_and_archive_flag(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_restore_ok"
    backup_dir.mkdir(parents=True, exist_ok=True)

    create_res = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--json",
    ])
    archive_path = str(backup_dir / f"{json.loads(create_res.stdout)['backup_id']}.zip")

    restore_target_1 = tmp_path / "restored_1.db"
    # Restore via positional argument
    res_pos = runner.invoke(app, [
        "backup", "restore", archive_path,
        "--db-path", str(restore_target_1),
        "--force",
    ])
    assert res_pos.exit_code == 0
    assert "Database restore completed successfully" in res_pos.stdout
    assert restore_target_1.exists()

    restore_target_2 = tmp_path / "restored_2.db"
    # Restore via --archive option
    res_opt = runner.invoke(app, [
        "backup", "restore",
        "--archive", archive_path,
        "--db-path", str(restore_target_2),
        "--force",
    ])
    assert res_opt.exit_code == 0
    assert "Database restore completed successfully" in res_opt.stdout
    assert restore_target_2.exists()


def test_backup_retention(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_retention"
    backup_dir.mkdir(parents=True, exist_ok=True)

    for i in range(4):
        res = runner.invoke(app, [
            "backup", "create",
            "--output-dir", str(backup_dir),
            "--db-path", seeded_db,
            "--retention-count", "2",
        ])
        assert res.exit_code == 0
        time.sleep(0.01)

    archives = list(backup_dir.glob("*.zip"))
    assert len(archives) == 2


def test_backup_external_sync_failure_preserves_local_archive(tmp_path, seeded_db):
    backup_dir = tmp_path / "backups_sync_fail"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Command that will fail with exit 1
    failing_cmd = 'python -c "import sys; sys.exit(1)"'

    res = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--external-sync-command", failing_cmd,
        "--json",
    ])
    assert res.exit_code == 0
    data = json.loads(res.stdout)
    assert data["external_sync_status"] == "failed"

    # Local archive must exist and verify successfully
    archive_path = str(backup_dir / f"{data['backup_id']}.zip")
    assert os.path.exists(archive_path)

    verify_res = runner.invoke(app, ["backup", "verify", archive_path])
    assert verify_res.exit_code == 0


def test_backup_subsecond_no_overwrite_and_retention(tmp_path, seeded_db, monkeypatch):
    """Test that multiple backups created within the same second do not collide or overwrite,
    and that retention policy correctly prunes the oldest."""
    backup_dir = tmp_path / "backups_subsecond"
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Freeze time to the exact same second for all calls
    frozen_second = 1710000000.0
    monkeypatch.setattr(time, "time", lambda: frozen_second)

    created_ids = []
    for i in range(3):
        res = runner.invoke(app, [
            "backup", "create",
            "--output-dir", str(backup_dir),
            "--db-path", seeded_db,
            "--json",
        ])
        assert res.exit_code == 0
        data = json.loads(res.stdout)
        created_ids.append(data["backup_id"])

    # All 3 backup IDs must be distinct despite the same timestamp
    assert len(set(created_ids)) == 3
    assert created_ids[0] == "kubeguard-backup-1710000000"
    assert created_ids[1] == "kubeguard-backup-1710000000-1"
    assert created_ids[2] == "kubeguard-backup-1710000000-2"

    # All 3 files must exist on disk and verify successfully
    archives = list(backup_dir.glob("*.zip"))
    assert len(archives) == 3
    for arch in archives:
        v_res = runner.invoke(app, ["backup", "verify", str(arch)])
        assert v_res.exit_code == 0

    # Now create a 4th backup with retention count 2
    res_ret = runner.invoke(app, [
        "backup", "create",
        "--output-dir", str(backup_dir),
        "--db-path", seeded_db,
        "--retention-count", "2",
        "--json",
    ])
    assert res_ret.exit_code == 0
    ret_data = json.loads(res_ret.stdout)
    assert ret_data["backup_id"] == "kubeguard-backup-1710000000-3"

    # Retention must have pruned the oldest, keeping exactly 2
    remaining_archives = sorted([p.name for p in backup_dir.glob("*.zip")])
    assert len(remaining_archives) == 2
    # The two most recent archives must be preserved
    assert "kubeguard-backup-1710000000-2.zip" in remaining_archives
    assert "kubeguard-backup-1710000000-3.zip" in remaining_archives

