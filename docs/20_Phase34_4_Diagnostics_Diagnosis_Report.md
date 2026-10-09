# KubeGuard AI — Phase 34.4 Missing Diagnostics Deployment Diagnosis & Plan

## 1. Executive Summary & Root Cause Analysis

Phase 34.4 investigates why `GET /diagnostics` returns HTTP 404 (`{"detail":"Not Found"}`) on the live cluster endpoint `http://127.0.0.1:18000`.

### Evidence & Diagnosis
1. **Source Code Check**: `/diagnostics` is fully implemented in [`prediction-service/src/api.py:L596-L690`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/src/api.py#L596-L690).
2. **Unit Test Coverage**: `test_diagnostics_endpoint` is present and passing in [`prediction-service/tests/test_api.py:L144`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/prediction-service/tests/test_api.py#L144).
3. **Live Deployment State**: The live `kubeguard` Deployment in namespace `kubeguard` is running image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:0.1.6`.
4. **Root Cause**: The container image `0.1.6` currently running in the `kind-kubeguard` cluster is a historical image tag built before the `/diagnostics` route was registered in `api.py`. The updated code containing `/diagnostics` exists in the local source repository but has not yet been deployed to the cluster.

---

## 2. Helm Chart Schema & Value Mapping

- **Values File**: `helm/kubeguard/values.yaml`
- **Image Repository Key**: `image.repository` (Default: `ghcr.io/saravanakumar2602/kubeguard-prediction-service`)
- **Image Tag Key**: `image.tag` (Default: `"0.1.6"`)
- **Image Pull Policy**: `image.pullPolicy` (Default: `IfNotPresent`)
- **Deployment Template**: [`helm/kubeguard/templates/deployment.yaml:L42`](file:///c:/Saravanakumar%20G/Projects/Kubernets-cloud%20kyro/KubeGuard/helm/kubeguard/templates/deployment.yaml#L42) uses `"{{ .Values.image.repository }}:{{ .Values.image.tag }}"`.

---

## 3. Step-by-Step Traceable Rollout Plan

### Step A: Build Traceable Image
```bash
docker build -t ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 -f prediction-service/Dockerfile .
```

### Step B: Load Image into Kind Cluster
```bash
kind load docker-image ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase34 --name kubeguard
```

### Step C: Execute Helm Upgrade
```bash
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=v1.1.0-phase34
```

---

## 4. Safety-Setting Verification Matrix

| Setting | Chart Default / Expected Value | Purpose |
| :--- | :--- | :--- |
| `replicaCount` | `1` | Single pod deployment (Unchanged) |
| `healing.enabled` | `false` | Prevent automated pod deletions/evictions |
| `healing.dryRun` | `true` | Audit logging only |
| `fleet.enabled` | `false` | Disable multi-cluster fleet remediation |
| `rollout.autoPromotion` | `false` | Prevent automatic model promotion |
| `cpu-stress` replicas | `0` | Baseline CPU workload preserved |
| `database` | SQLite persistent DB `/data` | Preserve existing SQLite data & 5,021 feature records |

---

## 5. Post-Deployment Verification Commands

```bash
# 1. Rollout status
kubectl --context kind-kubeguard rollout status deployment/kubeguard -n kubeguard

# 2. Endpoint verification over port-forward 127.0.0.1:18000
curl http://127.0.0.1:18000/health
curl http://127.0.0.1:18000/ready
curl http://127.0.0.1:18000/metrics
curl http://127.0.0.1:18000/diagnostics
```

---

## 6. Rollback Procedure

If rollout fails or unexpected errors occur, revert immediately to the previous known-good release:

```bash
helm upgrade kubeguard ./helm/kubeguard -n kubeguard --set image.tag=0.1.6
```
