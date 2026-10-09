# KubeGuard AI — SRE Test & Integration Environment (Phase 34)

This directory contains the scripts, test suites, and deployment instructions for isolated SRE integration testing, dependency failover validation, and cluster load testing.

## Directory Contents

- `deploy_sre_env.ps1`: PowerShell script to deploy isolated Kind cluster `kubeguard-sre-e2e` and Helm release.
- `test_dependency_failures.py`: Pytest suite for database lock/failure recovery and safety default verification.
- `test_sre_integration.py`: Pytest suite for Prometheus metric registry exposition and SLO error budget calculations.
- `README.md`: Setup and execution guide.

## Prerequisites

1. **Docker Engine**: Running Docker Desktop host daemon.
2. **Kind**: Kubernetes-in-Docker CLI installed (`kind`).
3. **kubectl & Helm**: Installed and configured.

## Quick Start Commands

### Deploy Isolated Kind SRE Environment
```powershell
.\tests\sre\deploy_sre_env.ps1
```

### Run SRE Unit & Failover Tests
```bash
pytest tests/sre/test_dependency_failures.py tests/sre/test_sre_integration.py
```

### Teardown Environment
```powershell
kind delete cluster --name kubeguard-sre-e2e
```
