# KubeGuard AI — Phase 35.6: Release Metadata & Publication Readiness Report

**Evaluation Date:** 2026-10-12  
**Intended Release Version:** `v1.1.0-phase35`  
**Helm Chart Version:** `0.1.7` (appVersion: `v1.1.0-phase35`)  
**Container Image Repository:** `ghcr.io/saravanakumar2602/kubeguard-prediction-service`  
**Container Image Tag:** `v1.1.0-phase35`  
**Local Image Tag:** `kubeguard-prediction-service:v1.1.0-phase35`  
**Local Image ID:** `3d175fa0c013`  
**Local Image Digest:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`  
**Evaluation Scope:** Strictly local metadata alignment, Helm validation, regression test execution, and release readiness verification.  
**Execution Status:** Zero registry uploads (`docker push`), zero live cluster mutations (`helm upgrade`/`install`), zero database or PVC changes.

---

## 1. Executive Summary & Verdict

Phase 35.6 establishes complete metadata alignment across the Helm chart, Helm values, container entry points, and backup engine fallback configurations for KubeGuard AI. All artifacts now consistently reference `v1.1.0-phase35` (Helm Chart `0.1.7`).

The local container image was verified and rebuilt to incorporate the aligned fallback version metadata. Helm chart linting passed cleanly, and template rendering confirmed that the backup CronJob is safely disabled by default while rendering strictly compliant parameters when enabled. Full regression verification passed across 122 tests (27 disaster recovery, 21 model registry, 74 CLI) with zero failures.

```
+-------------------------------------------------------------------------------+
|                             PHASE 35.6 VERDICT: PASS                          |
|  - Metadata Aligned: Chart 0.1.7, appVersion v1.1.0-phase35, values.yaml tag  |
|  - Image Verified: ID 3d175fa0c013, Digest sha256:3d175fa0c013... (821 MB)   |
|  - Helm Lint: 0 errors, 0 warnings                                           |
|  - Regression Tests: 122 passed, 0 failed                                     |
|  - Status: Staged locally. Ready for manual publication upon authorization.  |
|  - Remaining Blocker: Real off-site cloud DR drill pending operator cloud setup.|
+-------------------------------------------------------------------------------+
```

---

## 2. Aligned Release Metadata

The following version references have been aligned across repository configurations:

| Component | File Path | Previous Value | New Value | Notes |
|---|---|---|---|---|
| **Helm Chart Version** | [`helm/kubeguard/Chart.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/Chart.yaml) | `0.1.6` | `0.1.7` | SemVer bumped for Phase 35 backup engine & CronJob |
| **Helm App Version** | [`helm/kubeguard/Chart.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/Chart.yaml) | `v1.1.0-phase34.4` | `v1.1.0-phase35` | Tracks core application release |
| **Helm Image Tag** | [`helm/kubeguard/values.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/values.yaml) | `v1.1.0-phase34.4` | `v1.1.0-phase35` | Aligned with deployment target |
| **Backup Engine Fallback** | [`prediction-service/src/storage/backup_restore.py`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/src/storage/backup_restore.py) | `v1.1.0-phase34.4` | `v1.1.0-phase35` | Fallback default; preserves env var precedence |
| **CLI Package Version** | `cli/pyproject.toml` | `0.1.8` | `0.1.8` | Unchanged (packaging covers all Phase 35 commands) |

### Version Precedence in Backup Manifests
In `prediction-service/src/storage/backup_restore.py`, the version stored in the backup manifest `manifest.json` dynamically respects runtime environment variables before falling back:
```python
app_version = os.environ.get("APP_VERSION", os.environ.get("KUBEGUARD_APP_VERSION", "v1.1.0-phase35"))
```
When deployed via Helm, if `APP_VERSION` is injected into the container, it will take precedence. If omitted, the fallback correctly defaults to `v1.1.0-phase35`.

---

## 3. Local Image Identity & Verification

