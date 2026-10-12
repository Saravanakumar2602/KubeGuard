# KubeGuard AI — Phase 35.5: Container Image Build & Isolated Verification Report

**Evaluation Date:** 2026-10-12  
**Target Image Tag:** `kubeguard-prediction-service:v1.1.0-phase35`  
**Base Image:** `python:3.11-slim`  
**Runtime User:** `uid=10001(kubeguard) gid=10001(kubeguard)`  
**Scope:** Local build and isolated container testing (strictly no registry push, no Kubernetes deployment, no live cluster mutation).

---

## 1. Executive Summary & Verdict

The container image `kubeguard-prediction-service:v1.1.0-phase35` was successfully built and verified in isolation. The image incorporates the Phase 35 backup engine (`backup_restore.py`), the `kubeguard-cli` package (`kubeguard_cli`), and all required dependencies (`typer`, `rich`, `scikit-learn`, `numpy`, `fastapi`, `kubernetes`).

A full synthetic disaster recovery drill (backup creation, manifest integrity check, SHA-256 verification, atomic restore, `PRAGMA quick_check;`, and corrupted archive rejection) was executed inside the built container and passed with 100% success.

**Final Verdict: PASS**  
**Readiness:** The container image is verified and ready for CI/CD publication upon operator authorization.

---

## 2. Image Build Metadata & Execution Details

### Build Invocation
```bash
docker build -t kubeguard-prediction-service:v1.1.0-phase35 -f prediction-service/Dockerfile .
```
- **Exit Code:** `0` (Success)
- **Image ID:** `451591002c73`
- **Digest:** `sha256:451591002c73183f6bf147f5e91e4b17175c611700e54e8a6dfceeab7c8cb86e`
- **Virtual Image Size:** `821 MB`
- **Base Image:** `docker.io/library/python:3.11-slim`

### Build Adjustments & Justified Changes
During pre-build inspection, the existing `prediction-service/Dockerfile` was found to copy only `collector-service/src`, `feature-service/src`, and `prediction-service/src`, omitting the CLI package and CLI dependencies (`typer`, `rich`). Two minimal, justified adjustments were made:
1. [`prediction-service/requirements.txt`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/requirements.txt): Added `typer>=0.12` and `rich>=13` to ensure pre-cached wheel installation during dependency resolution.
2. [`prediction-service/Dockerfile`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/Dockerfile):
   - Added `COPY cli /app/cli`.
   - Added `RUN pip install --no-cache-dir /app/cli` to build and register `kubeguard-cli-0.1.8`.
   - Updated `ENV PYTHONPATH="/app/collector-service/src:/app/feature-service/src:/app/prediction-service/src:/app/cli"`.

---

## 3. Image Content & Security Verification

All checks were executed via `docker run --rm` without connecting to the live cluster:

| Verification Item | Command Executed | Result | Status |
|---|---|---|---|
| **Non-Root Runtime User** | `docker run --rm kubeguard-prediction-service:v1.1.0-phase35 id` | `uid=10001(kubeguard) gid=10001(kubeguard)` | **VERIFIED** |
| **CLI Global Entry Point** | `docker run --rm kubeguard-prediction-service:v1.1.0-phase35 python -m kubeguard_cli.main --help` | Exit code 0, registered commands: `backup`, `healing`, `model`, `status`, `pods`, etc. | **VERIFIED** |
| **Backup Subcommands** | `docker run --rm kubeguard-prediction-service:v1.1.0-phase35 python -m kubeguard_cli.main backup --help` | Exit code 0, registered subcommands: `create`, `verify`, `restore`. | **VERIFIED** |
| **Backup Engine Presence** | Python import of `storage.backup_restore` inside container | Loaded from `/app/prediction-service/src/storage/backup_restore.py`, `BACKUP_FORMAT_VERSION=v1`. | **VERIFIED** |
| **Clean Filesystem** | Inspection of `/data` and `/app` for lingering databases or secrets | `/data` directory is clean and empty (`drwxr-xr-x 2 kubeguard kubeguard`). No baked-in `.db` files or secret keys. | **VERIFIED** |

---

## 4. Synthetic Backup & Restore Test Inside the Container

Using an isolated volume mount (`/drill`) mapped to a disposable host directory containing synthetic SQLite database `synthetic.db` (WAL mode, schema version 5, active model version 56, 10 feature records, 2 incident records, model artifact BLOB):

1. **Backup Creation**:
   ```bash
   docker run --rm -v ".../container_dr_drill:/drill" kubeguard-prediction-service:v1.1.0-phase35 \
     python -m kubeguard_cli.main backup create --db-path /drill/source/synthetic.db --output-dir /drill/backups --json
   ```
   - **Exit Code:** `0`
   - **Result:** Created `kubeguard-backup-1791783055.zip` (SHA-256: `af7ed471ceaab595290aa381c013704d8a4d5353b7ffe22abed285a0add5c029`, 2364 bytes).
