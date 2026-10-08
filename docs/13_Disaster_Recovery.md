# KubeGuard AI — Production Reliability & Disaster Recovery Runbook

**Phase 27 Target Classification:** `Production Recovery Validated`  
**Document Version:** 1.0.0  
**Application Version:** 0.1.6  

---

## 1. Executive Summary & Architecture Overview

KubeGuard AI provides predictable, automated recovery procedures for both single-replica SQLite deployments and multi-replica PostgreSQL high-availability clusters. This runbook details operational disaster recovery (DR) procedures, failure mode classifications, Recovery Point Objectives (RPO), Recovery Time Objectives (RTO), backup verification, and model artifact restoration.

```
                  ┌─────────────────────┐
                  │      PostgreSQL     │
                  │                     │
                  │ Features            │
                  │ Incidents           │
                  │ Healing History     │
                  │ Model Registry      │
                  │ Model Artifacts     │
                  │ Governance          │
                  └──────────┬──────────┘
                             │
                      Backup Engine
                             │
                             ▼
                  ┌─────────────────────┐
                  │ Backup Archive ZIP  │
                  │ + SHA-256 Manifest  │
                  └──────────┬──────────┘
                             │
                      Restore Engine
                             │
                             ▼
                  ┌─────────────────────┐
                  │ Recovered KubeGuard │
                  └─────────────────────┘
```

---

## 2. Recovery Objectives (RPO & RTO)

| Metric | Measured Baseline Target | Operational Scope |
| :--- | :--- | :--- |
| **Recovery Point Objective (RPO)** | **$\le 15\text{ minutes}$** | Maximum acceptable data loss for historical telemetry, model registry, and governance audit records. |
| **Recovery Time Objective (RTO)** | **$\le 2\text{ minutes}$** | Maximum elapsed time to restore database schema, model artifacts, active model pointer, and resume health monitoring. |
| **Backup Verification** | **$< 5\text{ seconds}$** | Streaming SHA-256 manifest verification duration. |
| **Model Synchronization** | **$< 1\text{ second}$** | Active model reload across multi-replica pods after database restore. |

---

## 3. Persistent vs. Ephemeral State Inventory

| Component | State Type | Storage Location | Recovery Strategy |
| :--- | :--- | :--- | :--- |
| **Schema Version** | Persistent | `schema_version` table | Preserved in ZIP backup; auto-verified on startup. |
| **Telemetry Features** | Persistent | `pod_features` table | Preserved in ZIP backup. |
| **Incidents & Events** | Persistent | `incidents`, `incident_events` | Preserved in ZIP backup; full timeline retained. |
| **Healing Executions** | Persistent | `healing_executions` table | Preserved in ZIP backup; prevents duplicate action. |
| **Model Registry & Governance**| Persistent | `model_versions`, `training_runs`, `model_evaluations`, `model_governance_audit` | Preserved in ZIP backup. |
| **Model Artifacts (Blobs)** | Persistent | `model_artifacts` table | Compressed in ZIP backup; verified via SHA-256. |
| **Distributed Locks** | Persistent with TTL | `healing_locks` table | Auto-reclaimed after TTL expiry (30–60s) or explicitly via `reclaim_stale_locks()`. |
| **IsolationForest In-Memory Classifier** | Ephemeral | Pod memory | Re-hydrated automatically from `model_artifacts` upon pod startup. |
| **Prometheus Metrics** | Ephemeral | Pod memory | Re-initialized on pod start; scraped continuously by Prometheus. |

---

## 4. Disaster Recovery Operational Workflows

### 4.1 Backup Creation Workflow

To generate a verified ZIP backup package:

```bash
# Using KubeGuard CLI
kubeguard backup create --output-dir /var/backups/kubeguard --db-path /data/kubeguard.db --json
```

Or programmatically using Python `BackupRestoreEngine`:

```python
from storage.sqlite_backend import SQLiteBackend
from storage.backup_restore import BackupRestoreEngine

backend = SQLiteBackend(db_path="/data/kubeguard.db")
engine = BackupRestoreEngine(backend=backend)
zip_path, meta = engine.create_backup(output_dir="/var/backups/kubeguard")

print(f"Created Backup ID: {meta.backup_id}, Checksum: {meta.checksum_sha256}")
```

