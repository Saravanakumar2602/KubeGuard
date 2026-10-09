# KubeGuard Installation Guide

## Overview
KubeGuard can be deployed to any standard Kubernetes 1.24+ cluster using Helm v3.

---

## Prerequisites
- Kubernetes cluster (v1.24+)
- `kubectl` configured with cluster-admin access
- `helm` v3.8+
- Prometheus Stack (e.g. `kube-prometheus-stack`) installed for telemetry scraping

---

## Deployment Profiles

KubeGuard provides three values profiles located in `helm/kubeguard/`:

### 1. Development Profile (`values-development.yaml`)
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
