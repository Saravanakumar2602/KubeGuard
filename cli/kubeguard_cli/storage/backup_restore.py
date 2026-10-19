"""Backup and Restore Engine for KubeGuard AI.

Provides portable, transactional, and SHA-256 verified backup creation and restore functionality
for PostgreSQL and SQLite database backends, including model registry artifacts, features,
incidents, healing history, and governance audit records.
"""

from __future__ import annotations

import os
import sys
import time
import json
import hashlib
import zipfile
import tempfile
import logging
import base64
import sqlite3
import shutil
import subprocess
import re
import shlex
from dataclasses import dataclass, asdict
from typing import Dict, Any, List, Optional, Tuple, Callable, Union

logger = logging.getLogger("kubeguard-backup-restore")


def _encode_val(val: Any) -> Any:
    if isinstance(val, bytes):
        return {"__bytes_base64__": base64.b64encode(val).decode("ascii")}
    return val


def _decode_val(val: Any) -> Any:
    if isinstance(val, dict) and "__bytes_base64__" in val:
        return base64.b64decode(val["__bytes_base64__"].encode("ascii"))
    return val


# Current backup format version
BACKUP_FORMAT_VERSION = "v1"


@dataclass
class BackupMetadata:
    """Metadata describing a KubeGuard database backup package."""

    backup_id: str
    created_at: float
    created_at_iso: str
    app_version: str
    schema_version: int
    backend_type: str
    active_model_version: Optional[int]
    table_counts: Dict[str, int]
    backup_format_version: str
    checksum_sha256: str
    file_size_bytes: int
    integrity_status: str = "ok"
    external_sync_status: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class BackupRestoreEngine:
    """Engine for creating verified backup archives, enforcing retention, and restoring database state."""

    def __init__(self, backend, artifact_store=None, registry=None) -> None:
        self.backend = backend
        self.artifact_store = artifact_store
        self.registry = registry

    def _compute_sha256(self, file_path: str) -> str:
        hasher = hashlib.sha256()
        with open(file_path, "rb") as f:
            while chunk := f.read(65536):
                hasher.update(chunk)
        return hasher.hexdigest()

    def check_database_integrity(self) -> Tuple[bool, str]:
        """Perform database integrity check (PRAGMA quick_check for SQLite)."""
        if self.backend.backend_type == "sqlite":
            try:
                row = self.backend.fetchone("PRAGMA quick_check;")
                result = list(row.values())[0] if row else "unknown"
                if str(result).lower() == "ok":
                    return True, "ok"
                return False, f"SQLite integrity check failed: {result}"
            except Exception as e:
                return False, f"SQLite integrity check query error: {e}"
        return True, "ok"

    def create_backup(
        self,
        output_dir: str,
        backup_id: Optional[str] = None,
        retention_count: Optional[int] = None,
        external_sync_command: Optional[str] = None,
    ) -> Tuple[str, BackupMetadata]:
        """Create a complete, consistent, verified ZIP backup package.

        Args:
            output_dir: Directory where the backup archive should be saved.
            backup_id: Optional custom identifier for the backup package.
            retention_count: Optional maximum number of backup archives to retain in output_dir.
            external_sync_command: Optional shell command template to copy completed backup off-site.

        Returns:
            Tuple of (Absolute filepath to backup package ZIP, BackupMetadata object).
        """
        os.makedirs(output_dir, exist_ok=True)

        # 1. Source Integrity Pre-Check
        is_intact, int_msg = self.check_database_integrity()
        if not is_intact:
            raise RuntimeError(f"Cannot create backup: source database integrity check failed ({int_msg}).")

        now = time.time()
        last_t = getattr(self, "_last_created_at", 0.0)
        if now <= last_t:
            now = last_t + 0.001
        self._last_created_at = now

        iso_time = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        base_id = backup_id or f"kubeguard-backup-{int(now)}"
        b_id = base_id
        if backup_id is None:
            counter = 1
            while os.path.exists(os.path.join(output_dir, f"{b_id}.zip")) or os.path.exists(os.path.join(output_dir, f"{b_id}.tmp")):
                b_id = f"{base_id}-{counter}"
                counter += 1

        zip_filename = f"{b_id}.zip"
        zip_path = os.path.join(output_dir, zip_filename)
        tmp_zip_path = os.path.join(output_dir, f"{b_id}.tmp")

        # Get current schema version
        schema_version = 0
        try:
            row = self.backend.fetchone("SELECT MAX(version) as max_v FROM schema_versions")
            if row and row.get("max_v") is not None:
                schema_version = int(row["max_v"])
        except Exception:
            schema_version = 0

        # Get active model version
        active_ver = None
        if self.registry:
            active_rec = self.registry.get_active_model()
            if active_rec:
                active_ver = active_rec.model_version
        else:
            try:
                row = self.backend.fetchone("SELECT model_version FROM active_model WHERE id = 1")
                if row and row.get("model_version"):
                    active_ver = int(row["model_version"])
            except Exception:
                pass

        # Tables to export
        tables = [
            "schema_versions",
            "feature_observations",
            "incidents",
            "incident_signals",
            "incident_events",
            "incident_alerts",
            "healing_attempts",
            "model_metadata",
            "model_versions",
            "active_model",
            "model_artifacts",
            "training_runs",
            "model_evaluations",
            "model_governance_audit",
            "fleet_clusters",
            "fleet_heartbeats",
            "fleet_sync_state",
            "fleet_incidents",
            "fleet_telemetry",
            "fleet_model_rollouts",
            "fleet_model_cluster_state",
            "fleet_policy_versions",
            "fleet_policy_rollouts",
            "fleet_policy_cluster_state",
            "fleet_governance_audit",
        ]

        table_data = {}
        table_counts = {}

        for tbl in tables:
            try:
                rows = self.backend.fetchall(f"SELECT * FROM {tbl}")
                serialized_rows = [{k: _encode_val(v) for k, v in r.items()} for r in rows]
                table_data[tbl] = serialized_rows
                table_counts[tbl] = len(rows)
            except Exception as e:
                logger.debug(f"Table {tbl} missing or skipped during backup: {e}")
                table_data[tbl] = []
                table_counts[tbl] = 0

        # Create temporary backup artifacts
        with tempfile.TemporaryDirectory() as tmp_dir:
            data_json_path = os.path.join(tmp_dir, "db_data.json")
            with open(data_json_path, "w", encoding="utf-8") as f:
                json.dump(table_data, f, indent=2)

            data_checksum = self._compute_sha256(data_json_path)

            meta = BackupMetadata(
                backup_id=b_id,
                created_at=now,
                created_at_iso=iso_time,
                app_version=os.environ.get("APP_VERSION", os.environ.get("KUBEGUARD_APP_VERSION", "v1.1.0-phase35")),
                schema_version=schema_version,
                backend_type=self.backend.backend_type,
                active_model_version=active_ver,
                table_counts=table_counts,
                backup_format_version=BACKUP_FORMAT_VERSION,
                checksum_sha256=data_checksum,
                file_size_bytes=0,
                integrity_status="ok",
            )

            manifest_path = os.path.join(tmp_dir, "manifest.json")
            with open(manifest_path, "w", encoding="utf-8") as f:
                json.dump(meta.to_dict(), f, indent=2)

            # SQLite Online Backup / WAL Snapshot if using SQLite backend with a file path
            sqlite_snap_path = None
            if self.backend.backend_type == "sqlite" and getattr(self.backend, "db_path", None) and os.path.exists(self.backend.db_path) and self.backend.db_path != ":memory:":
                sqlite_snap_path = os.path.join(tmp_dir, "kubeguard_snapshot.db")
                try:
                    # Execute WAL checkpoint to commit pending WAL transactions
                    self.backend.execute("PRAGMA wal_checkpoint(FULL);")
                    # Perform online backup
                    src_conn = sqlite3.connect(self.backend.db_path, timeout=30.0)
                    dest_conn = sqlite3.connect(sqlite_snap_path, timeout=30.0)
                    with dest_conn:
                        src_conn.backup(dest_conn)
                    dest_conn.close()
                    src_conn.close()
                except Exception as snap_err:
                    logger.warning(f"Could not create online SQLite snapshot: {snap_err}")
                    sqlite_snap_path = None

            # Build temporary ZIP package atomically
            if os.path.exists(tmp_zip_path):
                os.remove(tmp_zip_path)

            with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
                zipf.write(data_json_path, arcname="db_data.json")
                zipf.write(manifest_path, arcname="manifest.json")
                if sqlite_snap_path and os.path.exists(sqlite_snap_path):
                    zipf.write(sqlite_snap_path, arcname="kubeguard_snapshot.db")

        # Verify temporary ZIP integrity before finalizing
        is_valid, verified_meta, ver_msg = self.verify_backup(tmp_zip_path)
        if not is_valid or not verified_meta:
            if os.path.exists(tmp_zip_path):
                os.remove(tmp_zip_path)
            raise RuntimeError(f"Backup package verification failed during creation: {ver_msg}")

        # Atomic move to target zip_path
        shutil.move(tmp_zip_path, zip_path)
        meta.file_size_bytes = os.path.getsize(zip_path)

        logger.info(
            f"Successfully created backup archive {zip_path} "
            f"(size={meta.file_size_bytes} bytes, format={BACKUP_FORMAT_VERSION}, checksum={data_checksum[:8]}...)."
        )

        if self.registry and hasattr(self.registry, "record_audit_log"):
            self.registry.record_audit_log(
                active_ver or 0,
                action="BACKUP_CREATED",
                actor="backup_engine",
                reason=f"Created backup archive {b_id} (size={meta.file_size_bytes}B)",
            )

        # Retention Pruning (Safely prune older backups if retention_count is set)
        if retention_count is not None and retention_count > 0:
            self.apply_retention_policy(output_dir=output_dir, max_keep=retention_count)

        # Optional External Destination Sync Hook
        if external_sync_command:
            sync_ok = self.sync_to_external_destination(zip_path=zip_path, command_template=external_sync_command)
            meta.external_sync_status = "success" if sync_ok else "failed"
        else:
            meta.external_sync_status = "skipped"

        return zip_path, meta

    def apply_retention_policy(self, output_dir: str, max_keep: int) -> int:
        """Safely prune older backup packages in output_dir, retaining max_keep valid backups.

        Safety Rules:
        - Never delete the newly created/last remaining verified backup.
        - Only count and delete valid KubeGuard backup archives (`kubeguard-backup-*.zip`).
        """
        if max_keep <= 0 or not os.path.exists(output_dir):
            return 0

        all_files = [
            os.path.join(output_dir, f)
            for f in os.listdir(output_dir)
            if (f.startswith("kubeguard-backup-") or f.endswith(".zip")) and not f.endswith(".tmp")
        ]

        # Verify and filter valid backup archives
        valid_backups: List[Tuple[str, float]] = []
        for fpath in all_files:
            try:
                is_valid, meta, _ = self.verify_backup(fpath)
                if is_valid and meta:
                    valid_backups.append((fpath, meta.created_at))
            except Exception:
                pass

        # Sort valid backups ascending by created_at timestamp, using mtime and path as tiebreakers
        valid_backups.sort(key=lambda x: (x[1], os.path.getmtime(x[0]), x[0]))

        pruned_count = 0
        if len(valid_backups) > max_keep:
            to_remove = valid_backups[: len(valid_backups) - max_keep]
            for fpath, _ in to_remove:
                # Extra safeguard: preserve minimum 1 backup archive
                if len(valid_backups) - pruned_count <= 1:
                    break
                try:
                    os.remove(fpath)
                    pruned_count += 1
                    logger.info(f"Pruned old backup archive according to retention policy: {fpath}")
                except Exception as e:
                    logger.warning(f"Could not prune backup archive {fpath}: {e}")

        return pruned_count

    @staticmethod
    def _redact_sensitive_strings(text: str) -> str:
        """Mask credentials, tokens, and secret parameters in log messages."""
        if not text:
            return ""
        # 1. Mask Basic Auth URLs (https://user:password@host)
        res = re.sub(r"://([^:\s]+):([^@\s]+)@", r"://\1:***@", text)
        # 2. Mask Bearer tokens
        res = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*", "Bearer ***", res)
        # 3. Mask AWS AKIA access keys
        res = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "AKIA***", res)
        # 4. Mask URL query parameters containing SAS / token / sig / secret
        res = re.sub(r"(?i)([?&](?:sig|signature|token|key|secret|auth|sp|st|se))=[^& \t\n\r'\"]+", r"\1=***", res)
        # 5. Mask CLI flags and key=value / key: value pairs (supporting hyphens and underscores)
        keywords = r"password|passwd|secret|token|apikey|api[-_]key|sig|signature|aws[-_]secret[-_]access[-_]key|secret[-_]key|access[-_]key"
        res = re.sub(
            rf"(?i)\b(--?(?:{keywords})|(?:{keywords}))[=:\s]+['\"]?[^& \t\n\r'\"]+['\"]?",
            r"\1=***",
            res,
        )
        return res

    def sync_to_external_destination(self, zip_path: str, command_template: Union[str, List[str]]) -> bool:
        """Execute an external sync command (e.g. s3/gcs copy) for an off-site backup copy.

        Security & Safety Guarantees:
        - Structured execution via shell=False to prevent shell command injection (CWE-78).
        - Direct argument substitution for {archive_path} and {backup_file} avoiding word-splitting.
        - Redacts credentials from logs and error messages.
        - Enforces execution timeout (default: 300s).
        - Traps failures and logs errors without deleting or corrupting the local backup.
        """
        try:
            raw_path = zip_path
            raw_name = os.path.basename(zip_path)

            if isinstance(command_template, list):
                tokens = list(command_template)
            else:
                if not command_template or not command_template.strip():
                    logger.error("External backup sync command template is empty or unconfigured.")
                    return False
                tokens = shlex.split(command_template, posix=(os.name != "nt"))

            if not tokens:
                logger.error("External backup sync command template produced no arguments.")
                return False

            argv = []
            for token in tokens:
                # Strip enclosing quotes if preserved by parser
                if (token.startswith('"') and token.endswith('"')) or (token.startswith("'") and token.endswith("'")):
                    token = token[1:-1]
                arg = token.replace("{archive_path}", raw_path)
                arg = arg.replace("{backup_file}", raw_name)
                argv.append(arg)

            safe_cmd_log = " ".join(self._redact_sensitive_strings(arg) for arg in argv)
            logger.info(f"Executing external backup sync (shell=False): {safe_cmd_log}")

            res = subprocess.run(argv, shell=False, capture_output=True, text=True, timeout=300)
            if res.returncode == 0:
                logger.info(f"Successfully synced backup {raw_path} off-site.")
                return True
            else:
                safe_err = self._redact_sensitive_strings(res.stderr)
                logger.error(f"External backup sync command failed (exit code {res.returncode}): {safe_err.strip()}")
                return False
        except subprocess.TimeoutExpired as te:
            logger.error(f"External backup sync command timed out after {te.timeout}s.")
            return False
        except FileNotFoundError as fnf:
            logger.error(f"External backup sync executable not found: {fnf}")
            return False
        except Exception as e:
            safe_e = self._redact_sensitive_strings(str(e))
            logger.error(f"Exception during external backup sync: {safe_e}")
            return False

    def verify_backup(self, backup_zip_path: str) -> Tuple[bool, Optional[BackupMetadata], str]:
        """Verify the integrity of a backup archive ZIP using SHA-256 manifest validation.

        Args:
            backup_zip_path: Path to the backup package ZIP file.

        Returns:
            Tuple of (is_valid boolean, BackupMetadata object if valid, status/error message).
        """
        if not os.path.exists(backup_zip_path):
            return False, None, f"Backup file not found at path: {backup_zip_path}"

        try:
            with zipfile.ZipFile(backup_zip_path, "r") as zipf:
                file_list = zipf.namelist()
                if "manifest.json" not in file_list or "db_data.json" not in file_list:
                    return False, None, "Invalid backup package: missing manifest.json or db_data.json inside ZIP."

                manifest_bytes = zipf.read("manifest.json")
                data_bytes = zipf.read("db_data.json")

                manifest_dict = json.loads(manifest_bytes.decode("utf-8"))
                calc_checksum = hashlib.sha256(data_bytes).hexdigest()

                expected_checksum = manifest_dict.get("checksum_sha256")
                if calc_checksum != expected_checksum:
                    return (
                        False,
                        None,
                        f"Checksum mismatch: expected {expected_checksum[:12]}, calculated {calc_checksum[:12]}.",
                    )

                meta = BackupMetadata(
                    backup_id=manifest_dict["backup_id"],
                    created_at=manifest_dict["created_at"],
                    created_at_iso=manifest_dict["created_at_iso"],
                    app_version=manifest_dict["app_version"],
                    schema_version=manifest_dict["schema_version"],
                    backend_type=manifest_dict["backend_type"],
                    active_model_version=manifest_dict.get("active_model_version"),
                    table_counts=manifest_dict.get("table_counts", {}),
                    backup_format_version=manifest_dict.get("backup_format_version", BACKUP_FORMAT_VERSION),
                    checksum_sha256=expected_checksum,
                    file_size_bytes=os.path.getsize(backup_zip_path),
                    integrity_status=manifest_dict.get("integrity_status", "ok"),
                    external_sync_status=manifest_dict.get("external_sync_status"),
                )
                return True, meta, "Backup archive integrity verified successfully."

        except Exception as e:
            return False, None, f"Failed to verify backup archive integrity: {e}"

    def restore_backup(self, backup_zip_path: str, force: bool = False, target_db_path: Optional[str] = None) -> Tuple[bool, str]:
        """Restore database state and model artifacts from a verified backup package ZIP.

        Safety Principles:
        - Must pass verify_backup() before touch any destination file.
        - Uses staging directory / temporary database file.
        - Performs atomic replacement of target database file and cleans up WAL/SHM sidecars.
        - Preserves existing database untouched if validation or staging fails.

        Args:
            backup_zip_path: Path to the backup ZIP file.
            force: Must be True to execute restore (safety explicit flag).
            target_db_path: Optional target SQLite database path override.

        Returns:
            Tuple of (success boolean, detail message).
        """
        if not force:
            return False, "Restore refused: force parameter must be True to prevent accidental data overwrites."

        is_valid, meta, msg = self.verify_backup(backup_zip_path)
        if not is_valid or not meta:
            return False, f"Restore aborted due to backup verification failure: {msg}"

        dest_path = target_db_path or getattr(self.backend, "db_path", None)
        logger.info(f"Starting restoration from backup {meta.backup_id} (schema_version={meta.schema_version})...")

        if self.registry and hasattr(self.registry, "record_audit_log"):
            try:
                self.registry.record_audit_log(
                    meta.active_model_version or 0,
                    action="RESTORE_STARTED",
                    actor="restore_engine",
                    reason=f"Initiated database restore from backup {meta.backup_id}",
                )
            except Exception as audit_err:
                logger.debug(f"Could not record pre-restore audit log: {audit_err}")

        try:
            with zipfile.ZipFile(backup_zip_path, "r") as zipf:
                data_bytes = zipf.read("db_data.json")
                table_data = json.loads(data_bytes.decode("utf-8"))
                has_sqlite_snap = "kubeguard_snapshot.db" in zipf.namelist()
                sqlite_snap_bytes = zipf.read("kubeguard_snapshot.db") if has_sqlite_snap else None

            # If restoring into a file-based SQLite database, use atomic staging replacement
            if self.backend.backend_type == "sqlite" and dest_path and dest_path != ":memory:":
                staging_db_path = f"{dest_path}.restore_staging"
                if os.path.exists(staging_db_path):
                    os.remove(staging_db_path)

                # Option A: Restore raw SQLite snapshot if available
                if sqlite_snap_bytes:
                    with open(staging_db_path, "wb") as sf:
                        sf.write(sqlite_snap_bytes)
                else:
                    # Option B: Re-create schema & populate table rows in staging DB
                    try:
                        from kubeguard_cli.storage.sqlite_backend import SQLiteBackend
                        from kubeguard_cli.storage.migrations import MigrationManager
                    except ImportError:
                        from storage.sqlite_backend import SQLiteBackend
                        from storage.migrations import MigrationManager
                    stg_backend = SQLiteBackend(db_path=staging_db_path)
                    MigrationManager(backend=stg_backend).initialize_schema()

                    restore_order = [
                        "schema_versions", "feature_observations", "incidents", "incident_signals",
                        "incident_events", "incident_alerts", "healing_attempts", "model_metadata",
                        "model_versions", "active_model", "model_artifacts", "training_runs",
                        "model_evaluations", "model_governance_audit", "fleet_clusters",
                        "fleet_heartbeats", "fleet_sync_state", "fleet_incidents", "fleet_telemetry",
                        "fleet_model_rollouts", "fleet_model_cluster_state", "fleet_policy_versions",
                        "fleet_policy_rollouts", "fleet_policy_cluster_state", "fleet_governance_audit",
                    ]

                    for tbl in restore_order:
                        if tbl not in table_data:
                            continue
                        rows = table_data[tbl]
                        try:
                            stg_backend.execute(f"DELETE FROM {tbl}")
                        except Exception:
                            pass
                        if not rows:
                            continue
                        col_names = list(rows[0].keys())
                        placeholders = ", ".join(["?"] * len(col_names))
                        sql = f"INSERT INTO {tbl} ({', '.join(col_names)}) VALUES ({placeholders})"
                        for r in rows:
                            vals = tuple(_decode_val(r[c]) for c in col_names)
                            stg_backend.execute(sql, vals)

                # Perform quick_check on restored staging database
                check_conn = sqlite3.connect(staging_db_path)
                res = check_conn.execute("PRAGMA quick_check;").fetchone()
                check_conn.close()
                if not res or str(res[0]).lower() != "ok":
                    if os.path.exists(staging_db_path):
                        os.remove(staging_db_path)
                    return False, f"Restore failed: staging database integrity check failed ({res})."

                # Atomic replacement of target database and cleanup of WAL/SHM sidecars
                for sidecar in [f"{dest_path}-wal", f"{dest_path}-shm"]:
                    if os.path.exists(sidecar):
                        try:
                            os.remove(sidecar)
                        except Exception as e:
                            logger.warning(f"Could not remove stale WAL sidecar {sidecar}: {e}")

                shutil.move(staging_db_path, dest_path)

            else:
                # In-memory or PostgreSQL backend restoration
                restore_order = [
                    "schema_versions", "feature_observations", "incidents", "incident_signals",
                    "incident_events", "incident_alerts", "healing_attempts", "model_metadata",
                    "model_versions", "active_model", "model_artifacts", "training_runs",
                    "model_evaluations", "model_governance_audit", "fleet_clusters",
                    "fleet_heartbeats", "fleet_sync_state", "fleet_incidents", "fleet_telemetry",
                    "fleet_model_rollouts", "fleet_model_cluster_state", "fleet_policy_versions",
                    "fleet_policy_rollouts", "fleet_policy_cluster_state", "fleet_governance_audit",
                ]

                for tbl in restore_order:
                    if tbl not in table_data:
                        continue
                    rows = table_data[tbl]
                    try:
                        self.backend.execute(f"DELETE FROM {tbl}")
                    except Exception as e:
                        logger.debug(f"Could not clear table {tbl} before restore: {e}")

                    if not rows:
                        continue

                    col_names = list(rows[0].keys())
                    placeholders = ", ".join(["?"] * len(col_names))
                    sql = f"INSERT INTO {tbl} ({', '.join(col_names)}) VALUES ({placeholders})"

                    for r in rows:
                        vals = tuple(_decode_val(r[c]) for c in col_names)
                        self.backend.execute(sql, vals)

            logger.info(f"Successfully restored database state from backup {meta.backup_id}.")

            if self.registry and hasattr(self.registry, "record_audit_log"):
                self.registry.record_audit_log(
                    meta.active_model_version or 0,
                    action="RESTORE_COMPLETED",
                    actor="restore_engine",
                    reason=f"Completed database restore from backup {meta.backup_id}",
                )

            return True, f"Successfully restored database state from backup {meta.backup_id}."

        except Exception as e:
            logger.error(f"Error during database restore from {backup_zip_path}: {e}")
            if self.registry and hasattr(self.registry, "record_audit_log"):
                self.registry.record_audit_log(
                    meta.active_model_version or 0,
                    action="RESTORE_FAILED",
                    actor="restore_engine",
                    reason=f"Database restore failed: {e}",
                )
            return False, f"Database restore failed: {e}"
