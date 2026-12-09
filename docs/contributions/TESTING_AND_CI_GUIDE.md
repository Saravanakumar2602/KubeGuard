# KubeGuard AI — Testing, Validation & CI/CD Workflow Guide

This guide documents the complete testing architecture, local execution procedures (Linux, macOS, and Windows PowerShell), Helm/security validation gates, and GitHub Actions CI/CD workflows across the **KubeGuard AI** repository.

---

## Table of Contents

1. [Test Suite Architecture & Inventory](#1-test-suite-architecture--inventory)
2. [Python Path & Environment Configuration](#2-python-path--environment-configuration)
3. [Running Tests Locally (Linux/macOS & Windows PowerShell)](#3-running-tests-locally-linuxmacos--windows-powershell)
4. [Prediction Service Test Suite Breakdown](#4-prediction-service-test-suite-breakdown)
5. [CLI Test Suite Breakdown](#5-cli-test-suite-breakdown)
6. [Feature Service, Benchmark & SRE Test Suites](#6-feature-service-benchmark--sre-test-suites)
7. [Helm Chart & Security Validation](#7-helm-chart--security-validation)
8. [GitHub Actions CI/CD Workflows](#8-github-actions-cicd-workflows)
9. [Pre-Commit Verification Checklist](#9-pre-commit-verification-checklist)

---

## 1. Test Suite Architecture & Inventory

KubeGuard organizes automated tests across five dedicated directories:

| Suite Location | Scope | Test Files |
| :--- | :--- | :--- |
| [`prediction-service/tests/`](../../prediction-service/tests/) | FastAPI routes, ML model lifecycle, governance, rule engine, incident correlation, auto-healing, disaster recovery, fleet sync/governance, chaos engineering, security hardening, and HA storage | 27 test modules |
| [`cli/kubeguard_cli/tests/`](../../cli/kubeguard_cli/tests/) | Typer CLI commands (`version`, `install`, `uninstall`, `status`, `diagnostics`, `pods`, `alerts`, `incidents`, `healing`, `model`, `backup`) and CLI utilities | 12 test modules |
| [`feature-service/tests/`](../../feature-service/tests/) | Prometheus range parsing, linear regression trend calculations, and `PodFeatures` aggregation | `test_feature_service.py` |
| [`benchmarks/tests/`](../../benchmarks/tests/) | Benchmark harness validation | `test_benchmark_harness.py` |
| [`tests/sre/`](../../tests/sre/) | SRE dependency failure recovery, Prometheus registry exposition, and Kind environment deployment | `test_dependency_failures.py`, `test_sre_integration.py`, `conftest.py`, `deploy_sre_env.ps1` |

---

## 2. Python Path & Environment Configuration

### Module Resolution (`pyproject.toml` & `pytest.ini`)
Both [`pyproject.toml`](../../pyproject.toml) and [`pytest.ini`](../../pytest.ini) configure `pythonpath` so tests resolve internal packages directly without manually editing `PYTHONPATH`:

- [`pytest.ini`](../../pytest.ini):
  ```ini
  [pytest]
  pythonpath = prediction-service/src collector-service/src feature-service/src
  ```
- [`pyproject.toml`](../../pyproject.toml) (`[tool.pytest.ini_options]`, `[tool.pyright]`, `[tool.pyrefly]`):
  Includes `prediction-service/src`, `collector-service/src`, `feature-service/src`, and `cli`.

### Recommended Test Environment Variables
To prevent tests from writing SQLite databases or joblib model artifacts to `/data` (which may not exist or be writable outside containers), set temporary paths as used in [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml):

| Variable | Purpose | CI Example |
| :--- | :--- | :--- |
| `FEATURE_STORE_PATH` | SQLite database file path for feature/incident/registry stores | `${{ runner.temp }}/kubeguard.db` |
| `MODEL_PATH` | Disk path for persisted `IsolationForest` `.joblib` artifact | `${{ runner.temp }}/kubeguard-isolation-forest.joblib` |

---

## 3. Running Tests Locally (Linux/macOS & Windows PowerShell)

### Setup Virtual Environment & Dependencies

#### Linux / macOS
```bash
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r prediction-service/requirements.txt
pip install -e "./cli[dev]"
```

#### Windows PowerShell
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r prediction-service\requirements.txt
pip install -e .\cli[dev]
```

### Executing Suites

#### Linux / macOS (`Makefile` or `pytest`)
```bash
# Prediction service tests
make test
# or:
FEATURE_STORE_PATH=/tmp/kubeguard.db MODEL_PATH=/tmp/model.joblib pytest prediction-service/tests -v

# CLI tests
make cli-test
# or:
pytest cli/kubeguard_cli/tests -v

# Combined CI unit test command
pytest prediction-service/tests cli/kubeguard_cli/tests -v
```

#### Windows PowerShell
> **Note on Windows Application Control**: In restricted Windows environments where running `pytest.exe` directly may be blocked by policy, invoke pytest through the Python interpreter using `python -m pytest`.

```powershell
$env:FEATURE_STORE_PATH = "$env:TEMP\kubeguard-test.db"
$env:MODEL_PATH = "$env:TEMP\kubeguard-test-model.joblib"

# Prediction service suite
python -m pytest prediction-service/tests -v

# CLI suite
python -m pytest cli/kubeguard_cli/tests -v

# Feature service & benchmark suites
python -m pytest feature-service/tests benchmarks/tests -v

# SRE dependency & integration tests
python -m pytest tests/sre/test_dependency_failures.py tests/sre/test_sre_integration.py -v
```

---

## 4. Prediction Service Test Suite Breakdown

The 27 test modules in [`prediction-service/tests/`](../../prediction-service/tests/) cover the following areas:

| Category | Test Modules | Verified Capabilities |
| :--- | :--- | :--- |
| **API & Configuration** | `test_api.py`, `test_config.py`, `test_logging_config.py`, `test_metrics.py` | FastAPI endpoints, `/model/active` disk fallback status, startup fail-fast validation in `KubeGuardConfig.from_env()`, JSON/text logging, Prometheus metrics |
| **Feature & Rule Engine** | `test_feature_service.py`, `test_feature_store.py`, `test_rule_engine.py`, `test_worker.py` | PromQL feature calculation, SQLite/DB observation persistence, deterministic risk scoring (`LOW`/`MEDIUM`/`HIGH`), background monitoring loop |
| **Incident Correlation** | `test_incident_alerts.py`, `test_incident_manager.py`, `test_incident_store.py` | Incident creation, grace-period auto-resolution, Alertmanager correlation, timeline and signal storage |
| **ML Model & Governance** | `test_model_store.py`, `test_model_lifecycle.py`, `test_model_compatibility.py`, `test_model_registry.py`, `test_model_registry_persistence.py`, `test_ml_governance.py` | Artifact atomic persistence, `CANDIDATE` → `VALIDATED` → `CANARY` → `ACTIVE` → `SUPERSEDED` states, compatibility checks, shadow canary isolation, evaluation & rollback |
| **Auto-Healing & Webhooks** | `test_healing.py`, `test_webhook_healing.py`, `test_auto_healing_e2e.py` | Cooldowns, hourly action caps, namespace/workload exclusions, dry-run enforcement, HMAC-SHA256 webhook safeguards, Kind E2E auto-healing |
| **HA, DR & Chaos** | `test_storage_ha.py`, `test_disaster_recovery.py`, `test_chaos_engineering.py` | Distributed locks, stale lock reclamation, streaming SHA-256 backup/verify/restore, Level 1–5 fault injection and chaos safety invariants |
| **Multi-Cluster Fleet** | `test_fleet.py`, `test_fleet_governance.py` | Cluster registration, heartbeats, idempotent event sync, model distribution rollouts, declarative policy schema validation and drift reconciliation |
| **Security & Observability** | `test_security_hardening.py`, `test_prometheusrule.py` | Constant-time auth comparison, SSRF/URL scheme checks, model payload size bounds, PrometheusRule definitions |

---

## 5. CLI Test Suite Breakdown

The 12 test modules in [`cli/kubeguard_cli/tests/`](../../cli/kubeguard_cli/tests/) verify the Typer CLI (`kubeguard`) defined in [`cli/kubeguard_cli/main.py`](../../cli/kubeguard_cli/main.py):

| Test Module | Target Command / Utility |
| :--- | :--- |
| `test_version.py` | `kubeguard version` |
| `test_install.py` | `kubeguard install` (preflight checks, dry-run, Helm invocation) |
| `test_uninstall.py` | `kubeguard uninstall` |
| `test_status.py` | `kubeguard status` |
| `test_diagnostics.py` | `kubeguard health` and `kubeguard diagnostics` |
| `test_pods.py` | `kubeguard pods` |
| `test_alerts.py` | `kubeguard alerts` |
| `test_incidents.py` | `kubeguard incidents` |
| `test_healing.py` | `kubeguard healing status` / `history` |
| `test_model.py` | `kubeguard model status` / `list` / `rollback` / `runs` / `evaluate` / `approve` |
| `test_backup.py` | `kubeguard backup create` / `verify` / `restore` |
| `test_utils.py` | `helm.py`, `kubectl.py`, `output.py`, `portforward.py` helpers |

---

## 6. Feature Service, Benchmark & SRE Test Suites

- **Feature Service (`feature-service/tests/test_feature_service.py`)**: Tests time-series metric extraction (`cpu_current`, `cpu_average`, `cpu_max`, `cpu_min`, `cpu_trend`, `memory_*`, `restart_count`) and linear regression slope computations.
- **Benchmarks (`benchmarks/tests/test_benchmark_harness.py`)**: Tests the workload benchmarking harness under [`benchmarks/`](../../benchmarks/).
- **SRE Suite (`tests/sre/`)**:
  - `test_dependency_failures.py`: Verifies database lock/failure handling and safety defaults.
  - `test_sre_integration.py`: Verifies Prometheus metric registry exposition and SLO calculations.
  - `deploy_sre_env.ps1`: PowerShell helper to provision an isolated `kubeguard-sre-e2e` Kind cluster.

---

## 7. Helm Chart & Security Validation

### Helm Lint & Template Rendering
Validate default values and all pre-configured environment overlays (`values-development.yaml`, `values-production.yaml`, `values-fleet.yaml`):

```bash
# Lint chart
helm lint helm/kubeguard

# Render default templates
helm template kubeguard helm/kubeguard --namespace kubeguard

# Validate environment overlays (matches CI security-scan job)
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-development.yaml > /dev/null
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-production.yaml > /dev/null
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-fleet.yaml > /dev/null
```

PowerShell equivalent (using `$null` instead of `/dev/null`):
```powershell
helm lint helm/kubeguard
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-development.yaml | Out-Null
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-production.yaml | Out-Null
helm template kubeguard helm/kubeguard -n kubeguard -f helm/kubeguard/values-fleet.yaml | Out-Null
```

### Static Security Linting (`bandit`)
CI runs Bandit against both the prediction service and CLI packages:
```bash
bandit -r prediction-service/src cli/kubeguard_cli -ll -ii
```

---

## 8. GitHub Actions CI/CD Workflows

Three workflows exist under [`.github/workflows/`](../../.github/workflows/):

### 1. Continuous Integration ([`ci.yml`](../../.github/workflows/ci.yml))
- **Triggers**: `push` and `pull_request` targeting `main`.
- **Jobs**:
  1. `test` (*Unit Tests*): Python 3.11, installs `prediction-service/requirements.txt` and `./cli[dev]`, runs `pytest prediction-service/tests cli/kubeguard_cli/tests -v`.
  2. `helm-validation` (*Helm Chart Validation*): Runs `helm lint helm/kubeguard` and `helm template kubeguard helm/kubeguard --namespace kubeguard`.
  3. `build-validation` (*Package Build Validation*): Builds the CLI wheel (`python -m build cli/`) and performs a Docker dry-run build (`prediction-service/Dockerfile`, `push: false`).
  4. `security-scan` (*Security & Vulnerability Audit*): Runs `bandit -r prediction-service/src cli/kubeguard_cli -ll -ii` and renders all three Helm overlays (`values-development.yaml`, `values-production.yaml`, `values-fleet.yaml`).

### 2. Auto-Healing E2E Validation ([`e2e.yml`](../../.github/workflows/e2e.yml))
- **Triggers**: `push` and `pull_request` targeting `main`, plus `workflow_dispatch`.
- **Flow**: Provisions a Kind cluster (`kubeguard-e2e`), builds and loads the local `kubeguard-prediction-service:0.1.6` Docker image, applies E2E manifests (`kubernetes/manifests/e2e-namespace.yaml`, `kubeguard-namespace.yaml`, `e2e-healing-test.yaml`), installs the Helm chart with `healing.enabled=true` and `healing.dryRun=true`, runs `pytest prediction-service/tests/test_auto_healing_e2e.py -v`, and collects pod/log diagnostics on failure.

### 3. Release Automation ([`release.yml`](../../.github/workflows/release.yml))
- **Triggers**: Git tags matching `v*`.
- **Flow**: Runs `test` first, then fans out into:
  - `docker-release`: Builds and pushes container image to `ghcr.io/<owner>/kubeguard-prediction-service`.
  - `helm-release`: Packages and pushes Helm OCI chart to `oci://ghcr.io/<owner>/charts`.
  - `cli-release`: Builds wheel/sdist under `cli/` and uploads to PyPI via `twine` if `PYPI_API_TOKEN` is configured.

---

## 9. Pre-Commit Verification Checklist

Before committing changes on an independent development branch:

1. **Check Branch & Clean Isolation**:
   ```bash
   git status
   git diff --stat
   ```
   Confirm only intended files are modified/added and production branches (`main`, `master`) are untouched.
2. **Run Targeted Tests**:
   ```powershell
   python -m pytest prediction-service/tests cli/kubeguard_cli/tests -v
   ```
3. **Validate Helm Manifests (if chart files changed)**:
   ```powershell
   helm lint helm/kubeguard
   ```
4. **Verify Staging Area**:
   ```bash
   git diff --cached --name-only
   ```
   Ensure no local artifacts (such as `.db`, `.joblib`, `.pyc`, or temporary outputs) are staged.
