# KubeGuard AI — Kubernetes Workload Health & Risk Observatory

[![PyPI Package](https://img.shields.io/pypi/v/kubeguard-cli.svg)](https://pypi.org/project/kubeguard-cli/)
[![PyPI Downloads](https://img.shields.io/pypi/dm/kubeguard-cli.svg)](https://pypistats.org/packages/kubeguard-cli)
[![Application Version](https://img.shields.io/badge/KubeGuard%20App-v0.1.6-blue.svg)](helm/kubeguard/Chart.yaml)
[![Helm Chart](https://img.shields.io/badge/Helm%20Chart-v0.1.6-green.svg)](helm/kubeguard/Chart.yaml)
[![License](https://img.shields.io/badge/License-MIT-lightgrey.svg)](LICENSE)

---

## What is KubeGuard?

**KubeGuard AI** is an AI-powered Kubernetes workload health monitoring and predictive risk platform. It continuously monitors Kubernetes workloads, detects resource anomalies and degradation trends, calculates operational risk scores (0–100), and correlates alerts into actionable incident contexts.

Key Features:
- **AI Shift / Ops Digest (`kubeguard summary` / `kubeguard digest`)**: Scheduled and on-demand plain-English cluster health briefs (`prediction-service/src/digest/`) powered by Google Gemini (or deterministic local fallback when `LLM_ENABLED=false`), summarizing risk score formulas, multi-container pod breakdowns, ML Isolation Forest anomalies, incident timelines, and auto-healing history with change-detection and token-saving cooldowns.
- **Model Context Protocol (MCP) Server (`kubeguard mcp`)**: Read-only MCP server (`cli/kubeguard_cli/mcp/`) supporting both local `stdio` and remote `streamable-http` transports so AI agents (Antigravity, Cursor, Claude Desktop) can safely inspect cluster health, pod risks, correlated incidents, Shift/Ops Digests, healing status, model status, and fleet overview.
- **Security Hardening & Supply-Chain Validation (Phase 32)**: Constant-time authentication token verification (`secrets.compare_digest`), Webhook remediation URL scheme and SSRF safeguards, HMAC SHA-256 signature verification, container security contexts (`seccompProfile`, `readOnlyRootFilesystem`), optional Helm NetworkPolicy manifest (`templates/networkpolicy.yaml`), model artifact payload size limits (`MAX_MODEL_SIZE_BYTES = 100MB`), SPDX 2.3 JSON Software Bill of Materials (`security/sbom/kubeguard-spdx-sbom.json`), repository security policy (`SECURITY.md`), security documentation (`docs/18_Phase32_Security_Audit.md`, `docs/security/`), and 252 passing test cases with 0 failures.
- **KubeGuard Production Deployment & Operator Experience (Phase 31)**: Pre-configured Helm environment overlays (`values-development.yaml`, `values-production.yaml`, `values-fleet.yaml`), fail-fast startup configuration validation (`config.py`), component diagnostics (`kubeguard diagnostics`), process health checks (`kubeguard health`), Grafana Operations Dashboard (`grafana/kubeguard-operations-dashboard.json`), user operational documentation (`docs/getting-started/`, `docs/operations/`), and 236 passing baseline tests.
- **Production Chaos Engineering & End-to-End Resilience Validation**: Fault injection test harness (`ChaosSafetyGuard`, `ChaosAuditTrail`), 20 explicit reliability invariants verified, Level 1–5 chaos failure injection (Hub replica crash failover, total Hub outage local agent continuity, PostgreSQL failure/reconnection, incomplete/truncated artifact download rejection, stale lock reclamation, simultaneous lock contention rejection, network partition handling, out-of-order event rejection, corrupted model artifact SHA-256 rejection, prohibited action injection rejection `kubectl_exec`, local safety override rejection, credential revocation, rollout pause/cancel/rollback recovery, disaster recovery RPO = 0s & RTO < 0.02s), documentation (`docs/16_Chaos_Engineering.md`), and 236 passing unit/integration/chaos tests with 0 failures.
- **Global ML Model Distribution & Centralized Policy Governance**: Secured control plane for Hub-to-Agent desired state management, model artifact distribution, SHA-256 integrity verification (`SHA-256(received_artifact)`), compatibility validation, shadow evaluation isolation (`SHADOW`), progressive canary rollouts (`SINGLE_CLUSTER`, `CANARY`, `PROGRESSIVE`, `ALL_CLUSTERS`), manual approval defaults, cluster-level model rollback, declarative policy governance (`schema_version: 1`), canonical checksum calculation, policy schema and bounds safety validation, policy dry-run diffs, policy rollback, desired vs actual state reconciliation engine (`DRIFT`, `POLICY_DRIFT`, `PENDING_OFFLINE`), database migration V5 schema (`fleet_model_rollouts`, `fleet_model_cluster_state`, `fleet_policy_versions`, `fleet_policy_rollouts`, `fleet_policy_cluster_state`, `fleet_governance_audit`), CLI subcommands (`kubeguard fleet models`, `rollout-create`, `rollout-approve`, `rollout-rollback`, `policy-list`, `policy-validate`, `policy-rollback`), audit trail logging (`GovernanceAuditLogger`), disaster recovery backup/restore integration, strict preservation of local agent safety authority (Hub has no cluster-admin or remote `kubectl` access), disabled by default (`fleet.modelDistribution.enabled = false`, `fleet.policyGovernance.enabled = false`), and 225 passing unit/integration tests with 0 failures.

- **Multi-Cluster Fleet Observability & Edge Synchronization**: Hub-and-Spoke fleet architecture (`ClusterRegistry`, `FleetSyncEngine`, `LocalEventBuffer`, `FleetAuthorizer`), cluster heartbeat tracking (`ONLINE`, `DEGRADED`, `OFFLINE`), sequence ACK checkpoints, idempotent incident aggregation (`cluster_id + local_incident_id`), CLI subcommands (`kubeguard fleet clusters`, `status`, `health`, `incidents`), Migration V4 schema, documentation (`docs/14_Multi_Cluster_Fleet.md`), strict security boundary against cross-cluster auto-healing, disabled by default (`fleet.enabled = false`), and 214 passing unit/integration tests with 0 failures.
- **Production Reliability & Disaster Recovery**: Transactional database backup creation and restore engine (`BackupRestoreEngine`), streaming SHA-256 integrity validation manifest, CLI subcommands (`kubeguard backup create`, `verify`, `restore`), model registry & artifact recovery, stale lock reclamation (`reclaim_stale_locks`), disaster recovery runbook (`docs/13_Disaster_Recovery.md`), RPO $\le 15\text{ mins}$, RTO $\le 2\text{ mins}$.
- **Production ML Governance & Canary Deployments**: Candidate model lifecycle (`CANDIDATE`, `VALIDATED`, `CANARY`, `ACTIVE`, `SUPERSEDED`), shadow canary evaluation isolation, unsupervised distribution stability metrics (`ModelEvaluator`), promotion lock & cooldown, manual approval (`POST /model/{version}/approve`), cluster-wide rollback, and automated model retention purging (`keep_versions=5`).
- **Automated Retraining Lifecycle**: Scheduled retraining with distributed locks (`model_training_lock`), background safety isolation, and non-blocking candidate validation (`ml_auto_promotion = false` by default).
- **Rule Engine**: Combines ML scores with operational heuristics to calculate `LOW`, `MEDIUM`, or `HIGH` risk levels.
- **Incident Correlation**: Correlates ML signals, metric trends, and Prometheus Alertmanager alerts into incident timelines.
- **Self-Observability & Prometheus Integration**: Exposes internal operational telemetry (`kubeguard_*` metrics) and provides Grafana dashboards.
- **Security Hardened**: Non-root container execution (`UID 10001`), dropped capabilities (`drop: [ALL]`), and optional API authentication.

---

## 📚 Security & Operational Documentation
- [Security Policy](SECURITY.md)
- [Security Audit & Threat Matrix](docs/18_Phase32_Security_Audit.md)
- [Threat Model & STRIDE Analysis](docs/security/threat-model.md)
- [Authentication & Authorization Guide](docs/security/authentication-and-authorization.md)
- [Kubernetes & Container Hardening Guide](docs/security/kubernetes-hardening.md)
- [Software Supply-Chain Security Guide](docs/security/supply-chain.md)
- [Installation Guide](docs/getting-started/installation.md)
- [Quickstart Guide](docs/getting-started/quickstart.md)
- [Configuration Reference](docs/getting-started/configuration.md)
- [Operator CLI Guide](docs/operations/operator-cli.md)
- [Diagnostics Reference](docs/operations/diagnostics.md)
- [Upgrades & Rollbacks Guide](docs/operations/upgrades-and-rollback.md)
- [Troubleshooting Guide](docs/operations/troubleshooting.md)
- [Production Deployment Report](docs/17_Production_Deployment.md)
- [Phase 31 System Audit](docs/17_Phase31_Audit.md)




---

# 🚀 PATH A — END USER GUIDE

Follow this guide if you are an SRE, DevOps engineer, or cluster operator deploying KubeGuard AI into your Kubernetes cluster.

## 1. Prerequisites

Before installing KubeGuard, ensure your cluster has:
- Kubernetes 1.24+
- `kubectl` configured with cluster admin access
- `helm` 3.8+ (for OCI chart installation)
- **Prometheus** (e.g. `kube-prometheus-stack`) running in the cluster (default URL: `http://kube-prometheus-stack-prometheus.monitoring.svc:9090`)
- **Alertmanager** (optional, default URL: `http://kube-prometheus-stack-alertmanager.monitoring.svc:9093`)

---

## 2. Install KubeGuard CLI

Install the `kubeguard` command-line tool via `pip`:

```bash
pip install kubeguard-cli
```

Verify installation:
```bash
kubeguard version
```

---

## 3. Install KubeGuard

KubeGuard is distributed as a public CLI package on PyPI, an OCI Helm chart on GHCR, and a hardened container image on GHCR:

- **PyPI CLI Package**: `kubeguard-cli` (installed via `pip install kubeguard-cli`)
- **Container Image**: `ghcr.io/saravanakumar2602/kubeguard-prediction-service:v1.1.0-phase35`
- **Helm OCI Chart**: `oci://ghcr.io/saravanakumar2602/charts/kubeguard` (version: `0.1.7`)

### Option A: Install using the KubeGuard CLI (Recommended)

Run the pre-flight verified installer from any terminal (no source checkout required):

```bash
kubeguard install
```

To customize monitoring intervals or namespaces:
```bash
kubeguard install --interval 30 --namespaces "demo,production"
```

To install with **AI Shift / Ops Digest** enabled (automatically stores the Gemini API key in Kubernetes Secret `kubeguard-gemini`):
```bash
kubeguard install --enable-digest --gemini-api-key "YOUR_GEMINI_API_KEY" --digest-interval-hours 6
```

To perform a dry-run validation without modifying cluster resources:
```bash
kubeguard install --dry-run
```

To install from a local checkout during development:
```bash
kubeguard install --chart-path ./helm/kubeguard
```

### Option B: Install directly via Helm

```bash
helm install kubeguard oci://ghcr.io/saravanakumar2602/charts/kubeguard \
  --namespace kubeguard \
  --create-namespace \
  --version 0.1.7 \
  --set monitoring.namespaces="demo,kubeguard-test"
```

---

## 4. Configuration Options

You can customize your deployment using Helm values:

| Parameter | Description | Default |
|---|---|---|
| `image.repository` | Docker image repository | `ghcr.io/saravanakumar2602/kubeguard-prediction-service` |
| `image.tag` | Docker image tag | `0.1.6` |
| `monitoring.namespaces` | Target namespaces to monitor | `"demo,kubeguard-test"` |
| `monitoring.intervalSeconds` | Metric collection scan interval | `30` |
| `prometheus.url` | Cluster Prometheus URL | `http://kube-prometheus-stack-prometheus.monitoring.svc:9090` |
| `alertmanager.url` | Cluster Alertmanager URL | `http://kube-prometheus-stack-alertmanager.monitoring.svc:9093` |
| `auth.enabled` | Enable API authentication token | `false` |
| `auth.token` | API authentication token string | `""` |
| `persistence.enabled` | Persist features & ML model | `true` |
| `persistence.size` | PVC storage size | `1Gi` |

### Enabling API Authentication

To secure the prediction & incident endpoints, enable authentication token:

```bash
helm upgrade kubeguard oci://ghcr.io/saravanakumar2602/charts/kubeguard \
  --namespace kubeguard \
  --version 0.1.6 \
  --set auth.enabled=true \
  --set auth.token="your-secure-secret-token"
```

When API authentication is enabled, pass the token to the CLI:
```bash
export KUBEGUARD_API_TOKEN="your-secure-secret-token"
kubeguard incidents
```

---

## 5. Verify & Operating KubeGuard

### Using the CLI
Check status:
```bash
kubeguard status
```

List monitored pods and risk scores:
```bash
kubeguard pods
```

Inspect correlated incidents:
```bash
kubeguard incidents
```

View or generate AI Shift / Ops Digests:
```bash
# View latest Shift / Ops Digest
kubeguard summary

# Generate a fresh digest for the last 6 hours
kubeguard digest --generate --hours 6

# View recent digest history
kubeguard digest --history
```

View firing Prometheus alerts:
```bash
kubeguard alerts
```

Inspect Centralized Model Registry status & history:
```bash
# Check active model version, SHA-256 checksum, and training sample count
kubeguard model status

# List model version history
kubeguard model list

# Rollback active model to previous valid version
kubeguard model rollback --version 1
```

### Viewing Metrics in Prometheus
Port-forward Prometheus to your local machine:
```bash
kubectl port-forward svc/kube-prometheus-stack-prometheus 9090:9090 -n monitoring
```

Useful PromQL queries in Prometheus UI (`http://localhost:9090`):
- **Pod Risk Scores (0–100)**: `kubeguard_pod_risk_score`
- **High-Risk Pods Only**: `kubeguard_pod_risk_score >= 80`
- **Worker Health**: `kubeguard_worker_healthy`
- **Active Incidents**: `kubeguard_active_incidents`

### Viewing Grafana Dashboards
Port-forward Grafana to your local machine:
```bash
kubectl port-forward svc/kube-prometheus-stack-grafana 3000:80 -n monitoring
```

1. Open `http://localhost:3000` in your browser.
2. Go to **Dashboards** and select **`KubeGuard AI — Cluster Health & Risk Observatory`**.
3. View live visual panels for pod risk scores, memory leak trend slopes, and CPU anomaly scores.

---

## 6. Model Context Protocol (MCP) Server for AI Agents

KubeGuard includes a production-grade, **read-only MCP server** (`kubeguard mcp`) built on the official `mcp` SDK so corporate SREs and AI agents (Antigravity, Cursor, Claude Desktop, VS Code) can inspect live cluster telemetry safely.

### Exposed MCP Capabilities
- **7 Read-Only Tools** (`read_only_hint=True`, `destructive_hint=False`):
  - `get_cluster_health` — Overall health, DB/Prometheus/K8s/worker diagnostics, and ML integrity.
  - `list_pod_risks` — Filterable pod risk scores (`0–100`), risk tiers (`LOW`/`MEDIUM`/`HIGH`), and signals.
  - `list_incidents` — Correlated incidents filtered by status (`ACTIVE`/`RESOLVED`), risk level, or namespace.
  - `get_shift_digest` — Latest or freshly generated Shift / Ops Digest (`kubeguard summary`).
  - `get_healing_status` — Auto-healing mode (`DISABLED`/`DRY-RUN`/`ACTIVE`), policy bounds, and audit history.
  - `get_model_status` — Active ML model version, integrity verification, and candidate history.
  - `get_fleet_overview` — Multi-cluster fleet heartbeats, registered clusters, and aggregated incidents.
- **3 Resources:** `kubeguard://cluster/health`, `kubeguard://incidents/active`, `kubeguard://digest/latest`
- **2 Prompts:** `triage_high_risk_pods`, `shift_handover_brief`

### Two Ways to Connect

1. **Automatic (`stdio` — Recommended for Local IDEs)**
   The AI client spawns `kubeguard mcp` automatically in the background (connects via `kubectl port-forward` or `--url` / `KUBEGUARD_API_URL`). Add this to your AI client's `mcp_config.json` (for Antigravity: `~/.gemini/config/mcp_config.json`):
   ```json
   {
     "mcpServers": {
       "kubeguard": {
         "command": "kubeguard",
         "args": ["mcp"]
       }
     }
   }
   ```

2. **Manual / Hosted (`streamable-http` — For Teams & Shared Servers)**
   Run the server manually (or deploy it centrally):
   ```bash
   kubeguard mcp --transport streamable-http --host 127.0.0.1 --port 8088
   ```
   Then point your AI client's `mcp_config.json` to the HTTP endpoint:
   ```json
   {
     "mcpServers": {
       "kubeguard": {
         "url": "http://127.0.0.1:8088/mcp"
       }
     }
   }
   ```

*(You can verify the HTTP endpoint directly by sending an MCP `initialize` `POST` request to `http://127.0.0.1:8088/mcp`, or inside Antigravity via **Additional Options (`...`) > MCP Servers**.)*

---

## 7. Uninstallation

To uninstall KubeGuard from your cluster:

```bash
helm uninstall kubeguard --namespace kubeguard
```
or
```bash
kubeguard uninstall
```

---

## 8. Current Limitations

- **Single-Replica Storage**: KubeGuard currently uses an embedded SQLite database on a `ReadWriteOnce` PersistentVolume (`replicaCount: 1`). It cannot be scaled horizontally to multiple replicas without state divergence.
- **API Authentication Scope**: Basic API token authentication protects prediction and incident endpoints. Enterprise RBAC/IAM is not yet implemented.

---

# 🛠️ PATH B — DEVELOPER GUIDE

Follow this guide if you are contributing to KubeGuard AI or modifying its source code.

## 0. Project Structure

```text
KubeGuard/
├── collector-service/        # Prometheus & Kubernetes metrics collection
├── feature-service/          # Rolling trend features & Isolation Forest input builder
├── prediction-service/       # Core API, ML Anomaly Detector, Rule Engine & Worker
│   └── src/
│       ├── chaos/            # Chaos safety guard & audit helpers
│       ├── digest/           # Shift / Ops Digest collector, Gemini client & service
│       ├── fleet/            # Multi-cluster fleet sync, registry & policy governance
│       ├── healing/          # Closed-loop auto-healing engine, policy & verifier
│       └── storage/          # SQLite / PostgreSQL backends, migrations & DR backups
├── cli/                      # PyPI package `kubeguard-cli` (`kubeguard` CLI)
│   └── kubeguard_cli/
│       ├── commands/         # CLI subcommands (pods, incidents, digest, mcp, install, ...)
│       ├── mcp/              # Read-only MCP server & KubeGuard API client
│       ├── storage/          # CLI backup/restore storage helpers
│       ├── utils/            # Helm, kubectl, Rich output & port-forward helpers
│       └── tests/            # CLI & MCP unit test suite
├── helm/kubeguard/           # Production Helm chart & environment value overlays
├── kubernetes/               # Raw Kubernetes manifests & RBAC templates
├── grafana/                  # Pre-built Grafana dashboards
├── benchmarks/               # Performance & load benchmarks
├── security/                 # SPDX 2.3 SBOM & security artifacts
├── scripts/                  # Operational & validation scripts
├── tests/                    # Integration & SRE test suites
└── docs/                     # Architecture, operations, security & release docs
```

## 1. Local Setup

Clone the repository:
```bash
git clone https://github.com/Saravanakumar2602/KubeGuard.git
cd KubeGuard
```

Set up a Python virtual environment:
```bash
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r prediction-service/requirements.txt
pip install -e ./cli[dev]
```

---

## 2. Running Unit Tests

Run the full test suite (54 prediction service tests + 33 CLI tests = 87+ unit tests):

```bash
pytest prediction-service/tests cli/kubeguard_cli/tests -v
```

---

## 3. Local Docker Build

Build the prediction service image locally:

```bash
docker build -t kubeguard-prediction-service:0.1.6 -f prediction-service/Dockerfile .
```

---

## 4. Helm Chart Linting & Validation

Lint the Helm chart:
```bash
helm lint helm/kubeguard
```

Validate template rendering:
```bash
helm template kubeguard helm/kubeguard --namespace kubeguard
```

---

## Multi-Action Auto-Healing Engine (Phase 22)

KubeGuard AI extends Kubernetes observability from `Predict -> Detect -> Alert` into closed-loop auto-remediation: `Predict -> Decide -> Action Selection -> Safety Validation -> Action Execution -> Verification -> Record`.

### Supported Remediation Actions
1. **`RESTART_POD`**: Safely deletes a degraded pod via official Kubernetes `CoreV1Api`. Controlled workload replacement pod is created automatically by controller.
2. **`ROLLOUT_RESTART`**: Triggers a Kubernetes-native Deployment rollout restart via `AppsV1Api` patch (pod template annotation `kubeguard.io/restartedAt = timestamp`). Creates a new ReplicaSet cleanly without shell commands.
3. **`POD_EVICT`**: Submits a pod eviction request via official Kubernetes Eviction API (`CoreV1Api.create_namespaced_pod_eviction`). Fully respects Kubernetes **PodDisruptionBudgets (PDB)** and fails/blocks safely if eviction would violate PDB constraints.

> [!WARNING]
> `POD_EVICT` is more disruptive than a normal pod restart and is protected by Kubernetes PodDisruptionBudgets. It must be explicitly permitted in `allowedActions`.

### Action Selection & Safety Controls
- **ML / Policy Separation**: ML model detects risk and anomaly scores; explicit `HealingPolicy` and `ActionSelector` determine appropriate remediation action.
- **Least-Disruptive Priority**: Prefers least disruptive valid action (`RESTART_POD` -> `ROLLOUT_RESTART` -> `POD_EVICT`) based on incident context and explicit allowlists.
- **Disabled by Default**: `healing.enabled = false` (Must be explicitly enabled by cluster operators).
- **Dry-Run Mode First**: `healing.dryRun = true` logs remediation recommendations without modifying cluster resources.
- **HIGH Risk Requirement**: Remediations are strictly restricted to `HIGH` risk incidents (`score >= 60`).
- **Cooldown & Action Limits**: Enforces configurable cooldown (default: `300s`) and hourly action limits (default: `3/hour`).
- **Namespace & Workload Exclusion**: Default excluded namespaces include `kube-system`, `monitoring`, and `kubeguard`.
- **Narrow RBAC**: Requires minimal Pod delete, Deployment patch, and Pod eviction permissions. Never uses `cluster-admin`.

### CLI Commands for Auto-Healing
Inspect auto-healing status and execution history using the KubeGuard CLI:

```bash
# View healing status, allowed actions, and safety configurations
kubeguard healing status

# View recent healing attempt history across all actions and targets
kubeguard healing history
```

### Enabling Auto-Healing via Helm
To enable Dry-Run mode:
```yaml
healing:
  enabled: true
  dryRun: true
```

To activate live Auto-Healing with multi-action remediation:
```yaml
healing:
  enabled: true
  dryRun: false
  cooldownSeconds: 300
  maxActionsPerHour: 3
  allowedActions: "restart,rollout_restart,pod_evict"
  excludedNamespaces: "kube-system,monitoring,kubeguard"
```

---

## Centralized State & High Availability (Phase 23)

KubeGuard AI supports horizontal scaling across multiple active replicas (`replicaCount > 1`) when backed by a centralized **PostgreSQL** database.

### Single-Replica vs. Multi-Replica HA Architecture

| Feature | Single-Replica (Development) | Multi-Replica (Production HA) |
|---|---|---|
| **Database Backend** | `sqlite` (default) | `postgresql` |
| **Replica Count** | `replicaCount: 1` | `replicaCount: 3` (or more) |
| **Persistence** | Embedded SQLite file on PVC | Centralized PostgreSQL database |
| **Distributed Lock** | Thread-level Lock | Database-backed atomic `healing_locks` |
| **Cooldown / Limits** | Single-replica state | Cluster-wide shared DB state |
| **Model Retraining** | Local worker thread | Distributed DB training lock |

### Configuring PostgreSQL via Helm
To deploy multi-replica KubeGuard with PostgreSQL:

```yaml
replicaCount: 3

database:
  backend: postgresql
  postgresql:
    host: "postgres.monitoring.svc.cluster.local"
    port: 5432
    name: "kubeguard"
    user: "kubeguard"
    existingSecret: "kubeguard-db-credentials"
    secretKey: "db-password"
    sslMode: "require"
    poolSize: 10
    maxOverflow: 20
```

> [!IMPORTANT]
> Running multiple KubeGuard replicas (`replicaCount > 1`) with SQLite backend (`database.backend = sqlite`) is blocked at startup to prevent state divergence and duplicate auto-healing actions.

---

## Custom Webhook Remediation & Enterprise Observability (Phase 24)

KubeGuard AI supports **Custom Webhook Remediation** (`WEBHOOK`), allowing external orchestrators (Argo Workflows, Ansible Automation Controller, ServiceNow, PagerDuty, or custom microservices) to handle complex remediation pipelines.

### Key Capabilities
- **Unified Pipeline**: Webhook remediation flows through the exact same policy evaluation, distributed locking, cooldown timers, rate limiting, verification, and timeline auditing as Kubernetes-native actions.
- **HMAC SHA-256 Signatures**: Supports payload signing via `X-KubeGuard-Signature` header when `WEBHOOK_SECRET` is set.
- **Enterprise Observability**: Exposes detailed Prometheus metrics (`kubeguard_webhook_requests_total`, `kubeguard_webhook_duration_seconds`, `kubeguard_db_lock_acquisition_duration_seconds`, `kubeguard_db_lock_conflicts_total`).
- **Disabled by Default**: Webhooks are disabled by default (`webhook.enabled = false`, `allowedActions: "restart"`).

### Enabling Webhook Remediation via Helm

```yaml
webhook:
  enabled: true
  url: "https://automation.internal/api/v1/remediate"
  method: "POST"
  headers: "X-Cluster-Env: production"
  timeoutSeconds: 10
  existingSecret: "kubeguard-webhook-secret"
  secretKey: "webhook-secret"

healing:
  enabled: true
  dryRun: false
  allowedActions: "restart,rollout_restart,pod_evict,webhook"
```



KubeGuard uses GitHub Actions for continuous integration and automated releases.

### Pull Requests & Main Commits (`.github/workflows/ci.yml`)
Every PR and commit to `main` automatically runs:
- Prediction Service & CLI unit test suites
- `helm lint` and `helm template`
- CLI package build check
- Docker container build check (without publishing)

### Version Releases (`.github/workflows/release.yml`)
To release a new version of KubeGuard:

1. Ensure version strings are updated in `helm/kubeguard/Chart.yaml` and `cli/pyproject.toml`.
2. Create and push a git tag:

```bash
git tag v0.1.6
git push origin v0.1.6
```

The release workflow will automatically:
- Execute the test suite
- Build and push Docker image `ghcr.io/saravanakumar2602/kubeguard-prediction-service:0.1.6` to GHCR
- Package and push Helm OCI chart `oci://ghcr.io/saravanakumar2602/charts/kubeguard:0.1.6` to GHCR
- Build and publish CLI package `kubeguard-cli` to PyPI
- Create a GitHub Release with release notes.

---

## 👤 Author & Attribution

**Author:** Saravanakumar G

---

## 📄 License

This project is licensed under the [MIT License](LICENSE) — Copyright (c) 2026 Saravanakumar G.
