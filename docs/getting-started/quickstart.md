# KubeGuard Quickstart Guide

Get started with KubeGuard AI monitoring in 5 steps.

---

## Step 1 — Deploy KubeGuard
Deploy KubeGuard using the local development profile:

```bash
kubectl create namespace kubeguard

helm install kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  -f ./helm/kubeguard/values-development.yaml
```

---

## Step 2 — Verify Installation & Run Diagnostics
Check the status of pods and run operator diagnostics:

```bash
kubectl get pods -n kubeguard

kubeguard diagnostics
```

Expected output:
```
KubeGuard Diagnostics
=====================
  API                  HEALTHY        
  Database             HEALTHY        
  Prometheus           HEALTHY        
  Kubernetes API       HEALTHY        
  Worker               HEALTHY        
  Active Model         v1             
  Model Integrity      VERIFIED       
  Fleet                DISABLED       
  Healing              DISABLED       
  Configuration        VALID          
-------------------------------------
Overall: HEALTHY
```

---

## Step 3 — Inspect Monitored Pod Risk Scores
Inspect pod risk predictions computed by the Isolation Forest model and rule engine:

```bash
kubeguard pods --namespace demo
```

---

## Step 4 — Inspect Incidents
View active or historical incident correlations:

```bash
kubeguard incidents
```

---

## Step 5 — Safety Defaults Overview
By default:
- Auto-healing is **DISABLED** (`healing.enabled = false`).
- Dry-run mode is **ENABLED** (`healing.dryRun = true`).
- Fleet distribution is **DISABLED** (`fleet.enabled = false`).

To test auto-healing safely, inspect dry-run recommendations via `kubeguard healing history`.
