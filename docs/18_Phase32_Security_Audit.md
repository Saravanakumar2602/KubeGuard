# KubeGuard Phase 32 Security Audit & Threat Matrix

## Executive Summary
This document establishes the security baseline and threat matrix for **KubeGuard Phase 32 — Security Hardening & Supply-Chain Validation**. The audit assesses API authentication, authorization, Kubernetes RBAC, container security contexts, secret protection, webhook remediation security, model deserialization boundaries, and supply-chain vulnerabilities across the KubeGuard platform.

---

## 1. Initial Test Baseline

- **Audit Date**: 2026-10-09
- **Total Baseline Tests**: 245
- **Passed**: 245
- **Failed**: 0
- **Pass Rate**: 100%

---

## 2. System Architecture & Trust Boundaries

```
                 ┌──────────────────────────────────────┐
                 │       KubeGuard Fleet Hub            │
                 │   (Policy & Rollout Control Plane)   │
                 └──────────────────┬───────────────────┘
                                    │
                                    │ HTTPS + Bearer Auth
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        Local Cluster Boundary                          │
│                                                                        │
│  ┌─────────────────────────┐         ┌──────────────────────────────┐  │
│  │ KubeGuard Prediction API│────────>│   SQLite / PostgreSQL DB     │  │
│  │ (Non-root UID 10001)    │         │ (Distributed Lock & Storage) │  │
│  └────────────┬────────────┘         └──────────────────────────────┘  │
│               │                                                        │
│               │ In-Cluster API                                         │
│               ▼                                                        │
│  ┌─────────────────────────┐         ┌──────────────────────────────┐  │
│  │ Kubernetes API Server   │         │ External Webhook Endpoint    │  │
│  │ (Least-Privilege RBAC)  │         │ (HTTPS + HMAC SHA-256)       │  │
│  └─────────────────────────┘         └──────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Audited Components & Threat Assessment

| Component | Target File / Asset | Evaluated Risks | Severity |
| :--- | :--- | :--- | :--- |
| **API Auth & Tokens** | `prediction-service/src/api.py`, `fleet/authorization.py` | Timing attack vulnerability on string comparison (`==` vs `secrets.compare_digest`) | **HIGH** |
| **Webhook Security** | `prediction-service/src/healing/webhook.py` | SSRF, non-HTTPS scheme execution, non-constant-time HMAC signature checks | **HIGH** |
| **Container Hardening**| `helm/kubeguard/templates/deployment.yaml` | Writable root filesystem, missing seccomp profile | **MEDIUM** |
| **Network Security** | `helm/kubeguard/templates/` | Missing NetworkPolicy manifests for isolating prediction pods | **MEDIUM** |
| **Model Deserialization**| `prediction-service/src/model_store.py` | Deserialization of unverified joblib/pickle binaries | **MEDIUM** |
| **Input Validation** | `prediction-service/src/api.py` | Path traversal or unvalidated model/incident query inputs | **LOW** |
| **Supply Chain** | `pyproject.toml`, Dockerfiles | Unlocked dependencies, missing Software Bill of Materials (SBOM) | **LOW** |

---

## 4. Audit Findings & Remediation Plan

### Finding SEC-01: Non-Constant-Time Token Verification (High)
- **Affected Files**: `prediction-service/src/api.py`, `prediction-service/src/fleet/authorization.py`
- **Impact**: Potential side-channel timing attack allowing token byte discovery.
- **Remediation**: Replace string equality `token == expected` with `secrets.compare_digest(token, expected)`.

### Finding SEC-02: Webhook Destination & Signature Hardening (High)
- **Affected Files**: `prediction-service/src/healing/webhook.py`, `config.py`
- **Impact**: Risk of SSRF or payload tampering if arbitrary HTTP URLs or forged signatures are accepted.
- **Remediation**:
  - Enforce HTTPS for production webhooks (allow HTTP explicitly for dev/test).
  - Use `secrets.compare_digest` for HMAC SHA-256 signature verification.
  - Implement request timeout and maximum payload response limits.

### Finding SEC-03: Container Security Context Hardening (Medium)
- **Affected Files**: `helm/kubeguard/templates/deployment.yaml`
- **Impact**: Potential container breakout if root filesystem is writable or seccomp is unconstrained.
- **Remediation**:
  - Enable `readOnlyRootFilesystem: true`.
  - Add `/tmp` and `/data` volume mounts (`emptyDir` or PVC).
  - Configure `seccompProfile: { type: RuntimeDefault }`.

### Finding SEC-04: Network Policy Isolation Overlay (Medium)
- **Affected Files**: `helm/kubeguard/templates/networkpolicy.yaml`
- **Impact**: Unrestricted pod-to-pod network access within the namespace.
- **Remediation**: Add optional `NetworkPolicy` template allowing only ingress on port 8000 and egress to Prometheus/Kubernetes API/PostgreSQL/Webhook.

### Finding SEC-05: Model Deserialization & File Size Safeguards (Medium)
- **Affected Files**: `prediction-service/src/model_store.py`
- **Impact**: Risk of arbitrary code execution from malicious or corrupt model files.
- **Remediation**:
  - Enforce strict SHA-256 integrity verification before joblib deserialization.
  - Reject model files exceeding maximum size limits (e.g. >100MB).
  - Enforce metadata schema compatibility checks.

### Finding SEC-06: Supply-Chain SBOM & Dependency Auditing (Low)
- **Affected Files**: `security/sbom/`, `pyproject.toml`
- **Impact**: Lack of visibility into third-party transitively imported dependencies.
- **Remediation**: Generate SPDX/CycloneDX format SBOM and document vulnerability scanning procedures.

---

## 5. Preserved Safety Invariants
All baseline Phase 30 & 31 safety defaults remain enforced:
- `healing.enabled = false`
- `healing.dryRun = true`
- `fleet.enabled = false`
- `rollout.autoPromotion = false`
