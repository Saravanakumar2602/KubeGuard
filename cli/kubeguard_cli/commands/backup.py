"""kubeguard backup — create, verify, and restore KubeGuard database backups."""

from __future__ import annotations

import os
import sys
from typing import Optional

import typer

from kubeguard_cli.utils.output import console, print_error, print_json, print_table, print_success

backup_app = typer.Typer(
    name="backup",
    help="Create, verify, and restore KubeGuard database and ML model backups.",
    no_args_is_help=True,
)


@backup_app.command("create")
def create(
    output_dir: str = typer.Option(".", "--output-dir", "-o", help="Directory where backup package ZIP is saved."),
    db_path: str = typer.Option("kubeguard.db", "--db-path", help="Path to SQLite database file (if using SQLite)."),
    retention_count: Optional[int] = typer.Option(None, "--retention-count", help="Number of recent backup archives to retain."),
    external_sync: Optional[str] = typer.Option(None, "--external-sync-command", help="Command template for syncing backup off-site (executed with shell=False)."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Create a verified ZIP backup package of KubeGuard database and model artifacts."""
    try:
        try:
            from kubeguard_cli.storage.sqlite_backend import SQLiteBackend
            from kubeguard_cli.storage.backup_restore import BackupRestoreEngine
        except ImportError:
            from storage.sqlite_backend import SQLiteBackend
            from storage.backup_restore import BackupRestoreEngine

        backend = SQLiteBackend(db_path=db_path)
        engine = BackupRestoreEngine(backend=backend)

        zip_path, meta = engine.create_backup(
            output_dir=output_dir,
            retention_count=retention_count,
            external_sync_command=external_sync,
        )

        if as_json:
            print_json(meta.to_dict())
            return

        print_success("Backup package successfully created!")
        console.print(f"[bold]Backup ID:[/bold] {meta.backup_id}")
        console.print(f"[bold]Archive Path:[/bold] {zip_path}")
        console.print(f"[bold]SHA-256 Checksum:[/bold] {meta.checksum_sha256}")
        console.print(f"[bold]File Size:[/bold] {meta.file_size_bytes} bytes")
        console.print(f"[bold]Schema Version:[/bold] v{meta.schema_version}")
        console.print(f"[bold]Active Model Version:[/bold] {meta.active_model_version or 'None'}\n")

    except Exception as e:
        print_error(f"Failed to create backup package: {e}")
        sys.exit(1)


@backup_app.command("verify")
def verify(
    backup_path: Optional[str] = typer.Argument(None, help="Path to the backup ZIP file to verify."),
    archive: Optional[str] = typer.Option(None, "--archive", "-a", help="Path to the backup ZIP file to verify."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Verify SHA-256 checksum and package integrity of a backup archive."""
    target_archive = backup_path or archive
    if not target_archive:
        print_error("Missing backup archive path. Specify as positional argument or via '--archive'.")
        sys.exit(1)

    try:
        try:
            from kubeguard_cli.storage.sqlite_backend import SQLiteBackend
            from kubeguard_cli.storage.backup_restore import BackupRestoreEngine
        except ImportError:
            from storage.sqlite_backend import SQLiteBackend
            from storage.backup_restore import BackupRestoreEngine

        backend = SQLiteBackend(db_path=":memory:")
        engine = BackupRestoreEngine(backend=backend)

        is_valid, meta, message = engine.verify_backup(target_archive)

        if as_json:
            out = {
                "valid": is_valid,
                "message": message,
                "metadata": meta.to_dict() if meta else None,
            }
            print_json(out)
            if not is_valid:
                sys.exit(1)
            return

        if is_valid and meta:
            print_success("Backup archive integrity verified successfully!")
            console.print(f"[bold]Backup ID:[/bold] {meta.backup_id}")
            console.print(f"[bold]Created At:[/bold] {meta.created_at_iso}")
            console.print(f"[bold]App Version:[/bold] {meta.app_version}")
            console.print(f"[bold]Schema Version:[/bold] v{meta.schema_version}")
            console.print(f"[bold]Checksum:[/bold] {meta.checksum_sha256}\n")
        else:
            print_error(f"Backup verification failed: {message}")
            sys.exit(1)

    except Exception as e:
        print_error(f"Error reading backup archive: {e}")
        sys.exit(1)


@backup_app.command("restore")
def restore(
    backup_path: Optional[str] = typer.Argument(None, help="Path to the backup ZIP file to restore."),
    archive: Optional[str] = typer.Option(None, "--archive", "-a", help="Path to the backup ZIP file to restore."),
    db_path: str = typer.Option("kubeguard.db", "--db-path", help="Path to SQLite database file."),
    force: bool = typer.Option(False, "--force", help="Must be supplied to confirm explicit database restoration."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Restore database state and model artifacts from a verified backup package."""
    target_archive = backup_path or archive
    if not target_archive:
        print_error("Missing backup archive path. Specify as positional argument or via '--archive'.")
        sys.exit(1)

    if not force:
        print_error("Restore operation requires '--force' flag to explicitly confirm dataset overwrites.")
        sys.exit(1)

    try:
        try:
            from kubeguard_cli.storage.sqlite_backend import SQLiteBackend
            from kubeguard_cli.storage.backup_restore import BackupRestoreEngine
        except ImportError:
            from storage.sqlite_backend import SQLiteBackend
            from storage.backup_restore import BackupRestoreEngine

        backend = SQLiteBackend(db_path=db_path)
        engine = BackupRestoreEngine(backend=backend)

        success, message = engine.restore_backup(target_archive, force=True)

        if as_json:
            print_json({"success": success, "message": message, "target_db_path": db_path})
            if not success:
                sys.exit(1)
            return

        if success:
            print_success("Database restore completed successfully!")
            console.print(f"[dim]{message}[/dim]\n")
        else:
            print_error(f"Database restore failed: {message}")
            sys.exit(1)

    except Exception as e:
        print_error(f"Failed to restore database: {e}")
        sys.exit(1)
