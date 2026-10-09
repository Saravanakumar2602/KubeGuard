# KubeGuard AI — Audit & Hardened Fix for SQLite Read-Only Database Crash

## 1. Audit Findings & Root Cause Confirmation

When deploying image tag `v1.1.0-phase34`, the application pod entered `CrashLoopBackOff` with:
```text
sqlite3.OperationalError: attempt to write a readonly database
```

### Empirical Root Cause:
- Persistent volume `/data` (PVC `kubeguard-pvc`) contained `/data/kubeguard.db` owned by `0:0` (`root:root`) with POSIX permissions `-rw-r--r--` (`644`).
- Container runtime user: `USER 10001:10001` (`runAsUser: 10001`, `runAsGroup: 10001`, `fsGroup: 10001`).
- **Failure Mechanism**: User `10001` only had read access (`r--`) on `/data/kubeguard.db` owned by root. When `SQLiteBackend` initialized `PRAGMA journal_mode=WAL;` and `MigrationManager` executed schema updates, SQLite failed with `attempt to write a readonly database`.

### Audit of Initial Fix & Hardening Improvements:
- **Error Suppression Defect**: The initial initContainer script executed `chown ... 2>/dev/null || true`. Using `|| true` swallowed permission repair failures! If `chown`/`chmod` failed, the initContainer exited with code `0` (success), hiding the failure until the main app container crashed.
- **Hardened Fix**: Removed `|| true` and error suppression. Configured `sh -e -c` execution so permission errors fail fast during initContainer execution.
- **Capability Scoping**: Restricted initContainer capabilities to only `CHOWN` and `FOWNER` necessary for changing file ownership/permissions.

---

## 2. Hardened Code Changes

1. **[`helm/kubeguard/templates/deployment.yaml`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/templates/deployment.yaml)**:
   ```yaml
   {{- if .Values.persistence.enabled }}
   initContainers:
   - name: init-volume-permissions
     image: "{{ .Values.image.repository }}:{{ .Values.image.tag }}"
     imagePullPolicy: {{ .Values.image.pullPolicy }}
     command:
     - sh
     - -e
     - -c
     - |
       if [ -d /data ]; then
         chown -R 10001:10001 /data
         chmod 775 /data
         find /data -type f -exec chmod 664 {} +
       fi
     securityContext:
       runAsUser: 0
       runAsNonRoot: false
       allowPrivilegeEscalation: false
       capabilities:
         drop:
         - ALL
         add:
         - CHOWN
         - FOWNER
     volumeMounts:
     - name: data-volume
       mountPath: /data
   {{- end }}
   ```

2. **[`prediction-service/src/storage/sqlite_backend.py`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/src/storage/sqlite_backend.py)**:
   - Validates write access on parent directory `db_dir` and database file `self.db_path`.
   - Raises a explicit `PermissionError` with process UID information if write access is denied.

3. **[`prediction-service/tests/test_storage_ha.py`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/tests/test_storage_ha.py)**:
   - Added unit test `test_sqlite_permission_error_raised_when_unwritable`.

---

## 3. Preserved Settings & Safety Invariants

- PVC `kubeguard-pvc` (Bound, capacity 1Gi) preserved.
- Existing database `historical/kubeguard.db` and model artifacts preserved intact.
- `HEALING_ENABLED=false` (Preserved)
- `HEALING_DRY_RUN=true` (Preserved)
- `MIN_TRAINING_SAMPLES=10` (Preserved)
- CPU-stress replicas: `0` (Preserved)

---

## 4. Rollout & Deployment Plan

```bash
# 1. Build Updated Image
docker build -t ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 -f prediction-service/Dockerfile .

# 2. Load Image into Kind Cluster
kind load docker-image ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 --name kubeguard

# 3. Helm Dry-Run Review
helm template kubeguard ./helm/kubeguard -n kubeguard --set image.tag=v1.1.0-phase34 --dry-run

# 4. Helm Deployment Command
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=v1.1.0-phase34
```

### Rollback Procedure
```bash
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=0.1.6
```