### Image Attributes
- **Repository Tag:** `kubeguard-prediction-service:v1.1.0-phase35`
- **Target Remote Tag:** `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`
- **Image ID:** `3d175fa0c013`
- **Image Digest:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`
- **Virtual Image Size:** `821 MB`
- **Base OS / Python:** `Debian GNU/Linux 12 (bookworm)` / `Python 3.11.14`
- **Runtime User:** `uid=10001(kubeguard) gid=10001(kubeguard)`

### Image Rebuild Rationale
During Step 2 of Phase 35.6, the fallback version in `prediction-service/src/storage/backup_restore.py` was updated from `v1.1.0-phase34.4` to `v1.1.0-phase35`. To ensure the local Docker image precisely reflects this change, the container image was rebuilt using:
```bash
docker build -t kubeguard-prediction-service:v1.1.0-phase35 -f prediction-service/Dockerfile .
```
- Previous Image ID (Phase 35.5): `451591002c73`
- Current Image ID (Phase 35.6): `3d175fa0c013`

### Security & Integrity Verification
1. **No Embedded Database:** Inspected `/data` inside the image; directory is empty (`drwxr-xr-x 2 kubeguard kubeguard`). No production database `/data/kubeguard.db` is baked into the image.
2. **No Baked-in Credentials:** Working tree and container filesystem contain no secrets, API tokens, AWS credentials, or SSH keys.
3. **CLI & Engine Presence:** Entry points `python -m kubeguard_cli.main --help` and `storage.backup_restore` load cleanly inside the image.

---

## 4. Helm Configuration & Template Validation

### 4.1 Helm Lint
```bash
helm lint ./helm/kubeguard
```
- **Exit Code:** `0`
- **Result:** `1 chart(s) linted, 0 chart(s) failed`

### 4.2 Default Template Rendering (CronJob Disabled)
```bash
helm template kubeguard ./helm/kubeguard
```
- **Result:**
  - Backup CronJob is completely omitted from the rendered output.
  - Deployment `kubeguard-prediction-service` renders image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`.
  - Service exposes ClusterIP on port 8000 (no NodePort, LoadBalancer, or external exposure).
  - Healing safeguards are preserved: `HEALING_ENABLED=false`, `HEALING_DRY_RUN=true`.

### 4.3 Template Rendering with CronJob Enabled (Inspection Only)
```bash
helm template kubeguard ./helm/kubeguard --set backup.cronjob.enabled=true
```
- **Result:**
  - CronJob `kubeguard-backup` is rendered with `schedule: "0 2 * * *"`.
  - Image tag: `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`.
  - Container Command: `["python", "-m", "kubeguard_cli.main", "backup", "create", "--output-dir", "/data/backups", "--db-path", "/data/kubeguard.db", "--retention-count", "7"]`.
  - Security Context: `runAsUser: 10001`, `runAsGroup: 10001`, `runAsNonRoot: true`.
  - Resources: Requests `cpu: 50m`, `memory: 64Mi`; Limits `cpu: 200m`, `memory: 256Mi`.
  - Volume Mount: Mounted to `kubeguard-pvc` at `/data` (`subPath: data`).
  - Concurrency Policy: `Forbid`.

---

## 5. Regression Verification Results

All unit and integration suites were executed locally. Test results:

| Test Suite | Command | Tests Run | Passed | Failed | Duration |
|---|---|---|---|---|---|
| **Disaster Recovery** | `python -m pytest prediction-service/tests/test_disaster_recovery.py -v` | 27 | 27 | 0 | 19.62s |
| **Model Registry & Persistence** | `python -m pytest prediction-service/tests/test_model_registry_persistence.py prediction-service/tests/test_model_registry.py -v` | 21 | 21 | 0 | 28.51s |
| **KubeGuard CLI** | `python -m pytest cli/kubeguard_cli/tests -v` | 74 | 74 | 0 | 1.15s |
| **Total** | | **122** | **122** | **0** | **49.28s** |

**Whitespace & Git Check:**
```bash
git diff --check
```
- **Exit Code:** `0` (Clean, zero whitespace or formatting errors).