2. **Archive Verification**:
   ```bash
   docker run --rm -v ".../container_dr_drill:/drill" kubeguard-prediction-service:v1.1.0-phase35 \
     python -m kubeguard_cli.main backup verify /drill/backups/kubeguard-backup-1791783055.zip --json
   ```
   - **Exit Code:** `0`
   - **Result:** `valid: true`, SHA-256 and manifest checksum match.
3. **Database Restoration**:
   ```bash
   docker run --rm -v ".../container_dr_drill:/drill" kubeguard-prediction-service:v1.1.0-phase35 \
     python -m kubeguard_cli.main backup restore /drill/backups/kubeguard-backup-1791783055.zip --db-path /drill/restored/recovered.db --force --json
   ```
   - **Exit Code:** `0`
   - **Result:** `success: true`.
4. **Data & Schema Integrity Audit**:
   - `PRAGMA quick_check;` returned `ok`.
   - `schema_versions` max version: `5` (matches source).
   - `active_model` version: `56` (matches source).
   - `feature_observations` record count: `10` (matches source).
   - `incidents` record count: `2` (matches source).
   - `model_artifacts` BLOB: `30` bytes (byte-for-byte identical to source).
5. **Corrupted Archive Rejection & Preservation**:
   - Verification of deliberately corrupted archive returned exit code `1`.
   - Restoration of corrupted archive returned exit code `1`.
   - Pre-existing target database `/drill/restored/recovered.db` remained uncorrupted with all 10 records preserved.

---

## 5. Local Regression Test Execution

All local test suites were re-run following the Dockerfile and requirements modifications:

| Test Suite | Command | Test Count | Result |
|---|---|---|---|
| **Disaster Recovery** | `python -m pytest prediction-service/tests/test_disaster_recovery.py -v` | 27 | **27 passed in 23.38s** |
| **Model Registry & Persistence** | `python -m pytest prediction-service/tests/test_model_registry_persistence.py prediction-service/tests/test_model_registry.py -v` | 21 | **21 passed in 30.43s** |
| **KubeGuard CLI** | `python -m pytest cli/kubeguard_cli/tests -v` | 74 | **74 passed in 1.15s** |
| **Git Diff Cleanliness** | `git diff --check` | - | **0 errors (clean)** |

---

## 6. Version Alignment & Chart Review

The newly verified image tag is:
`kubeguard-prediction-service:v1.1.0-phase35`

### Current Repository References Requiring Update
The Helm chart currently references the older Phase 34.4 image. The following files will require a reviewed update prior to deployment:
1. [`helm/kubeguard/Chart.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/Chart.yaml):
   - Current: `appVersion: "v1.1.0-phase34.4"`
   - Target: `appVersion: "v1.1.0-phase35"` (bump chart `version` from `0.1.6` to `0.1.7`).
2. [`helm/kubeguard/values.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/values.yaml):
   - Current: `image.tag: "v1.1.0-phase34.4"`
   - Target: `image.tag: "v1.1.0-phase35"`.
3. [`prediction-service/src/storage/backup_restore.py`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/src/storage/backup_restore.py):
   - Current default fallback: `"v1.1.0-phase34.4"`
   - Target default fallback: `"v1.1.0-phase35"`.

*(In strict adherence to instructions, these chart references were not modified automatically; they remain recorded here for explicit operator sign-off).*

---

## 7. Protected Production Resource Integrity

- **Kubernetes Context:** `kind-kubeguard` (Untouched)
- **Helm Release:** `kubeguard`, revision 15 (Untouched)
- **Deployed Image:** `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34.4` (Untouched, not retagged or replaced)
- **Production PVC:** `kubeguard-pvc` (Untouched)
- **Production Database:** `/data/kubeguard.db` (Untouched)
- **Active Model:** Version 56 (Untouched)
- **Healing Safeguards:** `HEALING_ENABLED=false`, `HEALING_DRY_RUN=true` (Preserved)
- **Image Registry:** Zero images were pushed to GHCR or external registries.

---

## 8. Remaining Release Blockers & Next Action

1. **Publish Container Image:** Authorize CI/CD release workflow or manual `docker push` to push `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35` to GHCR.
2. **Update Helm Chart Values:** Update `Chart.yaml` (`appVersion: v1.1.0-phase35`, `version: 0.1.7`) and `values.yaml` (`image.tag: v1.1.0-phase35`).
3. **Authorized Live DR Drill:** Execute the off-site recovery test with an approved staging cloud bucket.
4. **Deploy Backup CronJob:** Enable `backup.cronjob.enabled=true` via Helm upgrade on `kind-kubeguard`.
