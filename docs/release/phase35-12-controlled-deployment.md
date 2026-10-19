# KubeGuard AI — Phase 35.12: Controlled Deployment Report

**Deployment Date:** 2026-10-12  
**Target Cluster:** `kind-kubeguard` (Context: `kind-kubeguard`, Namespace: `kubeguard`)  
**Helm Release:** `kubeguard` (Upgraded from Revision 15 to Revision 17)  
**Deployed Image:** `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`  
**Image ID:** `sha256:3d175fa0c01327edbe3ce824e6c85b3868567abe2bc09bd874d629053909f464` (`3d175fa0c013`)  
**Remote Platform Digest (`linux/amd64`):** `sha256:e5195fcecbd4987d91e26c7fd5422e12371da665ed46fbcb1d66223873e70356`  
**Helm Chart Version:** `0.1.7` | **AppVersion:** `v1.1.0-phase35`  
**Active Model Version:** Version `56` (Preserved and serving)  
**Deployment Status:** Successfully Deployed and Validated  

---

## 1. Executive Summary & Verdict

Following explicit operator authorization to proceed with Phase 35 deployment (with acknowledgment that live off-site cloud DR sync remains pending), the controlled upgrade was executed against cluster `kind-kubeguard`.

### Key Outcomes:
1. **Pre-Upgrade Image Preload:** Container image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35` (ID `3d175fa0c013`) was loaded directly into Kind node `kubeguard-control-plane`, eliminating external pull latency and authentication overhead during rollout.
2. **Controlled Upgrade Executed:** Helm release `kubeguard` was upgraded to Chart `0.1.7` (`appVersion: v1.1.0-phase35`) via `helm upgrade kubeguard ./helm/kubeguard --namespace kubeguard --kube-context kind-kubeguard --set image.tag=v1.1.0-phase35`. The release reached status `deployed` at revision 17.
3. **Smooth Rollout & Health Verification:** The new pod `pod/kubeguard-74dc99486b-s4tl8` rolled out cleanly (1/1 Ready, 0 restarts). Querying `/health` returned `200 OK` with `status: healthy`, `worker: healthy`, and `model_version: 56`.
4. **Zero Startup Migrations / Zero Model Overwrites:** Logs confirmed that the database schema is at version 5 (`Current database schema version: 5 (Backend: sqlite)`), resulting in zero DDL executions. Startup routine `sync_active_model()` loaded active model version 56 from the registry (`Loaded active model version v56 from registry (source=historical, samples=5021)`) without retraining.
5. **Safeguards Enforced:** `HEALING_ENABLED=false`, `HEALING_DRY_RUN=true`, `backup.cronjob.enabled=false`. The backup CronJob remains absent from the cluster. Persistent volume claim `kubeguard-pvc` remains Bound (1Gi).

```
+-------------------------------------------------------------------------------+
|                       PHASE 35.12 DEPLOYMENT: PASS                            |
|  - Helm Release: kubeguard (Revision 17, Chart 0.1.7, v1.1.0-phase35)        |
|  - Running Pod: kubeguard-74dc99486b-s4tl8 (1/1 Ready, 0 Restarts)           |
|  - Container Image: ghcr.io/saravanakumar2602/...:v1.1.0-phase35             |
|  - Active Model: Version 56 (historical, 5021 samples) — PRESERVED & SERVING |
|  - Database Schema: Version 5 — No migrations executed                       |
|  - Persistence: kubeguard-pvc Bound, /data/kubeguard.db preserved            |
|  - Safeguards: Healing disabled (dry-run=true), Backup CronJob absent        |
|  - Remaining Blocker: Live off-site cloud DR drill pending cloud credentials |
+-------------------------------------------------------------------------------+
```

---

## 2. Pre-Upgrade Checks & Verification

Prior to executing live mutation, the following gates were revalidated:
- **Authorization:** Confirmed via operator prompt authorization.
- **Rollback Target:** Revision 15 (`v1.1.0-phase34.4`) identified and available in Helm history.
- **Image Preloading:** Image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35` preloaded to `kubeguard-control-plane` via `kind load docker-image`.
- **Helm Dry-Run:** Verified clean manifest delta with `--dry-run`.
- **Values Strategy:** Explicitly set `--set image.tag=v1.1.0-phase35` to override previous user-supplied value while preserving all base values from `helm/kubeguard/values.yaml`.

---

## 3. Actual Commands Executed

