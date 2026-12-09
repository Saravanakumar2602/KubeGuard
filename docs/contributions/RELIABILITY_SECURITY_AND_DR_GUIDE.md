# KubeGuard AI — Reliability, Auto-Healing, Disaster Recovery & Security Guide

This technical deep-dive documents KubeGuard's safety-critical engineering controls across **Auto-Healing Policy Enforcement**, **Incident Correlation**, **Transactional Backup & Disaster Recovery**, **Chaos Engineering Safety Guards**, and **Supply-Chain & Runtime Security**.

---

## Table of Contents

1. [Auto-Healing Policy Engine & 10-Stage Safety Gate](#1-auto-healing-policy-engine--10-stage-safety-gate)
2. [Action Selection & Distributed Healing Locks](#2-action-selection--distributed-healing-locks)
3. [Incident Correlation & Grace-Period Resolution](#3-incident-correlation--grace-period-resolution)
4. [Backup & Disaster Recovery Architecture](#4-backup--disaster-recovery-architecture)
5. [Chaos Engineering Safety Guardrails](#5-chaos-engineering-safety-guardrails)
6. [Security Hardening, Auth & Supply-Chain SBOM](#6-security-hardening-auth--supply-chain-sbom)

---

## 1. Auto-Healing Policy Engine & 10-Stage Safety Gate

KubeGuard separates **incident detection** from **remediation execution** through [`HealingPolicy`](../../prediction-service/src/healing/policy.py) and [`HealingEngine`](../../prediction-service/src/healing/engine.py). By default, auto-healing is **globally disabled** (`HEALING_ENABLED=false`) and **dry-run is active** (`HEALING_DRY_RUN=true`).

Before any remediation action is permitted, `HealingPolicy.evaluate()` enforces ordered safety checks:

| Stage | Guardrail Check | Configuration / Condition | Failure Outcome |
| :--- | :--- | :--- | :--- |
| **1** | Global Enable Flag | `HEALING_ENABLED` must be `true` | Denied (`Auto-healing is globally disabled`) |
| **2** | Risk Level Gate | If `HEALING_REQUIRE_HIGH_RISK=true`, `risk_level` must equal `"HIGH"` | Denied (`does not meet required 'HIGH' risk threshold`) |
| **3** | Excluded Namespaces | `namespace` must not appear in `HEALING_EXCLUDED_NAMESPACES` (default: `kube-system`, `monitoring`, `kubeguard`) | Denied (`Target namespace is in excluded namespaces list`) |
| **4** | Excluded Workloads | `pod` must not match any substring in `HEALING_EXCLUDED_WORKLOADS` | Denied (`matches excluded workload pattern`) |
| **5** | Minimum Incident Age | `now - incident_created_at >= HEALING_MIN_INCIDENT_AGE_SECONDS` (default `60s`) | Denied (prevents flapping on transient spikes) |
| **6** | Action Selection & Allowlist | Selected action must be in `HEALING_ALLOWED_ACTIONS` (default `["restart"]`), and `WEBHOOK` requires `WEBHOOK_ENABLED=true` | Denied (`No configured action ... is valid`) |
| **7** | Active Attempt Lock | No existing attempt for the same `incident_id` may be in `"EXECUTING"` state | Denied (`active healing attempt in progress`) |
| **8** | Cooldown Window | `now - last_action_timestamp >= HEALING_COOLDOWN_SECONDS` (default `300s`) across namespace/workload | Denied (`Cooldown active`) |
| **9** | Hourly Rate Limit | Executed actions (`SUCCEEDED`, `EXECUTING`, `FAILED`) in last `3600s` `< HEALING_MAX_ACTIONS_PER_HOUR` (default `3`) | Denied (`Hourly action limit reached`) |
| **10** | Dry-Run Isolation | When `HEALING_DRY_RUN=true`, decision is recorded without mutating cluster workloads | Recorded as `DRY_RUN` |

---

## 2. Action Selection & Distributed Healing Locks

### `ActionSelector` Priority Order ([`healing/policy.py`](../../prediction-service/src/healing/policy.py))
`ActionSelector.select_action()` resolves the remediation action using the following precedence (strictly bounded by `HEALING_ALLOWED_ACTIONS`):

1. **Explicit `requested_action`**: Used if provided and present in `allowed_actions`.
2. **Preferred Action Hint (`preferred_action`)**: Matches `pod_evict`, `rollout_restart`, `restart`, or `webhook` when permitted.
3. **Contextual Recommendation / `target_kind` Matching**:
   - `rollout_restart` if `"rollout"` / `"deployment"` appears in recommendation or `target_kind == "deployment"`.
   - `pod_evict` if `"evict"` appears or `target_kind` is `podevict` / `pod_evict`.
   - `webhook` if `"webhook"` / `"http"` appears or `target_kind == "webhook"`.
4. **Least-Disruptive Allowlist Fallback**: `restart` → `rollout_restart` → `pod_evict` → `webhook` → `HealingAction.NONE`.

### Multi-Replica Coordination (`healing_locks`)
- In multi-replica HA deployments (`DATABASE_BACKEND=postgresql`), `HealingEngine` queries centralized `healing_attempts` for active `"EXECUTING"` attempts and timestamps across all replicas.
- Distributed locking via `healing_locks` (`lock_key`, `owner_id`, `acquired_at`, `expires_at`) prevents two replicas from simultaneously remediating the same pod or incident.
- Lock acquisition latency and contention are exported via `kubeguard_db_lock_acquisition_duration_seconds` and `kubeguard_db_lock_conflicts_total`.

---

## 3. Incident Correlation & Grace-Period Resolution

Implemented in [`IncidentManager`](../../prediction-service/src/incident_manager.py) and [`IncidentStore`](../../prediction-service/src/incident_store.py):

1. **Trigger Criteria (`has_meaningful_risk`)**: An incident is created or updated when:
   - `risk.risk_level` is `"MEDIUM"` or `"HIGH"`, **or**
   - `anomaly.is_anomaly` is `True`, **or**
   - One or more active diagnostic signals are extracted.
2. **Incident Identifier Format**: `<namespace>/<pod>/<unix_timestamp>` (e.g., `demo/pod-1/1786689500`).
3. **Alertmanager Correlation**: Queries `ALERTMANAGER_URL` (`http://kube-prometheus-stack-alertmanager.monitoring.svc:9093` by default) to attach firing/resolved alerts to `incident_alerts`.
4. **Grace-Period Auto-Resolution**:
   - Whenever meaningful risk is observed for `(namespace, pod)`, `_last_signal_seen[(namespace, pod)]` is refreshed.
   - An active incident is only marked resolved after risk signals remain absent for `INCIDENT_RESOLUTION_GRACE_SECONDS` (default `120s`), avoiding premature resolution on brief metric dips.
5. **Retention**: Incident records older than `INCIDENT_RETENTION_DAYS` (default `30`) are eligible for retention cleanup.

---

## 4. Backup & Disaster Recovery Architecture

Implemented in [`BackupRestoreEngine`](../../prediction-service/src/storage/backup_restore.py) and exposed via `kubeguard backup` CLI commands (`create`, `verify`, `restore`) and the Helm `CronJob`:

### Portable Backup Package (`BACKUP_FORMAT_VERSION = "v1"`)
- **Pre-Backup Integrity Gate**: Runs `check_database_integrity()` (`PRAGMA quick_check;` on SQLite) and aborts with `RuntimeError` if source corruption is detected.
- **Cross-Backend Portability**: Serializes database tables (including binary `model_artifacts` BLOB/BYTEA payloads encoded as `{"__bytes_base64__": ...}`) into a structured ZIP archive alongside a `BackupMetadata` manifest.
- **Metadata Fields (`BackupMetadata`)**:
  - `backup_id`, `created_at`, `created_at_iso`
  - `app_version`, `schema_version`, `backend_type`
  - `active_model_version`, `table_counts`
  - `backup_format_version`, `checksum_sha256`, `file_size_bytes`, `integrity_status`, `external_sync_status`
- **Streaming SHA-256 Verification**: `_compute_sha256()` hashes archive contents in `64 KiB` (`65536`-byte) chunks to keep memory overhead constant regardless of database size.
- **Atomic Artifact Persistence**: Local model artifacts in [`LocalArtifactStore`](../../prediction-service/src/storage/artifact_store.py) write to `<target>.tmp` followed by `os.replace(tmp_path, target_path)` to eliminate partial writes on crash.

### Backup & Recovery CLI Commands
```bash
# Create a verified backup archive in /data/backups
kubeguard backup create --output-dir /data/backups

# Verify archive checksum and internal manifest integrity
kubeguard backup verify /data/backups/<backup-file>.zip

# Restore database and model registry state from verified archive
kubeguard backup restore /data/backups/<backup-file>.zip
```

---

## 5. Chaos Engineering Safety Guardrails

Implemented in [`ChaosSafetyGuard`](../../prediction-service/src/chaos/safety_guard.py) and [`chaos/audit.py`](../../prediction-service/src/chaos/audit.py):

- **Strict Environment Allowlist**:
  ```python
  ALLOWED_CHAOS_ENVIRONMENTS = {"kubeguard-chaos-e2e", "test", "pytest", "local-chaos"}
  ```
- **Fail-Closed Enforcement**: `verify_execution_safety(scenario_id, action_name)` inspects `KUBEGUARD_ENV` (and `PYTEST_CURRENT_TEST`). If an experiment is invoked outside the allowlist, it logs a `CRITICAL` alert and raises `ChaosSafetyViolationError` immediately—preventing accidental fault injection in production clusters.
- **Verified Invariants (covered in `prediction-service/tests/test_chaos_engineering.py`)**:
  - Hub replica failover and total Hub outage local agent continuity.
  - PostgreSQL failure/reconnection and stale distributed lock reclamation.
  - Truncated or SHA-256-corrupted model artifact rejection.
  - Rejection of prohibited actions (such as `kubectl_exec`) and preservation of local agent safety authority.

---

## 6. Security Hardening, Auth & Supply-Chain SBOM

Documented in [`SECURITY.md`](../../SECURITY.md) and enforced across runtime and CI:

| Security Control | Implementation Details | Source Reference |
| :--- | :--- | :--- |
| **Constant-Time API Auth** | `secrets.compare_digest(token, config.api_token)` prevents timing side-channels on `Bearer` and `X-API-Token` headers | [`api.py`](../../prediction-service/src/api.py) |
| **Webhook URL Validation** | `WEBHOOK_ENABLED=true` requires `WEBHOOK_URL` starting with `http://` or `https://`; supports HMAC SHA-256 signing via `WEBHOOK_SECRET` | [`config.py`](../../prediction-service/src/config.py) |
| **Non-Root Container** | Runs as UID/GID `10001`, `allowPrivilegeEscalation: false`, `seccompProfile: RuntimeDefault`, `capabilities.drop: [ALL]` | [`helm/kubeguard/values.yaml`](../../helm/kubeguard/values.yaml) |
| **Least-Privilege Fleet Boundary** | Hub manages desired rollout/policy state only; Hub has no remote `kubectl` or `cluster-admin` execution path into edge clusters | [`fleet/`](../../prediction-service/src/fleet/) |
| **Supply-Chain SBOM** | SPDX 2.3 JSON Software Bill of Materials maintained in repository | [`kubeguard-spdx-sbom.json`](../../security/sbom/kubeguard-spdx-sbom.json) |
| **Static Security Scanning** | Automated Bandit static analysis (`bandit -r prediction-service/src cli/kubeguard_cli -ll -ii`) in GitHub Actions | [`ci.yml`](../../.github/workflows/ci.yml) |
