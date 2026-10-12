# KubeGuard AI — Phase 35: Automated Backup & Disaster Recovery

## 1. Overview & Architecture

Phase 35 provides an automated, consistent backup, retention, and disaster recovery mechanism for KubeGuard AI. It safeguards KubeGuard's SQLite database (`/data/kubeguard.db`), model registry metadata, active model artifact BLOBs (including model v56), schema migrations, and feature/incident observation state.

### Backup Architecture & Data Flow

```
+-------------------------------------------------------------------------------+
|                             Kubernetes Cluster                                |
|                                                                               |
|   +--------------------------+                 +--------------------------+   |
|   | kubeguard-backup-cronjob |                 |    kubeguard Deployment  |   |
|   | (CronJob: 0 2 * * *)     |                 |  (Prediction Service)    |   |
|   +------------+-------------+                 +------------+-------------+   |
|                |                                            |                 |
|                v                                            v                 |
|   +-----------------------------------------------------------------------+   |
|   |                         kubeguard-pvc (/data)                         |   |
|   |                                                                       |   |
|   |  +--------------------+        PRAGMA wal_checkpoint(FULL) + conn.backup()|   |
|   |  |   kubeguard.db     | <===================================+         |   |
|   |  +--------------------+                                               |   |
|   |                                                                       |   |
|   |  +-----------------------------------------------------------------+  |   |
|   |  | /data/backups/                                                  |  |   |
|   |  |   └── kubeguard-backup-YYYYMMDD-HHMMSS.zip                      |  |   |
|   |  +-----------------------------------------------------------------+  |   |
|   +------------------------------------+----------------------------------+   |
+----------------------------------------|--------------------------------------+
                                         |
                                         | externalSyncCommand Hook (Optional)
                                         v
                      +--------------------------------------+
                      | External Off-Site Storage            |
                      | (e.g. S3 / GCS / Azure Blob)         |
                      +--------------------------------------+
```

### Key Safety & Isolation Features
1. **SQLite WAL & Online Backup**: Employs `PRAGMA wal_checkpoint(FULL)` and SQLite's `conn.backup()` API to construct atomic, consistent database snapshots without interrupting active write operations.
2. **Atomic Zip Archive Packaging**: Creates a temporary archive (`.tmp`) containing `sqlite_dump.db`, model artifact BLOBs, schema version (`v5`), and `manifest.json`. Renames `.tmp` to `.zip` only after calculating SHA-256 checksums and verifying zip archive integrity.
3. **Retention Pruning**: Automatically retains up to `max_keep` backups (default: 7), while strictly protecting the latest known-good backup from deletion even if backup directory limits are exceeded.
4. **Staging Restore & Safety Guards**: Restores operate inside isolated temporary locations (`${target_db_path}.restore_staging`), verifying SQLite integrity (`PRAGMA quick_check;`) and model artifact SHA-256 matches before performing atomic atomic atomic database replacements.

---

## 2. Backup Format & Manifest Structure

Each backup is saved as a single ZIP archive containing:
- `sqlite_dump.db`: Full SQLite database snapshot containing tables (`schema_migrations`, `feature_observations`, `incident_logs`, `model_registry`, `model_artifacts`).
- `manifest.json`: Structured metadata containing cryptographic hashes, schema tags, application version, and model artifact inventory.
- `model_artifacts/`: (Optional) Disk artifact fallback files if stored outside database BLOBs.

### `manifest.json` Example
```json
{
  "backup_id": "kubeguard-backup-20261010-143000",
  "created_at": "2026-10-10T14:30:00.000000+00:00",
  "schema_version": "v5",
  "app_version": "1.1.0-phase34.4",
  "backup_format_version": "v1",
  "db_integrity_status": "ok",
  "db_sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
  "model_inventory": [
    {
      "model_version": 56,
      "checksum": "a8f5f167f44f4964e6c998dee827110c",
      "size_bytes": 1048576,
      "promoted": 1
    }
  ]
}
```