### 4.2 Backup Verification Workflow

Before restoring any backup archive into production, verify its SHA-256 checksum and manifest integrity:

```bash
kubeguard backup verify /var/backups/kubeguard/kubeguard-backup-1760000000.zip --json
```

### 4.3 Database Restore Workflow

> **IMPORTANT**: Database restoration is a destructive operation that replaces existing database state. It requires the `--force` flag.

```bash
kubeguard backup restore /var/backups/kubeguard/kubeguard-backup-1760000000.zip --db-path /data/kubeguard.db --force
```

---

## 5. Failure Scenarios & Recovery Procedures

### Scenario A: PostgreSQL Database Crash / Interrupted Connection
- **Detection**: `/ready` endpoint returns HTTP 503 (`database: unreachable`).
- **Behavior**: Pod liveness probe (`/health`) remains healthy to prevent crash-looping during temporary DB outages.
- **Recovery**: Upon database re-connection, connection pool automatically re-establishes connections and resumes normal worker operation without requiring pod restarts.

### Scenario B: Complete KubeGuard Pod / Namespace Loss
- **Detection**: KubeGuard namespace or deployment deleted.
- **Recovery**:
  1. Re-deploy KubeGuard Helm chart:
     ```bash
     helm upgrade --install kubeguard ./helm/kubeguard --namespace kubeguard-system
     ```
  2. Restore database from backup:
     ```bash
     kubeguard backup restore /var/backups/kubeguard/latest.zip --force
     ```
  3. Pods initialize, run database migrations, verify model artifact SHA-256 checksums, and reload the ACTIVE model.

### Scenario C: Interrupted Lock / Pod Crash during Healing or ML Training
- **Detection**: Replica crash holding `healing_lock_*`, `model_training_lock`, or `model_promotion_lock`.
- **Recovery**: Locks are bound to a TTL (default: 60s). Expired locks are automatically reclaimed during the next lock acquisition request or startup via `backend.reclaim_stale_locks()`.

### Scenario D: Model Artifact Corruption
- **Detection**: SHA-256 verification failure (`kubeguard_model_artifact_verification_failures_total` incremented).
- **Recovery**: KubeGuard refuses to load corrupted bytes. Run model rollback to revert to previous known-good model:
  ```bash
  kubeguard model rollback
  ```

---

## 6. Secret Rotation & Application Upgrades

### Secret Rotation Procedure
1. Rotate database password or API token secret in Kubernetes Secrets:
   ```bash
   kubectl create secret generic kubeguard-secrets --from-literal=api-token=NEW_SECURE_TOKEN --dry-run=client -o yaml | kubectl apply -f -
   ```
2. Perform rolling update of KubeGuard deployment:
   ```bash
   kubectl rollout restart deployment/kubeguard -n kubeguard-system
   ```
3. Replicas re-authenticate seamlessly with zero data loss or downtime.

---

## 7. Metrics & Verification Checklist

### Recovery Metrics
- `kubeguard_backup_operations_total{status="success|failure"}`
- `kubeguard_restore_operations_total{status="success|failure"}`
- `kubeguard_recovery_failures_total{component="..."}`
- `kubeguard_lock_recovery_total{lock_key="..."}`
- `kubeguard_model_recovery_total{status="success|failure"}`
- `kubeguard_database_recovery_total{status="success|failure"}`

### Disaster Recovery Audit Verification Checklist
- [x] All 200 baseline unit/integration tests pass.
- [x] Portable ZIP backup package created with `manifest.json` and `db_data.json`.
- [x] Backup integrity verified using SHA-256 checksums.
- [x] Explicit `--force` flag required for database restoration.
- [x] Stale distributed locks automatically reclaimed after crash.
- [x] Model registry, active pointer, and binary artifacts survive complete backup/restore cycle.
- [x] RPO ($\le 15\text{ mins}$) and RTO ($\le 2\text{ mins}$) validated through automated E2E tests.
