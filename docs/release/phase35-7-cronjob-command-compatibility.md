# KubeGuard AI — Phase 35.7: CronJob Command Compatibility Audit Report

**Evaluation Date:** 2026-10-12  
**Target Image Tag:** `kubeguard-prediction-service:v1.1.0-phase35`  
**Image ID:** `3d175fa0c013`  
**Image Digest:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`  
**Evaluation Scope:** Verification of CronJob command rendering against the packaged CLI argument parser, containerized end-to-end synthetic command drill, and automated regression testing.  
**Execution Status:** Zero registry push (`docker push`), zero live cluster modification (`helm upgrade`/`install`), zero database/PVC access.

---

## 1. Executive Summary & Verdict

Phase 35.7 audited the command and arguments rendered by the Helm CronJob template against the packaged CLI entry point in Docker image `kubeguard-prediction-service:v1.1.0-phase35` (ID `3d175fa0c013`).

### Key Findings:
1. **Parser & Template Agreement:** The Helm CronJob template (`helm/kubeguard/templates/backup-cronjob.yaml`) renders:
   ```bash
   python -m kubeguard_cli.main backup create --output-dir "/data/backups" --db-path "/data/kubeguard.db" --retention-count "7"
   ```
   Every argument matches the Typer parser options defined in `cli/kubeguard_cli/commands/backup.py` (`--output-dir`, `--db-path`, `--retention-count`).
2. **Phase 35.6 Documentation Clarification:** The apparent discrepancy noted in the task prompt originated from a descriptive text typo in the Phase 35.6 markdown report (which misquoted the command as `--backup-dir` and `--retention`), whereas the actual Helm chart template and CLI implementation were already aligned using `--output-dir` and `--retention-count`. The typo in the Phase 35.6 documentation has been corrected.
3. **Containerized End-to-End Command Drill:** The exact rendered CronJob command was executed inside the packaged container (`uid=10001:10001`) against a synthetic SQLite database in WAL mode. Backup archive creation, checksum verification, atomic database restoration (`PRAGMA quick_check;`), and retention pruning (retaining the 2 newest backups out of 3) all passed with 100% success.
4. **Automated Regression Test:** A new dedicated regression test (`test_17_cronjob_command_cli_argument_compatibility`) was added to `prediction-service/tests/test_disaster_recovery.py` to assert that future Helm template changes remain strictly compatible with the CLI options.

```
+-------------------------------------------------------------------------------+
|                             PHASE 35.7 VERDICT: PASS                          |
|  - Packaged CLI Parser: --output-dir, --db-path, --retention-count            |
|  - Rendered Helm CronJob: Matches 100% with zero argument drift              |
|  - Synthetic Container Execution: Exit Code 0, Backup & Restore Passed       |
|  - Retention Policy Pruning: Verified (pruned oldest of 3 backups)            |
|  - Non-Root Execution: Verified (uid=10001:gid=10001)                         |
|  - Regression Tests: 123 passed (28 DR + 21 Model Registry + 74 CLI)          |
|  - Helm Lint: 0 failed; CronJob disabled by default                           |
|  - Production Safety: Production PVC, cluster, and model 56 untouched         |
+-------------------------------------------------------------------------------+
```

---

## 2. Packaged CLI Options vs. Rendered CronJob Command

### 2.1 CLI Options Supported by the Packaged Image
Extracted from `docker run --rm kubeguard-prediction-service:v1.1.0-phase35 python -m kubeguard_cli.main backup create --help`:

```
Usage: python -m kubeguard_cli.main backup create [OPTIONS]

Create a verified ZIP backup package of KubeGuard database and model artifacts.

Options:
  --output-dir             -o  <str>  Directory where backup package ZIP is saved. [default: .]
  --db-path                    <str>  Path to SQLite database file (if using SQLite). [default: kubeguard.db]
  --retention-count            <int>  Number of recent backup archives to retain.
  --external-sync-command      <str>  Command template for syncing backup off-site (executed with shell=False).
  --json                              Output as JSON.
  --help                              Show this message and exit.
```

### 2.2 Rendered Helm CronJob Command
Extracted from `helm template kubeguard ./helm/kubeguard --set backup.cronjob.enabled=true`:

```yaml
            command:
            - python
            - -m
            - kubeguard_cli.main
            - backup
            - create
            - --output-dir
            - "/data/backups"
            - --db-path
            - "/data/kubeguard.db"
            - --retention-count
            - "7"
