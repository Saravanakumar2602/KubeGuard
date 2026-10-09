# KubeGuard AI — Phase 34.3 Deployment Parity & Live Verification Plan

## 1. Stage A — Read-Only Preflight Audit Findings

- **Kubernetes Context**: `kind-kubeguard`
- **Target Cluster**: `kubeguard`
- **Namespace**: `kubeguard`
- **Application Deployment**: `kubeguard` (Service Port 8000 mapped to local `127.0.0.1:18000`)
- **Current Deployed Image**: `ghcr.io/saravanakumar2602/kubeguard-prediction-service:0.1.6`
- **Source Endpoint Status**: `/diagnostics` registered in [`prediction-service/src/api.py:L596`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/src/api.py#L596).
- **Unit Test Status**: [`prediction-service/tests/test_api.py`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/tests/test_api.py) contains `test_diagnostics_endpoint` (100% passing).
- **Safety Defaults**: Preserved (`healing.enabled: false`, `healing.dryRun: true`, `fleet.enabled: false`, `rollout.autoPromotion: false`, CPU-stress replicas: `0`).

---

## 2. Stage B & C — Traceable Image Build & Kind Load Plan

- **Repository**: `ghcr.io/saravanakumar2602/kubeguard-prediction-service`
- **New Traceable Tag**: `v1.1.0-phase34`
- **Build Command**:
  ```bash
  docker build -t ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 -f prediction-service/Dockerfile .
  ```
- **Kind Cluster Image Load Command**:
  ```bash
  kind load docker-image ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 --name kubeguard
  ```

---

## 3. Stage D — Proposed Helm Deployment Plan

### Proposed Command
```bash
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=v1.1.0-phase34
```

### Safety Invariants & Configuration Verification
- `replicaCount`: 1 (Unchanged)
- `image.pullPolicy`: `IfNotPresent` (Unchanged)
- `database`: SQLite persistent storage at `/data` (Preserved)
- `healing.enabled`: `false` (Preserved)
- `healing.dryRun`: `true` (Preserved)
- `fleet.enabled`: `false` (Preserved)
- `rollout.autoPromotion`: `false` (Preserved)

### Verification Commands (Post-Approval)
```bash
kubectl --context kind-kubeguard rollout status deployment/kubeguard -n kubeguard
curl http://127.0.0.1:18000/health
curl http://127.0.0.1:18000/diagnostics
```

### Rollback Procedure
If any health check or rollout step fails, execute immediate rollback to previous known-good release:
```bash
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=0.1.6
```
