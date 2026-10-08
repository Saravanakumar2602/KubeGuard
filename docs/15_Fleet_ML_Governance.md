# Fleet ML Model Distribution & Centralized Policy Governance

## Overview

KubeGuard Phase 29 extends the multi-cluster Fleet architecture from fleet observability to a secure, decentralized control plane for:

1. **Global Model Artifact Distribution**: Hub to agent model distribution with SHA-256 verification and compatibility checks.
2. **Progressive Model Rollouts**: Controlled progressive canary rollouts (Single Cluster, Canary, Progressive, All Clusters) with manual approval defaults.
3. **Shadow Candidate Isolation**: Candidate models run in `SHADOW` mode without influencing live production healing or risk scoring.
4. **Declarative Policy Governance**: Versioned, canonical SHA-256 checksummed declarative policies (`schema_version: 1`) enforcing strict schema validation and safety bounds.
5. **Desired vs Actual State Reconciliation**: Autonomous reconciliation engine detecting model and policy drift (`DRIFT`, `POLICY_DRIFT`, `PENDING_OFFLINE`).
6. **Local Cluster Safety Authority**: Fleet Hub controls **Desired State**; local Cluster Agents maintain final authority over safety limits and execution rules. Fleet Hub never executes remote `kubectl` or Kubernetes commands directly.

---

## Architectural Principles & Safety Boundaries

```
                    KUBEGUARD FLEET HUB
                            │
              ┌─────────────┴─────────────┐
              │                           │
        MODEL CONTROL               POLICY CONTROL
              │                           │
        ┌─────┼─────┐               ┌─────┼─────┐
        ▼     ▼     ▼               ▼     ▼     ▼
       A       B     C              A      B      C
       │       │     │              │      │      │
    Shadow  Shadow Shadow         Validate Validate Validate
       │       │     │              │      │      │
       ▼       ▼     ▼              ▼      ▼      ▼
    Canary  Canary Canary         Approved Approved Approved
       │       │     │              │      │      │
       └───────┴─────┘              └──────┴──────┘
              │                           │
              ▼                           ▼
          PROMOTION                   ACTIVATION
```

### Safety Authority Invariant
- **Hub Responsibility**: Manages desired global state (`model_version`, `policy_version`, target cluster assignments).
- **Agent Responsibility**: Enforces local safety checks (`SHA-256 integrity`, `schema_version`, local allowed actions, local rate limits).
- **No Remote Cluster Execution**: The Fleet Hub has NO direct Kubernetes access (`kubectl exec`, `pod evict`, etc.) on edge clusters. Edge agents fetch desired states and perform actions locally if approved by local safety policies.

---

## Centralized Model Distribution & Rollouts

### Database Migration V5 Tables
- `fleet_model_rollouts`: Rollout tracking (`SINGLE_CLUSTER`, `CANARY`, `PROGRESSIVE`, `ALL_CLUSTERS`).
- `fleet_model_cluster_state`: Per-cluster state machine (`AVAILABLE`, `DISTRIBUTING`, `RECEIVED`, `VALIDATED`, `SHADOW`, `CANARY`, `ACTIVE`, `REJECTED`, `FAILED`, `ROLLED_BACK`, `SUPERSEDED`, `PENDING_OFFLINE`, `DRIFT`).

### Rollout Strategies
- `SINGLE_CLUSTER`: Targeted single cluster deployment.
- `CANARY`: Initial deploy to 1 cluster for shadow evaluation before proceeding.
- `PROGRESSIVE`: Stage-gated rollout with approval checks.
- `ALL_CLUSTERS`: Fleet-wide rollout after validation.

---

## Declarative Policy Governance

### Policy Schema (`schema_version: 1`)
```json
{
  "policy_id": "global-healing-policy",
  "schema_version": 1,
  "healing": {
    "enabled": false,
    "dryRun": true,
    "cooldown": 300,
    "maxActionsPerHour": 3,
    "allowedActions": ["restart", "rollout_restart"]
  },
  "ml": {
    "retraining": { "enabled": false },
    "autoPromotion": false
  }
}
```

### Validation & Prohibited Actions
- **Allowed Healing Actions**: `restart`, `rollout_restart`, `evict`, `webhook`.
- **Prohibited Actions**: Any unapproved action strings (e.g. `kubectl_exec` or `shell`) are rejected immediately.
- **Bounds Checking**: Negative cooldowns or negative max actions per hour are rejected.
- **Local Bounds**: Agent compares proposed policy against immutable local limits. If local limit is exceeded, agent marks status `REJECTED`.

---

## CLI & REST API Commands

### CLI Model Commands
```bash
kubeguard fleet models
kubeguard fleet rollout-create 2 --strategy CANARY --clusters cluster-a
kubeguard fleet rollout-approve rollout-m-12345678
kubeguard fleet rollout-rollback cluster-a 1
```

### CLI Policy Commands
```bash
kubeguard fleet policy-list
kubeguard fleet policy-validate ./policy.json
kubeguard fleet policy-rollback global-healing-policy cluster-a 1
```

---

## Verification & Test Suite

The Phase 29 implementation is covered by unit, integration, and backup/restore tests:
- Total baseline & governance tests: **225 tests passing (0 failures)**.
- Database Schema Migration: **V5 Schema Migration**.