```

### 2.3 Argument-by-Argument Comparison Matrix

| Rendered CronJob Argument | Packaged CLI Option | CLI Match | Supported Semantics | Status |
|---|---|---|---|---|
| `python` | `python` | **EXACT** | Python 3.11 runtime executable | **PASS** |
| `-m kubeguard_cli.main` | `-m kubeguard_cli.main` | **EXACT** | Console / module entry point | **PASS** |
| `backup create` | `backup create` | **EXACT** | Subcommand routing | **PASS** |
| `--output-dir "/data/backups"` | `--output-dir` / `-o` | **EXACT** | Destination directory for backup zip files | **PASS** |
| `--db-path "/data/kubeguard.db"` | `--db-path` | **EXACT** | Source SQLite database file location | **PASS** |
| `--retention-count "7"` | `--retention-count` | **EXACT** | Number of recent archives to keep | **PASS** |
| `--external-sync-command <cmd>` | `--external-sync-command` | **EXACT** | Off-site sync hook (omitted when empty) | **PASS** |

**Conclusion:** No argument mismatch exists between the Helm template and the packaged CLI parser.

---

## 3. Synthetic Container Execution Results

An isolated synthetic test database was prepared in a disposable scratch directory (`kubeguard.db` in WAL mode, schema version 5, active model version 56, 10 feature records, 2 incident records, and model artifact BLOB).

### 3.1 Backup Creation Drill
Executed the exact rendered CronJob command inside the packaged container under non-root user `uid=10001:10001`:

```bash
docker run --rm --user 10001:10001 \
  -v "C:\Users\sarav\.gemini\antigravity-ide\brain\6aa37816-68e6-4389-b74d-d8b560fdce49\scratch\cronjob_compat_drill\data:/data" \
  kubeguard-prediction-service:v1.1.0-phase35 \
  python -m kubeguard_cli.main backup create \
    --output-dir /data/backups \
    --db-path /data/kubeguard.db \
    --retention-count 7
```

**Output:**
```
✓ Backup package successfully created!
Backup ID: kubeguard-backup-1791785699
Archive Path: /data/backups/kubeguard-backup-1791785699.zip
SHA-256 Checksum: 8c2d4cf521f87b0546465e01237f6f8c879a1cc3ca36ba75adaced776c665bd5
File Size: 2366 bytes
Schema Version: v5
Active Model Version: 56
```
- **Exit Code:** `0` (Success)

### 3.2 Backup Archive Verification Drill
```bash
docker run --rm --user 10001:10001 \
  -v "C:\Users\sarav\.gemini\antigravity-ide\brain\6aa37816-68e6-4389-b74d-d8b560fdce49\scratch\cronjob_compat_drill\data:/data" \
  kubeguard-prediction-service:v1.1.0-phase35 \
  python -m kubeguard_cli.main backup verify /data/backups/kubeguard-backup-1791785699.zip
```

**Output:**
```
✓ Backup archive integrity verified successfully!
Backup ID: kubeguard-backup-1791785699
Created At: 2026-10-12T06:14:59Z
App Version: v1.1.0-phase35
Schema Version: v5
Checksum: 8c2d4cf521f87b0546465e01237f6f8c879a1cc3ca36ba75adaced776c665bd5
```
- **Exit Code:** `0` (Success)
- Verified: Manifest metadata correctly reflects `App Version: v1.1.0-phase35`.

### 3.3 Atomic Restore & Database Integrity
Restored the archive to `/data/recovered.db`:
```bash
docker run --rm --user 10001:10001 \
  -v "C:\Users\sarav\.gemini\antigravity-ide\brain\6aa37816-68e6-4389-b74d-d8b560fdce49\scratch\cronjob_compat_drill\data:/data" \
  kubeguard-prediction-service:v1.1.0-phase35 \
  python -m kubeguard_cli.main backup restore /data/backups/kubeguard-backup-1791785699.zip \
    --db-path /data/recovered.db --force
