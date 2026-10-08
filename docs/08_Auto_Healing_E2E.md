# Auto-Healing Reliability & E2E Validation (Phase 21)

This document describes the End-to-End (E2E) testing framework, safety validation, RBAC security audit, and Kind cluster automation for KubeGuard AI's **RESTART_POD** auto-healing engine.

---

## 1. Overview & Architecture

KubeGuard AI's auto-healing engine operates on the closed-loop cycle:

$$\text{Predict} \longrightarrow \text{Decide} \longrightarrow \text{Heal} \longrightarrow \text{Verify} \longrightarrow \text{Record}$$

### Supported Remediation Action
- **`RESTART_POD`**: Safe pod deletion via official Kubernetes Python SDK (`CoreV1Api.delete_namespaced_pod`).

### Default Safety Settings
- `healing.enabled = false`
- `healing.dryRun = true`

---

## 2. E2E Test Workload & Environment

- **Dedicated Cluster**: `kubeguard-e2e` (Kind)
- **Target Namespace**: `kubeguard-e2e`
- **Manifest**: `kubernetes/manifests/e2e-healing-test.yaml`
- **Deployment**: `e2e-healing-test`
- **Label**: `app: kubeguard-e2e-healing`

---

## 3. E2E Test Suite Matrix (Tests A through J)

| Test ID | Test Name | Key Verification | Result |
| :--- | :--- | :--- | :--- |
| **Test A** | Dry Run Mode | `dryRun=true` logs recommendation; NO Kubernetes pod deletion (Pod UID remains identical). | **PASSED** |
| **Test B** | Active Healing | `dryRun=false` deletes pod; replacement pod ready; risk decreases; status `SUCCEEDED`. | **PASSED** |
| **Test C** | Healing Failure | Failed pod deletion/readiness timeout -> status `FAILED`; metric `failures_total` increments; no infinite loop. | **PASSED** |
| **Test D** | Cooldown Guard | Immediate second attempt on same workload -> BLOCKED by cooldown window (`300s`). | **PASSED** |
| **Test E** | Rate Limit | Attempts exceeding `maxActionsPerHour` -> BLOCKED by rate limiter. | **PASSED** |
| **Test F** | Excluded Namespaces | Incidents in `kube-system`, `monitoring`, `kubeguard` -> BLOCKED. | **PASSED** |
| **Test G** | Excluded Workloads | Workloads matching `excludedWorkloads` -> BLOCKED. | **PASSED** |
| **Test H** | Risk Threshold | `LOW` and `MEDIUM` risk -> BLOCKED; `HIGH` risk -> ALLOWED. | **PASSED** |
| **Test I** | Minimum Incident Age | Incident age < `minIncidentAgeSeconds` -> BLOCKED. | **PASSED** |
| **Test J** | Duplicate Attempt Guard | Active execution running for incident -> duplicate simultaneous attempt BLOCKED. | **PASSED** |

---

## 4. RBAC Audit & Security Validation

- **ServiceAccount**: `kubeguard-sa`
- **Allowed Verbs**: `["get", "list", "watch", "delete"]` on `["pods"]`
- **Denied Permissions**: Cluster-admin, node modification, secret access, deployment/namespace deletion.

---

## 5. Running E2E Tests Locally

### Quick Commands (Makefile)
```bash
# Bring up Kind cluster & deploy KubeGuard
make e2e-up

# Execute full E2E test suite
make e2e-test

# Tear down Kind cluster
make e2e-down
```

### Python Script Execution
```bash
python scripts/run_e2e.py
```

---

## 6. Continuous Integration (GitHub Actions)

E2E testing is automated in `.github/workflows/e2e.yml`:
- Triggered on PRs, pushes to `main`, and manual dispatch.
- Uses `helm/kind-action@v1.9.0` to provision a clean Kind cluster.
- Executes `test_auto_healing_e2e.py` and uploads diagnostics on failure.
