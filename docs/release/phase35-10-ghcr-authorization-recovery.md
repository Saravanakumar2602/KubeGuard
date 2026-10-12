# KubeGuard AI — Phase 35.10: GHCR Authorization Recovery & Publication Report

**Publication Date:** 2026-10-12  
**Target Registry:** GitHub Container Registry (`ghcr.io`)  
**Published Image Reference:** `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`  
**Local Image Tag:** `kubeguard-prediction-service:v1.1.0-phase35`  
**Verified Local Image ID:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464` (`3d175fa0c013`)  
**Remote OCI Index Digest:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`  
**Remote Platform Manifest Digest (`linux/amd64`):** `sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356`  
**Config Descriptor Digest:** `sha256:239a0fe9197cdf728b819b999b1836ed344dbacfc230c2b793abee4714688f5d`  
**Execution Scope:** GHCR authentication with package-scoped PAT via STDIN, tagging and publication of image `v1.1.0-phase35`, remote manifest inspection, and production safeguard preservation.  
**Execution Status:** Published to GHCR and verified remotely; zero live cluster mutations (`helm upgrade`/`install`), zero database/PVC access.

---

## 1. Executive Summary & Verdict

Phase 35.10 successfully recovered authorization and published the verified KubeGuard Phase 35 container image to the GitHub Container Registry (`ghcr.io`).

1. **Pre-Publication Integrity Verification: PASSED**
   - Local Docker image `kubeguard-prediction-service:v1.1.0-phase35` was verified against its exact build ID `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`.
   - Non-root user `10001:10001`, `linux/amd64` architecture, and CLI entry points were confirmed.
   - Release metadata in Helm Chart `0.1.7` (`appVersion: v1.1.0-phase35`), values tag `v1.1.0-phase35`, and `backup.cronjob.enabled: false` were confirmed intact.

2. **Secure Authentication: PASSED**
   - Authenticated to `ghcr.io` using the newly supplied GitHub classic PAT with `write:packages` scope passed securely through standard input (`--password-stdin`).
   - Zero credentials or tokens were logged, printed, or persisted to disk.

3. **Remote Publication: PASSED**
   - The image was tagged as `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35` and pushed via `docker push`.
   - All layers and the OCI image index were uploaded successfully (Exit Code 0).
   - Reported push digest: `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`.

4. **Remote Artifact Verification: PASSED**
   - Inspected remote manifest via `docker manifest inspect`.
   - Verified that the remote tag exists and serves platform `linux/amd64` (`sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356`).
   - Remote config and layer digests match the exact local build.

5. **Production Safeguards: PRESERVED**
   - Production cluster `kind-kubeguard` remains untouched on Helm release revision 15 running `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34.4`.
   - Database `/data/kubeguard.db`, PVC, and active model version 56 remain untouched.

```
+-------------------------------------------------------------------------------+
|                             PHASE 35.10 VERDICT: PASS                         |
|  - Published Image: ghcr.io/saravanakumar2602/...:v1.1.0-phase35               |
|  - Local Image ID: 3d175fa0c013 (sha256:3d175fa0c013...)                      |
|  - Remote OCI Index Digest: sha256:3d175fa0c01327edbe3ce824e6c85b386856...    |
|  - Remote Platform Digest (amd64): sha256:e5195fcecbd4987d91e26c7fd5422...   |
|  - Platform Verified: linux/amd64                                             |
|  - Remote Manifest Inspection: Exit Code 0, Validated                         |
|  - Live Cluster State: Kind cluster, Helm rev 15, PVC, DB, Model 56 untouched |
|  - Remaining Blocker: Real off-site cloud DR drill pending operator cloud PAT |
+-------------------------------------------------------------------------------+
```

---

## 2. Verified Local Image Identity & Metadata

| Attribute | Verified Value | Verification Method |
|---|---|---|
| **Local Repository Tag** | `kubeguard-prediction-service:v1.1.0-phase35` | Local Docker Daemon |
| **Full Image ID** | `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464` | `docker inspect .Id` |
| **Short Image ID** | `3d175fa0c013` | Docker images table |
| **Virtual Image Size** | `820,596,590 bytes` (821 MB) | `docker inspect .Size` |
| **Platform** | `linux/amd64` | `docker inspect .Architecture` |
| **Runtime User** | `10001:10001` (`kubeguard`) | Container configuration |
| **CLI Availability** | `python -m kubeguard_cli.main --help` &rarr; Exit Code 0 | In-container execution |
| **Backup CLI Subcommands** | `create`, `verify`, `restore` &rarr; All Exit Code 0 | In-container execution |

