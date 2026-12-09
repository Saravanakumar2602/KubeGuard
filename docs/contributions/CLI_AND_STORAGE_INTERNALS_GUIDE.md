# KubeGuard AI — CLI Internals & Storage Engine Reference

This reference documents the internal design of the **`kubeguard` CLI** ([`cli/kubeguard_cli/`](../../cli/kubeguard_cli/)) and the **Storage & Model Registry** layer ([`prediction-service/src/storage/`](../../prediction-service/src/storage/) and [`cli/kubeguard_cli/storage/`](../../cli/kubeguard_cli/storage/)).

---

## Table of Contents

1. [CLI Package Structure & Entry Points](#1-cli-package-structure--entry-points)
2. [CLI Transport & Subprocess Utilities](#2-cli-transport--subprocess-utilities)
3. [Database Backend Abstraction (`DatabaseBackend`)](#3-database-backend-abstraction-databasebackend)
4. [Artifact Store (`LocalArtifactStore` & DB Artifacts)](#4-artifact-store-localartifactstore--db-artifacts)
5. [Model Registry Lifecycle & Retention](#5-model-registry-lifecycle--retention)
6. [Backup & Restore Verification Workflow](#6-backup--restore-verification-workflow)

---

## 1. CLI Package Structure & Entry Points

Defined in [`cli/pyproject.toml`](../../cli/pyproject.toml) (`kubeguard-cli` v0.2.1):

- **Console Script Entry Point**: `kubeguard = "kubeguard_cli.main:app_entry"`
- **Python Compatibility**: `>=3.9`
- **Runtime Dependencies**: `typer>=0.12`, `rich>=13`, `requests>=2.31`
- **Dev Dependencies**: `pytest>=8`, `pytest-mock>=3`

### Global State & Option Resolution ([`main.py`](../../cli/kubeguard_cli/main.py))
Global flags are parsed in `@app.callback() global_options(...)` and stored in `main.state`:

| Flag | Env Var Fallback | Default | Usage |
| :--- | :--- | :--- | :--- |
| `--context` | `KUBEGUARD_CONTEXT` | `None` (current kubectl context) | Forwarded as `--context` / `--kube-context` to `kubectl` and `helm` |
| `--namespace`, `-n` | `KUBEGUARD_NAMESPACE` | `DEFAULT_NAMESPACE` (`kubeguard`) | Target namespace for Helm, port-forward, and API queries |
| `--release` (hidden) | — | `DEFAULT_RELEASE` (`kubeguard`) | Helm release name |
| `--token` | `KUBEGUARD_API_TOKEN` | `None` | Passed as `Bearer` / `X-API-Token` header on protected API calls |

---

## 2. CLI Transport & Subprocess Utilities

Located under [`cli/kubeguard_cli/utils/`](../../cli/kubeguard_cli/utils/):

### `PortForwardContext` ([`utils/portforward.py`](../../cli/kubeguard_cli/utils/portforward.py))
Allows CLI commands (`pods`, `incidents`, `diagnostics`, `model`, `healing`, `fleet`) to communicate securely with an internal `ClusterIP` service without exposing a public Ingress:

1. Allocates an OS-assigned ephemeral local TCP port on `127.0.0.1` via `_find_free_port()` unless `local_port` is explicitly overridden.
2. Spawns `kubectl [--context <ctx>] port-forward <target> <local>:<remote> -n <namespace>` as a managed `subprocess.Popen`.
3. Polls `127.0.0.1:<local_port>` every `0.2s` via `_wait_for_port()` up to `timeout` (default `15.0s`).
4. Guarantees subprocess cleanup (`terminate()` -> `wait(2.0)` -> `kill()`) on context exit via `_cleanup_process()`.

### `helm.py` & `kubectl.py` Wrappers
- [`utils/helm.py`](../../cli/kubeguard_cli/utils/helm.py): Provides `helm_exists()`, `helm_release_exists()`, `get_helm_values()`, and `helm_show_chart()` using `subprocess.run(..., capture_output=True, text=True)`.
- [`utils/kubectl.py`](../../cli/kubeguard_cli/utils/kubectl.py): Provides `kubectl_exists()`, `cluster_reachable()`, `get_current_context()`, `get_deployment()`, `get_pods()`, and `get_service()`.
- [`utils/output.py`](../../cli/kubeguard_cli/utils/output.py): Formats Rich tables, panels, and colorized risk badges (`LOW`, `MEDIUM`, `HIGH`).

---

## 3. Database Backend Abstraction (`DatabaseBackend`)

Defined in [`prediction-service/src/storage/database.py`](../../prediction-service/src/storage/database.py) and implemented by [`SQLiteBackend`](../../prediction-service/src/storage/sqlite_backend.py) and [`PostgresBackend`](../../prediction-service/src/storage/postgres_backend.py):

| Capability | `SQLiteBackend` | `PostgresBackend` |
| :--- | :--- | :--- |
| **Intended Scale** | Single replica (`REPLICA_COUNT=1`), local dev/Edge | Multi-replica HA (`REPLICA_COUNT > 1`), production |
| **Concurrency Guard** | `threading.Lock()` + WAL mode + `busy_timeout=5000` | `psycopg2.pool.ThreadedConnectionPool` |
| **Placeholder Syntax** | Native `?` | Automatic `?` → `%s` conversion in `_convert_query()` |
| **Row Return Shape** | `dict(row)` via `sqlite3.Row` | `dict(row)` via `psycopg2.extras.RealDictCursor` |
| **Distributed Locks** | Local/file `healing_locks` table | Atomic `INSERT ... ON CONFLICT DO UPDATE` |
| **Health Probe** | `SELECT 1` | `SELECT 1` |

---

## 4. Artifact Store (`LocalArtifactStore` & DB Artifacts)

Defined in [`prediction-service/src/storage/artifact_store.py`](../../prediction-service/src/storage/artifact_store.py):

- **Checksum Utility**: `compute_checksum(data: bytes)` returns full lowercase SHA-256 hex digest.
- **Interface (`ModelArtifactStore`)**:
  - `save_artifact(model_version, payload_bytes) -> checksum`
  - `get_artifact(model_version) -> (payload_bytes, checksum)`
  - `exists(model_version) -> bool`
  - `delete_artifact(model_version) -> bool`
- **Atomic Disk Writes (`LocalArtifactStore`)**:
  - Persists artifacts as `model-v<version>.joblib` using `<path>.tmp` + `os.replace()`.
  - Prevents partially written artifacts if the pod restarts mid-save.
- **Database Blob Store (`model_artifacts` table)**:
  - Stores `checksum` and binary `artifact_data` (`BLOB` on SQLite, `BYTEA` on PostgreSQL) keyed by `model_version` so multiple replicas can load identical artifacts.

---

## 5. Model Registry Lifecycle & Retention

Managed by `ModelRegistry` (`prediction-service/src/model_registry.py`) and backed by migrations `V2` and `V3`:

### Version Lifecycle States
```text
TRAINING RUN ──▶ CANDIDATE ──▶ VALIDATED / CANARY ──▶ ACTIVE ──▶ SUPERSEDED
                    │                                    │
                    └────── (fails evaluation) ──▶ REJECTED / ROLLED_BACK
```

1. **Registration**: Every new historical training run records metadata in `training_runs` (`run-<hex>`) and creates a `model_versions` row with `feature_schema_version`, `algorithm="IsolationForest"`, `contamination`, `random_state`, `artifact_checksum`, and `artifact_size`.
2. **Evaluation (`ModelEvaluator`)**: Compares candidate anomaly rate, baseline disagreement rate, and score distribution delta; persists outcomes in `model_evaluations`.
3. **Promotion & Rollback**:
   - Updates `active_model` singleton row (`id = 1`) and appends an immutable record to `model_governance_audit`.
   - `MonitoringWorker` detects the updated active version via `orchestrator.sync_active_model()` on all replicas.
4. **Retention Cleanup**:
   - Every `6` hours (`21600s`), `worker.py` calls `registry.purge_old_models(config.ml_keep_versions)` (default `5`) and increments `kubeguard_model_retention_purges_total`.

---

## 6. Backup & Restore Verification Workflow

`BackupRestoreEngine` ([`storage/backup_restore.py`](../../prediction-service/src/storage/backup_restore.py)) ensures backups are self-describing and tamper-evident:

1. **Integrity Pre-Check**: Executes `PRAGMA quick_check;` on SQLite before exporting data.
2. **Deterministic Serialization**: Exports every table row-by-row into JSON inside the archive, encoding binary `bytes` fields (`model_artifacts.artifact_data`) with `{"__bytes_base64__": ...}`.
3. **Checksum Manifest**: Computes streaming SHA-256 over `65536`-byte chunks and records `checksum_sha256`, `file_size_bytes`, `schema_version`, `active_model_version`, and per-table `table_counts` in `BackupMetadata`.
4. **Retention & Off-Site Sync**: Enforces `retention_count` inside `output_dir` and optionally triggers `external_sync_command` when configured.
5. **CLI Mirror**: [`cli/kubeguard_cli/storage/`](../../cli/kubeguard_cli/storage/) bundles the portable `BackupRestoreEngine`, `DatabaseBackend`, `MigrationManager`, `SQLiteBackend`, and `ArtifactStore` modules so `kubeguard backup create/verify/restore` operates directly against local or mounted storage volumes.