---

## 3. Helm Scheduling & Retention Configuration

The Helm chart provides configurable options for automated CronJob scheduling.

### `values.yaml` Configuration Block
```yaml
backup:
  dir: "/data/backups"
  retentionCount: 7
  cronjob:
    enabled: false  # Default disabled; set to true in production
    schedule: "0 2 * * *"  # Daily at 02:00 UTC
    concurrencyPolicy: Forbid
    successfulJobsHistoryLimit: 3
    failedJobsHistoryLimit: 5
    externalSyncCommand: ""  # e.g., "aws s3 cp {archive_path} s3://my-kubeguard-backups/"
    resources:
      requests:
        cpu: 50m
        memory: 64Mi
      limits:
        cpu: 200m
        memory: 256Mi
    securityContext:
      runAsNonRoot: true
      runAsUser: 10001
      allowPrivilegeEscalation: false
      readOnlyRootFilesystem: false
```

---

## 4. Manual CLI Operation

The `kubeguard` CLI (installed via `pip install ./cli`) provides subcommands for managing backups.

### CLI Syntax

#### Create Backup
```bash
# Basic local backup creation
kubeguard backup create --output-dir /data/backups --db-path /data/kubeguard.db

# Backup with custom retention limit and external sync hook
kubeguard backup create \
  --output-dir /data/backups \
  --db-path /data/kubeguard.db \
  --retention-count 7 \
  --external-sync-command "aws s3 cp {archive_path} s3://kubeguard-backups-bucket/" \
  --json
```

#### Verify Backup Archive
```bash
kubeguard backup verify /data/backups/kubeguard-backup-20261010-143000.zip --json
```

#### Restore Backup (Isolated Environment)
```bash
# Refuses to overwrite existing DB without --force
kubeguard backup restore /data/backups/kubeguard-backup-20261010-143000.zip \
  --db-path /tmp/isolated_recovery.db \
  --force
```

---

## 5. Recovery & Verification Procedures

### Verification Procedure
1. Check ZIP archive structure (`zipfile.is_zipfile`).
2. Read and validate `manifest.json` schema and version tags.
3. Compute SHA-256 digest of extracted `sqlite_dump.db` and compare against `db_sha256` in manifest.
4. Verify SQLite database integrity using `PRAGMA quick_check;`.
5. Check model artifact checksums against `model_inventory`.

### Isolated Disaster Recovery Procedure
1. Identify the target backup archive (e.g. `/data/backups/kubeguard-backup-XYZ.zip`).
2. Provision an isolated temporary database path (e.g. `/tmp/restored_test.db`).
3. Run `kubeguard backup restore <archive_path> --db-path /tmp/restored_test.db --force`.
4. Inspect restored database state:
   - Schema version (`SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1;`).
   - Active model metadata (`SELECT version, artifact_checksum FROM model_registry WHERE is_promoted = 1;`).
   - Feature and incident records count (`SELECT COUNT(*) FROM feature_observations;`).
5. Validate model loading via isolated test instance before applying to production paths.

---

## 6. RPO & RTO Objectives

| Metric | Target / Assumption | Status |
|--------|---------------------|--------|
| **Recovery Point Objective (RPO)** | **24 hours** (Default daily CronJob) / **1 hour** (High-frequency schedule) | Verified by design |
| **Recovery Time Objective (RTO)** | **< 5 minutes** (Unmeasured until live DR exercise) | Unmeasured (Local verification < 10s for 10MB DB) |

---

## 7. Known Limitations & Failure Domains

> [!WARNING]
> **PVC Failure Domain Limitation**:
> Backups written solely to `/data/backups` reside on the same Kubernetes `PersistentVolumeClaim` (`kubeguard-pvc`) as the active `/data/kubeguard.db`. While this protects against application-level database corruption or bad deployments, **it does NOT protect against PVC deletion, underlying disk failure, or storage provider data loss**.
> To achieve true disaster recovery against infrastructure loss, an `externalSyncCommand` (e.g., AWS S3, Google Cloud Storage, or off-site rsync) MUST be configured to copy archives to an independent failure domain.

