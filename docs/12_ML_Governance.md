# 12. Production ML Governance, Automated Model Retraining & Canary Deployments

## Overview & Goals

Phase 26 evolves KubeGuard AI from a static model registry model to a production-grade ML governance and retraining lifecycle. A newly trained model **MUST NOT** automatically become `ACTIVE` simply because training succeeded (`Training success != Model quality`).

The system manages candidate models, shadow canary evaluations, unsupervised model metrics, manual/automated governance gates, promotion locks, promotion cooldowns, rollback protections, and atomic model retention purges across multi-replica clusters.

---

## Model Governance Architecture & Data Model

### Model States

Every model version in the registry transitions through defined lifecycle states:

```
                  ┌───────────────────┐
                  │     CANDIDATE     │
                  └─────────┬─────────┘
                            │
                  ┌─────────▼─────────┐
                  │     VALIDATED     │
                  └─────────┬─────────┘
                            │
                  ┌─────────▼─────────┐
                  │      CANARY       │
                  └─────────┬─────────┘
                            │
                  ┌─────────▼─────────┐
                  │      ACTIVE       │◄───────┐
                  └─────────┬─────────┘        │
                            │             (Rollback)
                  ┌─────────▼─────────┐        │
                  │    SUPERSEDED     │────────┘
                  └─────────┬─────────┘
                            │
                  ┌─────────▼─────────┐
                  │  ROLLED_BACK /    │
                  │      PURGED       │
                  └───────────────────┘
```

1. **CANDIDATE**: Newly trained candidate model awaiting validation & evaluation. Candidate models **CANNOT** trigger risk scoring or auto-healing.
2. **VALIDATED**: Passed feature-schema compatibility (`v1`) and SHA-256 artifact checksum verification.
3. **CANARY**: Operating in shadow mode on production feature vectors. Canary evaluations generate comparison metrics without influencing live remediation decisions.
4. **ACTIVE**: Authoritative production model controlling anomaly detection, risk engine scoring, and incident correlation.
5. **SUPERSEDED**: Previous active model preserved for rollback protection.
6. **FAILED**: Artifact corruption or schema mismatch failure.
7. **ROLLED_BACK**: Model version rolled back due to detected degradation.
8. **PURGED**: Old superseded binary artifact purged while maintaining immutable audit history.

---

## Training Runs & Model Lineage

Training operations create explicit records in `training_runs`:

| Field | Type | Description |
| :--- | :--- | :--- |
| `run_id` | `VARCHAR(64)` | Unique run identifier (`run-<hex>`) |
| `status` | `VARCHAR(32)` | `QUEUED`, `RUNNING`, `COMPLETED`, `FAILED`, `CANCELLED` |
| `triggered_by` | `VARCHAR(64)` | `scheduler`, `manual`, or `drift_detector` |
| `sample_count` | `INTEGER` | Total feature observations in training window |
| `feature_schema_version` | `VARCHAR(32)` | Feature schema version (`v1`) |
| `model_version` | `INTEGER` | Version number of generated candidate model |
| `failure_reason` | `TEXT` | Failure error message if status is `FAILED` |

### Full Model Lineage
Every model version can be traced backwards:
`model-v14` → `training-run-42` → `historical feature window` → `feature schema v1`.

---

## Unsupervised Model Evaluator (`ModelEvaluator`)

Isolation Forest is an unsupervised anomaly detection algorithm. Standard supervised metrics (Accuracy, Precision, Recall, F1) are meaningless without ground-truth labels. KubeGuard evaluates candidate models using **unsupervised stability proxy metrics**:

