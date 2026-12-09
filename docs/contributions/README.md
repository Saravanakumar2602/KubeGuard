# Independent Documentation Workspace (`docs/contributions/`)

This directory contains independent, non-intrusive documentation contributions authored on the `sanjushree-dev` branch. It expands the KubeGuard AI documentation suite with comprehensive technical references without modifying any existing application source code, Helm manifests, or collaborative repository files.

---

## Documentation Index

| Document | Purpose | Primary Source References |
| :--- | :--- | :--- |
| [Complete REST API & Fleet Endpoint Reference](API_REFERENCE_COMPLETE.md) | Full reference for all HTTP endpoints across Health, Diagnostics, Predictions, Incidents, Auto-Healing, Model Governance, and Multi-Cluster Fleet APIs | [`prediction-service/src/api.py`](../../prediction-service/src/api.py), [`prediction-service/src/fleet/protocol.py`](../../prediction-service/src/fleet/protocol.py) |
| [Testing, Validation & CI/CD Guide](TESTING_AND_CI_GUIDE.md) | Comprehensive test suite inventory, Windows/Linux local test execution instructions, Helm/Bandit validation, and GitHub Actions workflow reference | [`pyproject.toml`](../../pyproject.toml), [`pytest.ini`](../../pytest.ini), [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), [`.github/workflows/e2e.yml`](../../.github/workflows/e2e.yml), [`.github/workflows/release.yml`](../../.github/workflows/release.yml) |
| [Developer Architecture, Schema & Configuration Reference](DEVELOPER_ARCHITECTURE_AND_SCHEMA.md) | Deep-dive guide to service boundaries, PromQL queries, 11-feature ML pipeline, deterministic rule weights, V1–V5 database schema, config validation, Prometheus metrics, and CLI commands | [`prediction-service/src/config.py`](../../prediction-service/src/config.py), [`prediction-service/src/rule_engine.py`](../../prediction-service/src/rule_engine.py), [`prediction-service/src/storage/migrations.py`](../../prediction-service/src/storage/migrations.py), [`prediction-service/src/metrics.py`](../../prediction-service/src/metrics.py), [`cli/kubeguard_cli/main.py`](../../cli/kubeguard_cli/main.py) |
| [Helm Chart & Kubernetes Deployment Reference](HELM_AND_KUBERNETES_DEPLOYMENT_GUIDE.md) | Complete Helm chart template inventory, environment profile comparison (`development`, `production`, `fleet`), full `values.yaml` reference, backup CronJob, security contexts, and stress manifests | [`helm/kubeguard/Chart.yaml`](../../helm/kubeguard/Chart.yaml), [`helm/kubeguard/values.yaml`](../../helm/kubeguard/values.yaml), [`kubernetes/manifests/`](../../kubernetes/manifests/) |
| [Reliability, Auto-Healing, Disaster Recovery & Security Guide](RELIABILITY_SECURITY_AND_DR_GUIDE.md) | Deep dive into the 10-stage auto-healing safety gate, distributed locks, incident grace-period resolution, ZIP/SHA-256 backup & restore, chaos safety guards, and supply-chain SBOM | [`prediction-service/src/healing/policy.py`](../../prediction-service/src/healing/policy.py), [`prediction-service/src/storage/backup_restore.py`](../../prediction-service/src/storage/backup_restore.py), [`prediction-service/src/chaos/safety_guard.py`](../../prediction-service/src/chaos/safety_guard.py), [`SECURITY.md`](../../SECURITY.md) |
| [Performance Benchmarks & Multi-Cluster Fleet Operations Guide](BENCHMARKS_AND_FLEET_OPERATIONS_GUIDE.md) | Reproducible benchmarking harness, Schema v1.0 analysis, Hub-and-Spoke fleet architecture, model rollout strategies, declarative policy governance, and drift reconciliation | [`benchmarks/README.md`](../../benchmarks/README.md), [`prediction-service/src/fleet/model_distribution.py`](../../prediction-service/src/fleet/model_distribution.py), [`prediction-service/src/fleet/reconciliation.py`](../../prediction-service/src/fleet/reconciliation.py) |
| [Operator Runbook & Troubleshooting Matrix](OPERATOR_RUNBOOK_AND_TROUBLESHOOTING.md) | `MonitoringWorker` cycle internals, startup fail-fast error matrix, runtime triage table, SQLite/PostgreSQL diagnostics, and model evaluation gates | [`prediction-service/src/worker.py`](../../prediction-service/src/worker.py), [`prediction-service/src/model_evaluator.py`](../../prediction-service/src/model_evaluator.py), [`prediction-service/src/storage/sqlite_backend.py`](../../prediction-service/src/storage/sqlite_backend.py), [`prediction-service/src/storage/postgres_backend.py`](../../prediction-service/src/storage/postgres_backend.py) |
| [CLI Internals & Storage Engine Reference](CLI_AND_STORAGE_INTERNALS_GUIDE.md) | Typer CLI transport (`PortForwardContext`, `helm.py`, `kubectl.py`), `DatabaseBackend` abstraction, atomic artifact storage, and model registry lifecycle | [`cli/kubeguard_cli/utils/portforward.py`](../../cli/kubeguard_cli/utils/portforward.py), [`prediction-service/src/storage/artifact_store.py`](../../prediction-service/src/storage/artifact_store.py) |
| [Prometheus Alerting Rules & Grafana Operations Guide](PROMETHEUS_ALERTING_AND_GRAFANA_GUIDE.md) | Complete catalog of `PrometheusRule` alerts, thresholds, and all 6 sections of the KubeGuard Operations Grafana dashboard | [`helm/kubeguard/templates/prometheusrule.yaml`](../../helm/kubeguard/templates/prometheusrule.yaml), [`kubernetes/manifests/kubeguard-prometheusrule.yaml`](../../kubernetes/manifests/kubeguard-prometheusrule.yaml), [`grafana/kubeguard-operations-dashboard.json`](../../grafana/kubeguard-operations-dashboard.json) |
| [Architecture Diagrams & Runtime Execution Flows](ARCHITECTURE_DIAGRAMS_AND_FLOWS.md) | Visual Mermaid diagrams for the ML/monitoring pipeline, incident correlation sequence, model governance state machine, fleet sync, and healing policy gate | [`prediction-service/src/api.py`](../../prediction-service/src/api.py), [`prediction-service/src/healing/policy.py`](../../prediction-service/src/healing/policy.py), [`prediction-service/src/fleet/reconciliation.py`](../../prediction-service/src/fleet/reconciliation.py) |
| [Contribution Log](CONTRIBUTION_LOG.md) | Chronological log of verified commits, dates, categories, and created files on `sanjushree-dev` | Git commit history on `sanjushree-dev` |

---

## Relationship to Existing Documentation

Existing core documentation in [`docs/`](../) remains completely unchanged. These files serve as deep-dive companion references alongside:

- [Project Overview](../01_Project_Overview.md)
- [System Architecture](../02_System_Architecture.md)
- [REST API Documentation (Core)](../06_API_Documentation.md)
- [Contributor Guide](../10_Contributing.md)
- [SRE Test & Integration Environment](../../tests/sre/README.md)

---

## Workspace Isolation Guarantees

- **Branch**: All files in this directory are maintained exclusively on `sanjushree-dev`.
- **Production Safety**: `main`, `master`, and collaborator branches are never modified by work in this directory.
- **Code Integrity**: Existing Python services, CLI modules, Helm templates, and test suites remain untouched.