---

## 8. Deployment & Rollback Plan

### Deployment Plan
1. Validate Helm rendering: `helm template kubeguard ./helm/kubeguard --set backup.cronjob.enabled=true`.
2. Apply Helm upgrade during maintenance window: `helm upgrade kubeguard ./helm/kubeguard --namespace kubeguard`.
3. Verify CronJob creation: `kubectl get cronjob kubeguard-backup -n kubeguard`.
4. Trigger manual test execution: `kubectl create job --from=cronjob/kubeguard-backup manual-backup-test -n kubeguard`.
5. Check job logs and verify backup creation in `/data/backups`.

### Rollback Plan
1. Disable CronJob via Helm: `helm upgrade kubeguard ./helm/kubeguard --set backup.cronjob.enabled=false -n kubeguard`.
2. Delete active backup jobs: `kubectl delete job manual-backup-test -n kubeguard`.
3. Database and application state remain unaffected since backup operations are strictly read-only relative to `/data/kubeguard.db`.

---

## 9. Independent Cloud Storage Architecture & Provider Evaluation

To overcome the PVC failure domain limitation, backups must be replicated to an independent object storage destination.

### Comparative Evaluation

| Criteria | Amazon S3 (Recommended) | Google Cloud Storage (GCS) | Azure Blob Storage |
|---|---|---|---|
| **Simplicity & Tooling** | Ubiquitous standard (`aws-cli`, `boto3`, `rclone`, MinIO-compatible) | `gcloud storage`, `gsutil`, GCS client libraries | `azcopy`, Azure CLI, Blob SDK |
| **Access Control** | IAM Roles for Service Accounts (IRSA), Pod Identity, scoped bucket policies | Workload Identity Federation for GKE | Microsoft Entra Workload ID for AKS |
| **Integrity Verification** | Native SHA-256 object checksums (`x-amz-checksum-sha256`) and ETag | CRC32c & MD5 hashes | MD5 Content-MD5 hashes |
| **Ransomware / Immutability** | S3 Object Lock (WORM: Compliance/Governance) & Bucket Versioning | Bucket Lock (Retention Policy) | Immutable Blob Storage with legal hold |
| **Encryption** | SSE-S3 (AES-256) or SSE-KMS with CMK; in-transit TLS 1.3 | Google-managed or CMEK; in-transit TLS 1.3 | Microsoft-managed or Customer-managed keys |
| **Portability** | Highest (compatible with MinIO, Cloudflare R2, Ceph, Backblaze B2) | Moderate (Google Cloud native) | Moderate (Azure native) |

**Recommendation**: **Amazon S3 (or S3-compatible API)** is selected as the primary independent destination due to its universal portability, native SHA-256 object checksum matching KubeGuard's manifest format, and minimal CLI footprint without proprietary SDK coupling.

### Least-Privilege IAM Policy Specification
```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "KubeGuardBackupUploadAndVerify",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:ListBucket"
      ],
      "Resource": [
        "arn:aws:s3:::kubeguard-offsite-backups",
        "arn:aws:s3:::kubeguard-offsite-backups/*"
      ]
    }
  ]
}
```

### Security, Injection Defense & Credential Redaction Architecture (Phase 35.3)

1. **Structured Subprocess Execution (`shell=False`)**:
   - The backup engine strictly forbids arbitrary shell execution. External sync commands are tokenized into argument vectors (`argv`) using `shlex.split(command_template, posix=(os.name != 'nt'))` and executed via `subprocess.run(argv, shell=False)`.
   - The `{archive_path}` and `{backup_file}` placeholders are substituted directly into token strings, preventing OS command injection (CWE-78). File paths containing spaces, quotes, shell metacharacters (`;`, `&`, `|`, `$()`, backticks), or Unicode characters are passed to the executable as literal path strings without shell evaluation.