1. **Anomaly Rate Candidate ($R_{cand}$)**: Ratio of anomalies detected by candidate on evaluation window samples.
2. **Anomaly Rate Baseline ($R_{base}$)**: Ratio of anomalies detected by active baseline model on identical samples.
3. **Anomaly Rate Delta ($\Delta R$)**: $|R_{cand} - R_{base}| \le \text{max\_anomaly\_rate\_delta}$ (default: `0.15`).
4. **Anomaly Disagreement Rate ($D$)**: Ratio of samples where candidate and active predictions disagree. $D \le \text{max\_disagreement\_rate}$ (default: `0.30`).
5. **Score Distribution Delta ($\Delta S$)**: Mean difference in raw Isolation Forest decision scores ($|S_{cand} - S_{base}|$).

If candidate evaluation metrics exceed threshold limits, the evaluation outcome is set to `FAIL`.

---

## Shadow / Canary Evaluation Mode

During shadow canary evaluation (`canary_evaluate_sample()`):
- Production feature vectors are fed to both the **ACTIVE** model and the **CANDIDATE** model.
- **ACTIVE** prediction outcome feeds the operational Risk Engine and Incident Manager.
- **CANDIDATE** prediction outcome is logged exclusively for shadow comparison and metric generation.
- **Candidate models CANNOT trigger auto-healing actions (`RESTART_POD`, `ROLLOUT_RESTART`, `POD_EVICT`, `WEBHOOK`).**

---

## Governance Policy & Safe Auto-Promotion

Automatic promotion is **DISABLED BY DEFAULT** (`ml_auto_promotion = false`).

### Promotion Pipeline Gates
A candidate model is promoted to `ACTIVE` only when **ALL** gates pass:
1. **Artifact Verification**: SHA-256 checksum matches stored metadata hash.
2. **Schema Compatibility**: Feature schema version matches required schema (`v1`).
3. **Evaluation Pass**: `ModelEvaluator` reports result == `PASS`.
4. **Promotion Lock**: Distributed lock `model_promotion_lock` acquired successfully.
5. **Promotion Cooldown**: Elapsed time since last promotion exceeds `ml_promotion_cooldown_seconds` (default: `60.0s`).

---

## Model Retention Cleanup

KubeGuard automatically purges old superseded model artifacts (`purge_old_models(keep_versions=5)`):
1. **Never deletes `ACTIVE` model.**
2. **Never deletes `CANDIDATE` or `CANARY` models.**
3. **Never deletes rollback-protected models.**
4. Binary BLOB payloads are safely deleted from database/disk while metadata rows are preserved in state `PURGED` for auditability.

---

## Configuration Reference (`Helm / Environment Variables`)

```yaml
ml:
  governance:
    autoPromotion: false
    requireEvaluation: true
    requireCanary: true
    promotionCooldownSeconds: 60.0

  retraining:
    enabled: false
    intervalMinutes: 1440
    minimumSamples: 100

  canary:
    enabled: true
    durationMinutes: 30

  retention:
    enabled: true
    keepVersions: 5
```

---

## REST API & CLI Command Reference

### REST API Endpoints

- `GET /model/runs`: List historical model training run records.
- `GET /model/evaluations`: List model evaluation records.
- `GET /model/audit`: List model governance audit logs.
- `POST /model/{version}/evaluate`: Run candidate model evaluation against active baseline.
- `POST /model/{version}/approve`: Approve and promote candidate model to `ACTIVE` (Requires API Key).
- `POST /model/rollback`: Cluster-wide rollback to previous valid model version (Requires API Key).

### CLI Commands

```bash
# View current model governance & active version status
kubeguard model status

# List model versions in central registry
kubeguard model list

# List training runs
kubeguard model runs

# Run evaluation on candidate model v2
kubeguard model evaluate 2

# Approve and promote candidate model v2 to ACTIVE
kubeguard model approve 2

# Rollback active model to version v1
kubeguard model rollback 1
```

---

## Verification & Test Suite Summary

- **Total Test Baseline**: **200 Passing Unit & Integration Tests** (0 Failures).
- **Governance Coverage**: Includes training run lifecycle, failed training fallback, candidate isolation, unsupervised `ModelEvaluator` PASS/FAIL metrics, shadow canary isolation, promotion lock & cooldown, rollback, retention purges, and REST/CLI endpoints.