---

## 3. Secure Authentication & Publication Execution

### 3.1 Authentication
The newly generated token with `write:packages` scope was passed directly to Docker via standard input without logging or storing:
```powershell
# [Token piped via standard input; variable cleared immediately]
<token> | docker login ghcr.io -u saravanakumar2602 --password-stdin
```
- **Result:** `Login Succeeded` (Exit Code 0).

### 3.2 Tagging
```bash
docker tag kubeguard-prediction-service:v1.1.0-phase35 \
  ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35
```
- **Result:** Exit Code 0. Tagged cleanly pointing to `3d175fa0c013`.

### 3.3 Publication Push
```bash
docker push ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35
```
- **Result:** Exit Code 0.
- **Push Output Summary:**
  ```text
  The push refers to repository [ghcr.io/saravanakumar2602/kubeguard-prediction-service]
  ...
  44136fa355b3: Pushed
  c77eaef503f4: Pushed
  0f752a1982d6: Pushed
  496c1a902b3a: Pushed
  a01dc04c80e6: Pushed
  c1e39a41f3fc: Pushed
  374fdba91045: Pushed
  4473cc8c122d: Pushed
  a6efcfabd703: Pushed
  963b7fdf9253: Pushed
  e689b36a688f: Pushed
  4f4fb700ef54: Pushed
  9642e2e25e6d: Pushed
  759a7f30c318: Pushed
  ecc510c1e359: Pushed
  250c74e9252c: Pushed
  v1.1.0-phase35: digest: sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464 size: 856
  ```

---

## 4. Remote Artifact Verification

### 4.1 Remote Manifest Inspection
```bash
docker manifest inspect ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35
```

**Returned Remote OCI Image Index:**
```json
{
   "schemaVersion": 2,
   "mediaType": "application/vnd.oci.image.index.v1+json",
   "manifests": [
      {
         "mediaType": "application/vnd.oci.image.manifest.v1+json",
         "size": 2955,
         "digest": "sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356",
         "platform": {
            "architecture": "amd64",
            "os": "linux"
         }
      },
      {
         "mediaType": "application/vnd.oci.image.manifest.v1+json",
         "size": 837,
         "digest": "sha256:8b9142d63fd6d215f2a0da855315fea8912f3bf1f764fc1489578980214c8918",
         "platform": {
            "architecture": "unknown",
            "os": "unknown"
         }
      }
   ]
}
```

### 4.2 Platform Manifest Inspection (`linux/amd64`)
```bash
docker manifest inspect ghcr.io/saravanakumar2602/kubeguard-prediction-service@sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356
```

**Returned Platform Manifest:**
- `schemaVersion`: 2
- `mediaType`: `application/vnd.oci.image.manifest.v1+json`
- `config.digest`: `sha256:239a0fe9197cdf728b819b999b1836ed344dbacfc230c2b793abee4714688f5d`
- `layers`: 14 compressed layer descriptors matching the local build layers exactly.

### 4.3 Digest Relationship & Distinction
- **Local Image ID / Remote Index Digest:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464`
- **Platform Manifest Digest (`linux/amd64`):** `sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356`
- **Config Descriptor Digest:** `sha256:239a0fe9197cdf728b819b999b1836ed344dbacfc230c2b793abee4714688f5d`

Both the top-level index and platform manifest are cryptographically linked and correspond to the exact local artifact.

---

## 5. Live Production Environment Safeguards (Intact)

Read-only inspection via `kubectl --context kind-kubeguard -n kubeguard` verified that live production workloads remain completely undisturbed:

- **Cluster Context:** `kind-kubeguard`
- **Namespace:** `kubeguard`
- **Helm Release:** `kubeguard` (Revision `15`, Chart `kubeguard-0.1.6`)
- **Active Deployment:** `kubeguard` (1/1 Ready, running image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34.4`)
- **Active Model:** Version `56`
- **Database & Storage:** `/data/kubeguard.db` and `kubeguard-pvc` untouched.
- **Safeguards Enforced:**
  - `HEALING_ENABLED=false`
  - `HEALING_DRY_RUN=true`
  - `backup.cronjob.enabled=false`

---

## 6. Remaining Release Blockers

1. **Pending Live Off-Site DR Drill:** Genuine off-site upload/restore drill against live cloud object storage (AWS S3, Azure Blob, or Google Cloud Storage) remains pending operator configuration of cloud credentials.
2. **Deployment Authorization Required:** Publication is complete, but updating the running release on `kind-kubeguard` requires a separate, explicit operator command.