2. **Automated Multi-Pattern Credential Redaction**:
   - The backup engine scrubs all log streams, command previews, and subprocess `stderr` outputs using `_redact_sensitive_strings()`.
   - Redaction patterns cover:
     - Basic Auth URLs (`://user:***@host`).
     - Bearer tokens (`Bearer ***`).
     - AWS AKIA access keys (`AKIA***`).
     - Cloud storage SAS / signed URLs (`?sig=***&token=***&sp=***`).
     - CLI flags and assignments (`--password=***`, `--token=***`, `--aws-secret-access-key=***`, `--secret-key=***`, `password=***`, `secret_key=***`).
   - *Limitation*: Pattern-based regex redaction serves as defense-in-depth, not a primary security boundary. Operators must provide credentials via Kubernetes Secrets or IRSA/Workload Identity rather than command-line arguments.

3. **Zero Credentials in Git / Helm**:
   - Never store AWS/GCP/Azure access keys or tokens in source code, Helm `values.yaml`, CLI arguments, or commit history.

4. **Failure Isolation & Local Archive Protection**:
   - Nonzero exit codes, missing cloud binaries (`FileNotFoundError`), and execution timeouts (default: 300s) mark `meta.external_sync_status = "failed"` without corrupting or deleting the verified local backup archive.
   - Repeated failed sync attempts leave existing local backups intact.

---

## 10. Future Authorized Off-Site Disaster Recovery Drill

> [!IMPORTANT]
> **STATUS: PENDING USER AUTHORIZATION & DRILL EXECUTION**
> The following 8-step manual procedure defines the protocol for a future authorized off-site recovery test. **No cloud upload, bucket creation, or live cluster mutation has been performed.**

### Phase 1: Local Backup Creation & Verification
1. Generate an isolated local backup package:
   ```bash
   python -m kubeguard_cli.main backup create \
     --output-dir /tmp/kubeguard-dr-drill \
     --db-path /data/kubeguard.db \
     --json
   ```
2. Verify package manifest and integrity:
   ```bash
   python -m kubeguard_cli.main backup verify /tmp/kubeguard-dr-drill/kubeguard-backup-XYZ.zip --json
   ```
   Record local `checksum_sha256` and archive file size.

### Phase 2: Off-Site Upload & Remote Verification
3. Upload archive to approved bucket using authenticated CLI:
   ```bash
   aws s3 cp /tmp/kubeguard-dr-drill/kubeguard-backup-XYZ.zip \
     s3://kubeguard-offsite-backups/dr-drills/kubeguard-backup-XYZ.zip
   ```
4. Confirm remote existence and verify remote SHA-256 checksum against local manifest:
   ```bash
   aws s3api head-object \
     --bucket kubeguard-offsite-backups \
     --key dr-drills/kubeguard-backup-XYZ.zip
   ```

### Phase 3: Isolated Recovery & Validation
5. On a clean, isolated staging machine (simulating complete cluster and PVC loss), download the archive:
   ```bash
   aws s3 cp s3://kubeguard-offsite-backups/dr-drills/kubeguard-backup-XYZ.zip \
     /tmp/isolated-recovery/kubeguard-backup-XYZ.zip
   ```
6. Restore into a newly provisioned temporary SQLite database:
   ```bash
   python -m kubeguard_cli.main backup restore \
     /tmp/isolated-recovery/kubeguard-backup-XYZ.zip \
     --db-path /tmp/isolated-recovery/restored.db \
     --force
   ```
7. Verify restored database health:
   - Check SQLite integrity: `PRAGMA quick_check;` returns `ok`.
   - Verify table counts match original counts.
   - Verify active model (version 56) metadata and artifact SHA-256 checksum match.
   - Test model deserialization and prediction scores.
8. Audit production environment (`kind-kubeguard`, `kubeguard-pvc`, `/data/kubeguard.db`, model version 56) to confirm zero modifications occurred.