---

## 6. Publication Checklist & Release Commands

### 6.1 Future Publication Commands (**NOT EXECUTED**)

> [!IMPORTANT]
> The following commands represent the exact sequence to tag and publish the verified container image to the GitHub Container Registry. **THESE COMMANDS HAVE NOT BEEN EXECUTED** during Phase 35.6.

```bash
# -------------------------------------------------------------------------
# STEP 1: Tag verified image for GitHub Container Registry
# [NOT EXECUTED - REQUIRES OPERATOR AUTHORIZATION]
# -------------------------------------------------------------------------
docker tag kubeguard-prediction-service:v1.1.0-phase35 \
  ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35

# -------------------------------------------------------------------------
# STEP 2: Authenticate with GHCR (using secure personal access token)
# [NOT EXECUTED - REQUIRES OPERATOR AUTHORIZATION]
# -------------------------------------------------------------------------
# echo $CR_PAT | docker login ghcr.io -u saravanakumar2602 --password-stdin

# -------------------------------------------------------------------------
# STEP 3: Push image to GHCR
# [NOT EXECUTED - REQUIRES OPERATOR AUTHORIZATION]
# -------------------------------------------------------------------------
docker push ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35
```

### 6.2 Post-Publication Verification Steps
After executing publication under authorized supervision, perform the following verification:

1. **Remote Digest Verification:**
   Query the published remote digest and verify it matches the local digest:
   ```bash
   docker manifest inspect ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35
   ```
   Compare the resulting manifest config/layer digest against local digest:
   `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`
2. **Pull Verification in Kind Node:**
   Load or pull the image into the Kind cluster:
   ```bash
   kind load docker-image ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35 --name kind-kubeguard
   ```
3. **Staged Dry-Run Helm Upgrade:**
   Verify the Helm upgrade diff without mutating cluster resources:
   ```bash
   helm upgrade kubeguard ./helm/kubeguard --dry-run
   ```

---

## 7. Rollback Considerations & Contingency Plan

If any post-deployment anomalies arise following a future deployment:

1. **Helm Release Rollback:**
   The current live production release is at revision 15 running `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34.4`.
   ```bash
   helm rollback kubeguard 15
   ```
2. **Image Fallback:**
   The Phase 34.4 image (`v1.1.0-phase34.4`) remains pinned and untouched in both the local Docker store and GHCR.
3. **Database Compatibility:**
   Phase 35 does not modify SQLite schema version 5. Tables (`predictions`, `drift_records`, `model_registry`, `healing_actions`, `feature_records`) and active model version 56 are 100% backward-compatible with Phase 34.4.
4. **CronJob Disablement:**
   Default configuration guarantees `backup.cronjob.enabled=false`. If enabled during testing, setting it back to `false` terminates and cleans up CronJob schedules without touching the database.

---

## 8. Remaining Blockers & Next Actions

1. **Pending Live Off-Site DR Drill:**
   Although the local backup engine, CLI, and containerized synthetic restore are verified, an end-to-end off-site recovery drill against live cloud object storage (AWS S3, Azure Blob, or Google Cloud Storage) has not been performed. This is blocked pending operator provisioning of isolated cloud storage credentials.
2. **Explicit Operator Authorization Required:**
   No publication or deployment will occur without explicit user command.

---

## 9. Compliance & Safety Confirmation

- [x] No container image was pushed to GHCR or any remote registry.
- [x] No `helm install`, `upgrade`, or `uninstall` was executed.
- [x] The live Kubernetes cluster `kind-kubeguard` was not modified.
- [x] Production database `/data/kubeguard.db` and PVC `kubeguard-pvc` remain untouched.
- [x] Active model version 56 was not modified or overwritten.
- [x] Healing safeguards remain disabled (`HEALING_ENABLED=false`) with dry-run active (`HEALING_DRY_RUN=true`).
- [x] Default backup CronJob remains disabled (`backup.cronjob.enabled=false`).
- [x] No credentials or sensitive data are contained in this document.
