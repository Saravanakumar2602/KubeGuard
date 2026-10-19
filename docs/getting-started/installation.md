# KubeGuard Installation Guide

## Overview
KubeGuard can be deployed to any standard Kubernetes 1.24+ cluster using the official `kubeguard` CLI or directly with Helm v3.
The CLI automatically resolves the version-pinned OCI chart hosted on GitHub Container Registry (GHCR), meaning users worldwide do not need to clone the source repository.

---

## Prerequisites
- **Kubernetes**: 1.24+
- **kubectl**: Installed and on `PATH` with active context credentials
- **Helm**: 3.8+ (for OCI registry support)
- **Python**: 3.9, 3.10, 3.11, 3.12, or 3.13 (for the CLI)
- **Prometheus**: Cluster monitoring stack (e.g. `kube-prometheus-stack`) running in the cluster

---

## 1. Quick Install via KubeGuard CLI (Recommended)

Install the CLI from PyPI:
```bash
pip install kubeguard-cli
```

Verify your cluster connectivity:
```bash
kubectl cluster-info
```

Run the guided, pre-flight verified installer:
```bash
kubeguard install
```

This runs pre-flight checks, displays the active cluster context and chart version, validates templates, and deploys KubeGuard into the `kubeguard` namespace.

To test without deploying:
```bash
kubeguard install --dry-run
```

To install from a local checkout during development:
```bash
kubeguard install --chart-path ./helm/kubeguard
```

---

## 2. Install directly via Helm OCI

```bash
helm install kubeguard oci://ghcr.io/saravanakumar2602/charts/kubeguard \
  --namespace kubeguard \
  --create-namespace \
  --version 0.1.7
```

---

## 3. Deployment Profiles

KubeGuard provides three values profiles located in `helm/kubeguard/`:

### Development Profile (`values-development.yaml`)
Ideal for local testing (Kind / Minikube). Uses SQLite storage, 1 replica, and minimal CPU/RAM requests.

```bash
kubectl create namespace kubeguard

helm install kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  -f ./helm/kubeguard/values-development.yaml
```

### 2. Production Profile (`values-production.yaml`)
Designed for high availability. Uses PostgreSQL backend, 2 replicas, strict Secret references, and Grafana dashboard provisioning.

```bash
kubectl create namespace kubeguard

helm install kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  -f ./helm/kubeguard/values-production.yaml
```

### 3. Fleet Agent Profile (`values-fleet.yaml`)
Configures KubeGuard as a edge cluster agent communicating with a central Fleet Hub.

```bash
kubectl create namespace kubeguard

helm install kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  -f ./helm/kubeguard/values-fleet.yaml
```

---

## Secret Management
In production, database passwords and API tokens should be managed via external secrets or Kubernetes Secrets.

```yaml
database:
  backend: postgresql
  postgresql:
    existingSecret: "kubeguard-postgres-credentials"
    secretKey: "db-password"
```

---

## Uninstall & Data Preservation
Uninstalling the Helm release preserves persistent state (PVCs and PostgreSQL databases are not deleted automatically).

```bash
helm uninstall kubeguard --namespace kubeguard
```
