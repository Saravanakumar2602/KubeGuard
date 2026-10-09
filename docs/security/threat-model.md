# KubeGuard Threat Model & STRIDE Analysis

## Overview
This document provides a STRIDE threat model analysis for KubeGuard AI across its trust boundaries, components, data flows, and external integrations.

---

## System Assets & Boundaries

1. **Prediction Service API & Worker**: Processes Prometheus metrics, computes risk scores, stores incidents.
2. **Persistence Backend**: SQLite / PostgreSQL database storing feature vectors, incidents, distributed locks, and model registry artifacts.
3. **Cluster Agent / Fleet Hub**: Syncs multi-cluster telemetry and model rollouts via HTTPS Bearer authentication.
4. **Remediation Executor**: Executes `restart`, `rollout_restart`, `pod_evict`, or `webhook` actions under strict safety limits.

---

## STRIDE Threat Matrix

| STRIDE Category | Threat Description | Mitigation in KubeGuard |
| :--- | :--- | :--- |
| **Spoofing** | Unauthorized agent impersonating Fleet Hub or cluster agent | Constant-time Bearer token verification (`secrets.compare_digest`), SHA-256 HMAC webhook signatures |
| **Tampering** | Modification of ML model binaries or fleet policy files | SHA-256 artifact checksum verification (`verify_artifact_integrity`), canonical policy hashing |
| **Repudiation** | Denying execution of auto-healing actions or model rollouts | `GovernanceAuditLogger` database audit trail recording every state change |
| **Information Disclosure** | Secret token or DB credential leakage in logs or responses | Secret redaction in `config.py` log summaries, diagnostic outputs, and API error tracebacks |
| **Denial of Service** | Oversized ML artifact or webhook payload memory exhaustion | `MAX_MODEL_SIZE_BYTES` (100MB payload cap), request timeouts, and rate limits |
| **Elevation of Privilege** | Container breakout or excessive Kubernetes API access | Non-root UID 10001 container execution, `allowPrivilegeEscalation: false`, dropped capabilities (`drop: [ALL]`), least-privilege RBAC |