```
- **Exit Code:** `0` (Success)

**Integrity Verification Queries (`PRAGMA quick_check;`):**
- `PRAGMA quick_check;` &rarr; `ok`
- `schema_version` &rarr; `5`
- `active_model` &rarr; `56`
- `feature_observations` count &rarr; `10`
- `incidents` count &rarr; `2`

### 3.4 Retention Policy Pruning
Tested retention behavior by executing additional backup runs with `--retention-count 2`:
- Run 1 created: `kubeguard-backup-1791785699.zip`
- Run 2 created: `kubeguard-backup-1791785741.zip`
- Run 3 created: `kubeguard-backup-1791785754.zip`
- **Result:** After Run 3, `kubeguard-backup-1791785699.zip` was automatically deleted. Only the 2 most recent archives (`1791785741` and `1791785754`) were retained in `/data/backups`.

---

## 4. Fixes & Regression Test Implementation

1. **Phase 35.6 Documentation Fix:** Corrected Section 4.3 of [`docs/release/phase35-6-publication-readiness.md`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/docs/release/phase35-6-publication-readiness.md) to accurately document `--output-dir` and `--retention-count`.
2. **New Regression Test:** Added [`test_17_cronjob_command_cli_argument_compatibility`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/tests/test_disaster_recovery.py#L574-L608) in `prediction-service/tests/test_disaster_recovery.py`. It:
   - Renders the Helm template with `backup.cronjob.enabled=true`.
   - Parses the CronJob manifest with PyYAML.
   - Asserts the entry point is `["python", "-m", "kubeguard_cli.main", "backup", "create"]`.
   - Asserts `--output-dir`, `--db-path`, and `--retention-count` are present.
   - Asserts non-existent flags (`--backup-dir`, `--retention`) are NOT present.
   - Invokes `CliRunner` with the rendered command arguments and verifies execution succeeds with exit code 0.

---

## 5. Helm Lint & Rendering Validation

1. **Helm Lint:**
   ```bash
   helm lint ./helm/kubeguard
   ```
   - **Exit Code:** `0` (1 chart(s) linted, 0 chart(s) failed).

2. **Default Rendering (`backup.cronjob.enabled=false`):**
   ```bash
   helm template kubeguard ./helm/kubeguard
   ```
   - CronJob is completely omitted.
   - Service remains strictly ClusterIP (no public exposure).
   - Safeguards remain enabled: `HEALING_ENABLED=false`, `HEALING_DRY_RUN=true`.

3. **Enabled Rendering (`backup.cronjob.enabled=true`):**
   ```bash
   helm template kubeguard ./helm/kubeguard --set backup.cronjob.enabled=true
   ```
   - Renders CronJob `kubeguard-backup` using image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`.
   - Mounts `kubeguard-pvc` with `subPath: data` at `/data`.
   - Runs with security context: `runAsUser: 10001`, `runAsNonRoot: true`.

---

## 6. Full Regression Test Summary

| Test Suite | Tests Run | Result | Duration |
|---|---|---|---|
| **Disaster Recovery** (`test_disaster_recovery.py`) | 28 | **28 Passed** | 20.19s |
| **Model Registry & Persistence** | 21 | **21 Passed** | 28.51s |
| **KubeGuard CLI** (`cli/kubeguard_cli/tests`) | 74 | **74 Passed** | 1.22s |
| **Total** | **123** | **123 Passed** | **49.92s** |

- `git diff --check`: Exit Code 0 (clean, no whitespace errors).

---

## 7. Safety Compliance Confirmation

- [x] No container image was pushed to GHCR or any remote registry.
- [x] No `helm install`, `upgrade`, or `uninstall` was executed.
- [x] Live Kubernetes cluster `kind-kubeguard` remains untouched.
- [x] Production database `/data/kubeguard.db` and PVC `kubeguard-pvc` remain untouched.
- [x] Active model version 56 was not modified or overwritten.
- [x] Healing safeguards remain disabled (`HEALING_ENABLED=false`) and dry-run active (`HEALING_DRY_RUN=true`).
- [x] Default backup CronJob remains disabled (`backup.cronjob.enabled=false`).

---

## 8. Remaining Release Blockers

1. **Live Off-Site DR Drill:** Genuine off-site upload/restore drill against cloud object storage (AWS S3, Azure Blob, or Google Cloud Storage) remains pending operator configuration of cloud credentials.
2. **Manual Operator Release Authorization:** Publication of image `v1.1.0-phase35` to GHCR and deployment of Helm chart `0.1.7` require explicit operator command.
