# KubeGuard AI — Centralized Model Registry & Distributed ML Lifecycle (Phase 25)

## Overview

In High Availability (HA) deployments with multiple KubeGuard replicas (e.g. 3 replicas behind a load balancer), maintaining model consistency across pods is critical. Prior to Phase 25, model metadata was persisted in PostgreSQL, but serialized Isolation Forest model artifacts (`.joblib` files) remained pod-local. This created distributed state drift where:
1. Replica 1 trained Model v12 while Replica 2 remained on Model v11.
2. Newly spawned or restarted pods lacked any model artifact.

Phase 25 introduces a **Centralized Model Registry** and **Database BLOB Artifact Store** that decouples model metadata from binary storage while guaranteeing cluster-wide model convergence, SHA-256 integrity verification, feature schema compatibility, atomic active promotion, and safe rollback.

---

## Key Architecture

```
                    ┌──────────────────────────────────┐
                    │       PostgreSQL / SQLite        │
                    │        Database Backend          │
                    └────────────────┬─────────────────┘
                                     │
               ┌─────────────────────┼─────────────────────┐
               │                     │                     │
      model_versions           active_model         model_artifacts
      (Immutable metadata)     (Singleton id=1)     (SHA-256 BLOB binaries)
               │                     │                     │
               └─────────────────────┼─────────────────────┘
                                     │
                                     ▼
                      Centralized Model Registry
                                     │
        ┌────────────────────────────┼────────────────────────────┐
        │                            │                            │
        ▼                            ▼                            ▼
   KubeGuard-1                  KubeGuard-2                  KubeGuard-3
(Worker / Sync)              (Worker / Sync)              (Worker / Sync)
```

### Components

1. **ModelRegistry**:
   Manages immutable model versions, metadata, state transitions, atomic promotions, and checksum verification.
   - `register_model()`: Serializes model payload, computes SHA-256 checksum, stores binary BLOB, and logs initial version metadata.
   - `promote_model()`: Transactionally promotes a validated version to `ACTIVE`, updating the `active_model` singleton table (`id=1`) and setting previous active models to `SUPERSEDED`.
   - `rollback_model()`: Safely reverts the active model pointer to a previous valid version without deleting superseding artifacts.

2. **ModelArtifactStore Abstraction**:
   - `DatabaseBlobStore`: Stores binary Joblib payloads directly in database `BYTEA` (PostgreSQL) or `BLOB` (SQLite) columns (`model_artifacts` table), making artifacts instantly accessible to all running cluster replicas without external object storage cloud dependencies.
   - `LocalArtifactStore`: Stores Joblib artifacts on local disk for single-instance / developer setups.

3. **ModelStore Refactoring**:
   Delegates serialization, metadata management, and retrieval to `ModelRegistry` and `ModelArtifactStore`, preserving local file backups for backward compatibility.

---

## Model Lifecycle State Machine

```
              ┌───────────┐
              │ TRAINING  │
              └─────┬─────┘
                    │ (Serialize & Compute Checksum)
                    ▼
              ┌───────────┐
              │ VALIDATED │
              └─────┬─────┘
                    │
            ┌───────┴───────┐
            │               │
  Checksum/Schema           Checksum & Schema
   Validation Fails             Verified
            │               │
            ▼               ▼
       ┌────────┐      ┌────────┐
       │ FAILED │      │ ACTIVE │ ◄─── Singleton active_model (id=1)
       └────────┘      └───┬────┘
                           │
                           │ (Newer Model Promoted)
                           ▼
                     ┌────────────┐
                     │ SUPERSEDED │
                     └─────┬──────┘
                           │
                           │ (Admin Rollback Executed)
                           ▼
                     ┌─────────────┐
                     │ ROLLED_BACK │
                     └─────────────┘
```

---

## Distributed Consistency & Synchronization

1. **Distributed Training Lock**:
   Uses the PostgreSQL/SQLite `healing_locks` table to ensure only **one** replica trains a new model version at any given time (`model_training_lock`).
2. **Worker Synchronization (`sync_active_model`)**:
   During background worker scan cycles, each replica queries the `active_model` singleton table. If a newer `ACTIVE` model version is discovered in the database, the replica atomically downloads, verifies, deserializes, and swaps its in-memory Isolation Forest instance without requiring pod restarts.
3. **SHA-256 Checksum Integrity**:
   Before promoting or loading any binary artifact, KubeGuard calculates the payload's SHA-256 digest and compares it against the recorded checksum. Corrupted or incomplete payloads are rejected immediately.
4. **Feature Schema Compatibility**:
   Each model metadata record stores its `feature_schema_version` (e.g. `v1`). Models trained against incompatible feature schemas are refused by the runtime, keeping existing predictions safe.

---

## API & CLI Usage

### REST API Endpoints

- `GET /model/active`: Returns metadata for the currently active model.
- `GET /model/history`: Lists registered model versions ordered descending.
- `POST /model/{version}/activate`: Promotes target version to `ACTIVE` (Requires API Auth Token).
- `POST /model/rollback`: Reverts active model to previous valid version or specified `--version` (Requires API Auth Token).

### CLI Commands

```bash
# View active model status
kubeguard model status

# List model version history
kubeguard model list --limit 10

# Rollback active model to previous version
kubeguard model rollback --version 1
```

---

## Prometheus Metrics

| Metric | Type | Description |
| :--- | :--- | :--- |
| `kubeguard_model_load_total` | Counter | Total model load attempts partitioned by `result` (`success`, `failure`, `missing`). |
| `kubeguard_model_sync_total` | Counter | Total successful model synchronization events across replicas. |
| `kubeguard_model_sync_failures_total` | Counter | Total failed model synchronization attempts. |
| `kubeguard_model_artifact_verification_failures_total` | Counter | Count of SHA-256 checksum or structure verification failures. |
| `kubeguard_model_active_info` | Gauge | Info metric describing currently active model version and source. |

---

## Security & Reliability

- **No Public Artifact Endpoints**: Raw binary joblib artifacts are accessed internally over authenticated database TLS connections; binary model endpoints are not exposed to untrusted external callers.
- **Transactional Promotion**: Database locks prevent race conditions when two administrators or jobs attempt simultaneous promotion.
- **Fail-Safe Startup**: If PostgreSQL or database storage is temporarily unavailable, running replicas continue serving predictions using their currently loaded in-memory model until database connectivity recovers.