```powershell
# 1. Preload verified image into Kind cluster node
kind load docker-image ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35 --name kubeguard

# 2. Execute controlled Helm upgrade
helm upgrade kubeguard ./helm/kubeguard --namespace kubeguard --kube-context kind-kubeguard --set image.tag=v1.1.0-phase35

# 3. Wait for rollout completion
kubectl --context kind-kubeguard -n kubeguard rollout status deployment/kubeguard

# 4. Verify pod status
kubectl --context kind-kubeguard -n kubeguard get pods -o wide

# 5. Query read-only application health endpoint
kubectl --context kind-kubeguard -n kubeguard exec <new_pod> -- python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8000/health').read().decode())"

# 6. Verify startup logs
kubectl --context kind-kubeguard -n kubeguard logs <new_pod> -c prediction-service
```

---

## 4. Post-Upgrade Verification Evidence

### 4.1 Pod & Deployment Status
```text
NAME                         READY   STATUS    RESTARTS   AGE   IP            NODE                      NOMINATED NODE
kubeguard-74dc99486b-s4tl8   1/1     Running   0          18s   10.244.0.15   kubeguard-control-plane   <none>
```
- Deployment image: `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`
- Replicas: `1/1` Available, `1/1` Updated, `1/1` Ready.

### 4.2 Application Health & Model Version Query
Executing `GET http://localhost:8000/health` on the new pod produced:
```json
{
  "status": "healthy",
  "worker": "healthy",
  "model_source": "historical",
  "model_version": 56
}
```

### 4.3 Startup Logs Inspection
```text
2026-10-12 07:34:21,161 [INFO] kubeguard-api: Initializing PrometheusClient with URL: http://kube-prometheus-stack-prometheus.monitoring.svc:9090
2026-10-12 07:34:21,168 [INFO] kubeguard-storage-migrations: Current database schema version: 5 (Backend: sqlite)
2026-10-12 07:34:21,466 [INFO] kubeguard-api: KubeGuard Configuration Summary:
2026-10-12 07:34:21,466 [INFO] kubeguard-api:   Feature Store Path       : /data/kubeguard.db
2026-10-12 07:34:21,466 [INFO] kubeguard-api:   Model Path               : /data/kubeguard-isolation-forest.joblib
2026-10-12 07:34:21,466 [INFO] kubeguard-api:   Healing Enabled          : False (Dry-Run: True)
2026-10-12 07:34:21,468 [INFO] kubeguard-api: Model synchronization: Loading active version v56 from registry (In-memory: v0, fitted=False). Synchronizing...
2026-10-12 07:34:21,497 [INFO] kubeguard-model-store: Loaded active model version v56 from registry (source=historical, samples=5021)
2026-10-12 07:34:21,497 [INFO] kubeguard-api: Successfully synchronized in-memory model to active version v56.
2026-10-12 07:34:21,497 [INFO] kubeguard-worker: Monitoring worker started. Interval: 30.0s, Namespaces: ['demo', 'kubeguard-test']
INFO:     Application startup complete.
INFO:     10.244.0.1:52714 - "GET /ready HTTP/1.1" 200 OK
INFO:     10.244.0.1:58924 - "GET /health HTTP/1.1" 200 OK
```

### 4.4 Cluster Resources & Safeguards
- **PVC:** `persistentvolumeclaim/kubeguard-pvc` remains `Bound` to volume `pvc-60524669-e06f-4b1f-ac2f-398ce4dd2af8` (1Gi, age 60d).
- **Service:** `service/kubeguard` remains strictly `ClusterIP` on port 8000 (`10.96.162.253`). No public Ingress or NodePort exists.
- **CronJob:** Zero CronJob resources exist in namespace `kubeguard`.
- **Healing Safeguards:** `HEALING_ENABLED=false`, `HEALING_DRY_RUN=true`.
- **Metrics Scraping:** `GET /metrics HTTP/1.1 200 OK` actively served to Prometheus scraper (`10.244.0.11`).

---

## 5. Rollback Preparedness

In the event of an unexpected runtime failure, the release can be returned to Revision 15 immediately:
```bash
helm rollback kubeguard 15 --namespace kubeguard --kube-context kind-kubeguard
```
Revision 15 remains present in Helm history (`superseded`) and points to Phase 34.4 (`ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34.4`). Because schema version 5 was preserved without alteration, rollback requires no data migration or model reserialization.

---

## 6. Remaining Blockers & Next Actions

1. **Live Off-Site DR Drill Pending:**
   The backup engine, CLI, and staged restoration have been verified on synthetic databases. However, true cloud disaster recovery against live cloud object storage (AWS S3, Azure Blob, or Google Cloud Storage) remains pending operator configuration of cloud credentials.
2. **CronJob Activation:**
   The backup CronJob remains disabled (`backup.cronjob.enabled=false`). It should only be enabled in a subsequent phase after establishing cloud storage replication or explicit local backup rotation procedures.
