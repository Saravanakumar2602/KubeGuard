# KubeGuard AI — Architecture Diagrams & Runtime Execution Flows

This visual architecture guide maps the runtime execution paths, state machines, and component interactions across **KubeGuard AI** using Mermaid diagrams verified directly against the service implementation.

---

## Table of Contents

1. [End-to-End Monitoring, ML & Auto-Healing Pipeline](#1-end-to-end-monitoring-ml--auto-healing-pipeline)
2. [Pod Risk Scoring & Incident Correlation Sequence](#2-pod-risk-scoring--incident-correlation-sequence)
3. [ML Model Governance & Promotion State Machine](#3-ml-model-governance--promotion-state-machine)
4. [Multi-Cluster Fleet Synchronization & Drift Reconciliation](#4-multi-cluster-fleet-synchronization--drift-reconciliation)
5. [Auto-Healing 10-Stage Policy Gate Flow](#5-auto-healing-10-stage-policy-gate-flow)

---

## 1. End-to-End Monitoring, ML & Auto-Healing Pipeline

```mermaid
flowchart LR
    Prom["Prometheus<br/>(kube_pod_info, CPU, Memory, Restarts)"] --> Col["Collector<br/>(collector.py)"]
    Prom --> FSvc["FeatureService<br/>(11-Feature Extraction)"]
    Col --> Orch["PredictionOrchestrator<br/>(api.py)"]
    FSvc --> Orch
    Orch --> Det["IsolationForestDetector<br/>(anomaly_detector.py)"]
    Orch --> FStore["FeatureStore<br/>(SQLite / PostgreSQL)"]
    Det --> Rule["RuleEngine<br/>(rule_engine.py)"]
    FStore --> Rule
    Rule --> Metrics["Prometheus /metrics<br/>(metrics.py)"]
    Rule --> IncMgr["IncidentManager<br/>(incident_manager.py)"]
    AM["Alertmanager"] --> IncMgr
    IncMgr --> IStore["IncidentStore"]
    IStore --> Heal["HealingEngine<br/>(10-Stage Policy Gate)"]
    Heal --> K8s["Kubernetes API / Webhook<br/>(Gated & Dry-Run by Default)"]
```

### Pipeline Stages
1. **Discovery & Extraction**: `Collector` discovers pods via `kube_pod_info`, while `FeatureService` computes the 11-element `PodFeatures` vector (`cpu_*`, `memory_*`, `restart_count`).
2. **ML & Heuristic Scoring**: `IsolationForestDetector` emits `AnomalyResult`, and `RuleEngine` combines ML signals, active/historical memory growth, CPU trends, and restarts into a `0–100` `RiskResult` (`LOW < 30 <= MEDIUM < 60 <= HIGH`).
3. **Correlation & Remediation**: `IncidentManager` correlates risk signals with Alertmanager alerts using a `120s` resolution grace period; `HealingEngine` evaluates active incidents against the 10-stage `HealingPolicy` before executing or logging `DRY_RUN`.

---

## 2. Pod Risk Scoring & Incident Correlation Sequence

```mermaid
sequenceDiagram
    participant W as MonitoringWorker
    participant O as PredictionOrchestrator
    participant P as Prometheus
    participant M as IsolationForest + RuleEngine
    participant IM as IncidentManager
    participant DB as SQLite / PostgreSQL

    W->>O: sync_active_model()
    W->>P: _discover_pods(namespace)
    loop For each discovered pod
        W->>O: predict(namespace, pod)
        O->>P: query CPU, memory & restart ranges
        O->>DB: get_pod_feature_history(lookback=3600s)
        O->>M: detect anomaly + evaluate deterministic rules
        M-->>O: RiskResult (score, level, reasons)
        O->>IM: process_assessment(features, anomaly, risk)
        alt Meaningful risk detected
            IM->>DB: create or update active incident
        else Signals cleared > grace period (120s)
            IM->>DB: resolve incident
        end
    end
    W->>IM: correlate_alerts()
```

---

## 3. ML Model Governance & Promotion State Machine

```mermaid
stateDiagram-v2
    [*] --> CANDIDATE: Scheduled or manual training run
    CANDIDATE --> VALIDATED: ModelEvaluator PASS (drift & disagreement within bounds)
    CANDIDATE --> REJECTED: ModelEvaluator FAIL (anomaly > 50% or delta > 15%)
    VALIDATED --> CANARY: Shadow evaluation isolation (no risk/healing impact)
    CANARY --> ACTIVE: Manual approval (/model/{v}/approve) or auto-promotion
    ACTIVE --> SUPERSEDED: Newer version promoted to ACTIVE
    ACTIVE --> ROLLED_BACK: Operator triggers /model/rollback
    SUPERSEDED --> ACTIVE: Rollback restores previous valid artifact
```

### Key Governance Invariants
- **Distributed Training Lock**: `MonitoringWorker` acquires `model_training_lock` (`TTL 300s`) so only one replica trains per cycle.
- **Shadow Isolation**: `PredictionOrchestrator.canary_evaluate_sample()` evaluates `CANDIDATE`/`CANARY` artifacts for telemetry without affecting production risk scores or healing decisions.
- **Retention**: Superseded artifacts beyond `ML_KEEP_VERSIONS` (default `5`) are purged every `6` hours (`21600s`).

---

## 4. Multi-Cluster Fleet Synchronization & Drift Reconciliation

```mermaid
flowchart TD
    Agent["Edge Cluster Agent<br/>(FLEET_ROLE=agent)"] -->|Heartbeat every 15s| HubAPI["Fleet Hub API<br/>(/fleet/clusters/{id}/heartbeat)"]
    Agent -->|Buffered Telemetry & Incidents| Buffer["LocalEventBuffer<br/>(max 10,000 events)"]
    Buffer -->|Idempotent Batch Sync| SyncAPI["FleetSyncEngine<br/>(/fleet/clusters/{id}/sync)"]
    SyncAPI --> HubDB["Hub Database<br/>(fleet_clusters, fleet_incidents)"]
    HubAPI --> HubDB
    Rollout["ModelRolloutManager &<br/>PolicyGovernanceManager"] --> HubDB
    Reconciler["FleetReconciler<br/>(/fleet/reconcile)"] --> HubDB
    Reconciler -->|Offline > 60s| Pending["PENDING_OFFLINE"]
    Reconciler -->|actual != desired| Drift["DRIFT / POLICY_DRIFT"]
    Reconciler -->|actual == desired| Active["ACTIVE"]
```

---

## 5. Auto-Healing 10-Stage Policy Gate Flow

```mermaid
flowchart TD
    Start["Active Incident"] --> G1{"HEALING_ENABLED == true?"}
    G1 -- No --> Deny["Deny: Globally Disabled"]
    G1 -- Yes --> G2{"HIGH risk required<br/>& risk_level == HIGH?"}
    G2 -- No --> Deny2["Deny: Risk Threshold Not Met"]
    G2 -- Yes --> G3{"Excluded namespace<br/>or workload?"}
    G3 -- Yes --> Deny3["Deny: Excluded Target"]
    G3 -- No --> G4{"Incident age >= 60s<br/>& action in allowlist?"}
    G4 -- No --> Deny4["Deny: Age or Allowlist"]
    G4 -- Yes --> G5{"No active attempt,<br/>cooldown >= 300s,<br/>hourly < 3?"}
    G5 -- No --> Deny5["Deny: Lock / Cooldown / Rate Limit"]
    G5 -- Yes --> Dry{"HEALING_DRY_RUN?"}
    Dry -- True --> LogDry["Record DRY_RUN Attempt"]
    Dry -- False --> Exec["Execute & Verify Action"]
```
