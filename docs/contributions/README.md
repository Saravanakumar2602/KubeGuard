# Independent Documentation Workspace (`docs/contributions/`)

This directory contains independent, non-intrusive documentation contributions authored on the `sanjushree-dev` branch. It expands the KubeGuard AI documentation suite with comprehensive technical references without modifying any existing application source code, Helm manifests, or collaborative repository files.

---

## Documentation Index

| Document | Purpose | Primary Source References |
| :--- | :--- | :--- |
| [Complete REST API & Fleet Endpoint Reference](API_REFERENCE_COMPLETE.md) | Full reference for all HTTP endpoints across Health, Diagnostics, Predictions, Incidents, Auto-Healing, Model Governance, and Multi-Cluster Fleet APIs | [`prediction-service/src/api.py`](../../prediction-service/src/api.py), [`prediction-service/src/fleet/protocol.py`](../../prediction-service/src/fleet/protocol.py) |
| [Testing, Validation & CI/CD Guide](TESTING_AND_CI_GUIDE.md) | Comprehensive test suite inventory, Windows/Linux local test execution instructions, Helm/Bandit validation, and GitHub Actions workflow reference | [`pyproject.toml`](../../pyproject.toml), [`pytest.ini`](../../pytest.ini), [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), [`.github/workflows/e2e.yml`](../../.github/workflows/e2e.yml), [`.github/workflows/release.yml`](../../.github/workflows/release.yml) |
| [Developer Architecture, Schema & Configuration Reference](DEVELOPER_ARCHITECTURE_AND_SCHEMA.md) | Deep-dive guide to service boundaries, PromQL queries, 11-feature ML pipeline, deterministic rule weights, V1–V5 database schema, config validation, Prometheus metrics, and CLI commands | [`prediction-service/src/config.py`](../../prediction-service/src/config.py), [`prediction-service/src/rule_engine.py`](../../prediction-service/src/rule_engine.py), [`prediction-service/src/storage/migrations.py`](../../prediction-service/src/storage/migrations.py), [`prediction-service/src/metrics.py`](../../prediction-service/src/metrics.py), [`cli/kubeguard_cli/main.py`](../../cli/kubeguard_cli/main.py) |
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
