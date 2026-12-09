# KubeGuard AI — Prometheus Alerting Rules & Grafana Operations Guide

This guide documents all **PrometheusRule** alerting definitions across the Helm chart ([`helm/kubeguard/templates/prometheusrule.yaml`](../../helm/kubeguard/templates/prometheusrule.yaml)) and standalone manifests ([`kubernetes/manifests/kubeguard-prometheusrule.yaml`](../../kubernetes/manifests/kubeguard-prometheusrule.yaml)), together with every panel and PromQL query in the **KubeGuard Operations** Grafana dashboard ([`grafana/kubeguard-operations-dashboard.json`](../../grafana/kubeguard-operations-dashboard.json)).

---

## Table of Contents

1. [Alerting Overview & Enablement](#1-alerting-overview--enablement)
2. [Workload Risk & Anomaly Alerts](#2-workload-risk--anomaly-alerts)
3. [Platform Self-Observability, API & Fleet Alerts](#3-platform-self-observability-api--fleet-alerts)
4. [Grafana Operations Dashboard Panel Reference](#4-grafana-operations-dashboard-panel-reference)
5. [Alert-to-Runbook Response Mapping](#5-alert-to-runbook-response-mapping)
6. [Verification & PromQL Query Examples](#6-verification--promql-query-examples)

---

## 1. Alerting Overview & Enablement

KubeGuard packages Prometheus Operator `PrometheusRule` (`monitoring.coreos.com/v1`) resources under the `kubeguard.rules` group, labeled with `release: kube-prometheus-stack`.

- **Helm Chart Enablement**: Set `prometheusRule.enabled=true` and `serviceMonitor.enabled=true` (automatic in [`values-production.yaml`](../../helm/kubeguard/values-production.yaml)).
- **Standalone Deployment**: Apply [`kubernetes/manifests/kubeguard-servicemonitor.yaml`](../../kubernetes/manifests/kubeguard-servicemonitor.yaml) and [`kubernetes/manifests/kubeguard-prometheusrule.yaml`](../../kubernetes/manifests/kubeguard-prometheusrule.yaml).
- **Grafana Dashboard Provisioning**: Controlled via `grafanaDashboard.enabled` (`true` by default in `values.yaml`), rendering [`grafana-dashboard.yaml`](../../helm/kubeguard/templates/grafana-dashboard.yaml).

---

## 2. Workload Risk & Anomaly Alerts

These 5 critical alerts monitor Kubernetes workloads watched by KubeGuard across `MONITOR_NAMESPACES`:

| Alert Name | PromQL Expression | `for` | Severity | Trigger Condition |
| :--- | :--- | :--- | :--- | :--- |
| `KubeGuardHighRiskPod` | `kubeguard_pod_risk_score >= 60` | `2m` | `critical` | Combined ML + heuristic risk score reaches `HIGH` tier (`>= 60`) |
| `KubeGuardPodAnomaly` | `kubeguard_pod_anomaly == 1` | `2m` | `critical` | Isolation Forest model continuously flags pod behavior as anomalous |
| `KubeGuardMemoryGrowth` | `kubeguard_pod_memory_trend_bytes_per_second > 1000` | `2m` | `critical` | Active memory working set growth exceeds `1000 bytes/sec` |
| `KubeGuardCPUTrend` | `kubeguard_pod_cpu_trend > 0.0001` | `2m` | `critical` | CPU usage trend slope exceeds `0.0001 cores/sec` |
| `KubeGuardPodRestart` | `kubeguard_pod_restart_count >= 4` | `2m` | `critical` | Container restarts reach or exceed critical threshold of `4` |

> **Label Note**: Because Prometheus scrape jobs preserve pod/namespace labels exported by KubeGuard (`pod`, `namespace`), Alertmanager notifications reference `$labels.exported_pod` and `$labels.exported_namespace` when `honor_labels` is `false`.

---

## 3. Platform Self-Observability, API & Fleet Alerts

These alerts monitor the health, latency, database reliability, and fleet synchronization of KubeGuard itself:

| Alert Name | PromQL Expression | `for` | Severity | Scope |
| :--- | :--- | :--- | :--- | :--- |
| `KubeGuardWorkerDown` | `kubeguard_worker_healthy == 0` | `2m` | `critical` | Helm + Standalone |
| `KubeGuardMonitoringFailures` | `increase(kubeguard_monitoring_cycle_failures_total[5m]) > 2` | `2m` | `warning` | Helm + Standalone |
| `KubeGuardPredictionFailures` | `increase(kubeguard_pod_predictions_total{result="failure"}[5m]) > 5` | `2m` | `warning` | Helm + Standalone |
| `KubeGuardHealingFailure` | `increase(kubeguard_healing_failures_total[10m]) > 0` | `2m` | `warning` | Helm + Standalone |
| `KubeGuardAPIErrorRateElevated` | `(sum(rate(kubeguard_http_requests_total{status=~"5.."}[5m])) / sum(rate(kubeguard_http_requests_total[5m]))) * 100 > 5` | `2m` | `critical` | Helm chart |
| `KubeGuardAPILatencyElevated` | `histogram_quantile(0.95, sum(rate(kubeguard_prediction_duration_seconds_bucket[5m])) by (le)) > 0.5` | `3m` | `warning` | Helm chart |
| `KubeGuardDatabaseOperationErrors` | `increase(kubeguard_database_operation_errors_total[5m]) > 5` | `2m` | `critical` | Helm chart |
| `KubeGuardFleetSyncBacklog` | `kubeguard_fleet_agent_buffer_size > 100` | `5m` | `warning` | Helm chart |
| `KubeGuardPrometheusQueryFailures` | `increase(kubeguard_prometheus_query_failures_total[5m]) > 5` | `2m` | `warning` | Helm chart |

---

## 4. Grafana Operations Dashboard Panel Reference

The **KubeGuard Operations** dashboard ([`grafana/kubeguard-operations-dashboard.json`](../../grafana/kubeguard-operations-dashboard.json)) organizes telemetry into six operational sections:

### Section A — Platform Health

| Panel Title | Visualization | PromQL Target |
| :--- | :--- | :--- |
| `Worker Vitality` | `stat` | `kubeguard_worker_healthy` |
| `Monitoring Cycles (Rate)` | `stat` | `rate(kubeguard_monitoring_cycles_total[5m])` |
| `Cycle Failures` | `stat` | `sum(increase(kubeguard_monitoring_cycle_failures_total[5m])) or vector(0)` |
| `API Request Latency (p95)` | `stat` | `histogram_quantile(0.95, sum(rate(kubeguard_prediction_duration_seconds_bucket[5m])) by (le)) or vector(0)` |

### Section B — Workload Health

| Panel Title | Visualization | PromQL Target |
| :--- | :--- | :--- |
| `Monitored Pods` | `stat` | `sum(kubeguard_pods_monitored) or vector(0)` |
| `LOW Risk Pods` | `stat` | `sum(kubeguard_pod_risk_level{level="LOW"}) or vector(0)` |
| `MEDIUM Risk Pods` | `stat` | `sum(kubeguard_pod_risk_level{level="MEDIUM"}) or vector(0)` |
| `HIGH Risk Pods` | `stat` | `sum(kubeguard_pod_risk_level{level="HIGH"}) or vector(0)` |

### Section C — Healing

| Panel Title | Visualization | PromQL Target(s) |
| :--- | :--- | :--- |
| `Healing Actions Executed` | `timeseries` | `sum(rate(kubeguard_healing_actions_total[5m])) by (action, status)` |
| `Blocked Healing Actions (Cooldown / Rate Limit)` | `timeseries` | `sum(rate(kubeguard_healing_cooldown_blocked_total[5m])) or vector(0)`, `sum(rate(kubeguard_healing_rate_limit_blocked_total[5m])) or vector(0)` |

### Section D — ML Governance

| Panel Title | Visualization | PromQL Target(s) |
| :--- | :--- | :--- |
| `Active Model Version & Sync` | `timeseries` | `kubeguard_active_model_version`, `sum(rate(kubeguard_model_sync_total[5m]))` |
| `Artifact Integrity & Verification Failures` | `stat` | `sum(increase(kubeguard_model_artifact_verification_failures_total[1h])) or vector(0)` |

### Section E — Fleet Synchronization & SRE Observability

| Panel Title | Visualization | PromQL Target(s) |
| :--- | :--- | :--- |
| `Fleet Agent Connectivity & Sync` | `timeseries` | `kubeguard_fleet_agents_total or vector(0)`, `sum(rate(kubeguard_fleet_sync_total[5m])) or vector(0)` |
| `Fleet Drift & Sync Failures` | `stat` | `sum(kubeguard_fleet_drift_total) or vector(0)`, `sum(increase(kubeguard_fleet_sync_failures_total[1h])) or vector(0)` |
| `API Availability & 5xx Error Rate` | `timeseries` | `(sum(rate(kubeguard_http_requests_total{status=~"5.."}[5m])) / sum(rate(kubeguard_http_requests_total[5m]))) * 100 or vector(0)` |
| `Database Transaction & Query Latency (p95)` | `timeseries` | `histogram_quantile(0.95, sum(rate(kubeguard_database_transaction_duration_seconds_bucket[5m])) by (le)) or vector(0)` |

### Section F — Recovery & Audit

| Panel Title | Visualization | PromQL Target(s) |
| :--- | :--- | :--- |
| `Backup, Restore & Lock Acquisition Telemetry` | `timeseries` | `sum(rate(kubeguard_backup_operations_total[5m])) or vector(0)`, `sum(rate(kubeguard_restore_operations_total[5m])) or vector(0)`, `sum(rate(kubeguard_lock_acquisitions_total[5m])) or vector(0)` |

---

## 5. Alert-to-Runbook Response Mapping

| Firing Alert | First Inspection Step | Related Documentation |
| :--- | :--- | :--- |
| `KubeGuardHighRiskPod` / `KubeGuardMemoryGrowth` / `KubeGuardCPUTrend` | Run `kubeguard pods` and `kubeguard incidents` to inspect signals and timeline | [Complete API Reference](API_REFERENCE_COMPLETE.md), [Developer Architecture](DEVELOPER_ARCHITECTURE_AND_SCHEMA.md) |
| `KubeGuardWorkerDown` / `KubeGuardMonitoringFailures` | Check `GET /diagnostics` and `kubeguard diagnostics` for Prometheus or DB status | [Operator Runbook](OPERATOR_RUNBOOK_AND_TROUBLESHOOTING.md) |
| `KubeGuardHealingFailure` | Inspect `kubeguard healing history` and pod RBAC permissions | [Reliability, Security & DR Guide](RELIABILITY_SECURITY_AND_DR_GUIDE.md) |
| `KubeGuardDatabaseOperationErrors` | Verify PVC permissions (SQLite) or PostgreSQL connection pool health | [Operator Runbook](OPERATOR_RUNBOOK_AND_TROUBLESHOOTING.md), [CLI & Storage Internals](CLI_AND_STORAGE_INTERNALS_GUIDE.md) |
| `KubeGuardFleetSyncBacklog` | Check Hub reachability, `kubeguard fleet health`, and `POST /fleet/reconcile` | [Benchmarks & Fleet Operations](BENCHMARKS_AND_FLEET_OPERATIONS_GUIDE.md) |

---

## 6. Verification & PromQL Query Examples

```bash
# Inspect rendered PrometheusRule YAML from the Helm chart
helm template kubeguard ./helm/kubeguard \
  --namespace kubeguard \
  --set prometheusRule.enabled=true \
  -s templates/prometheusrule.yaml

# Verify live PrometheusRules deployed in cluster
kubectl get prometheusrule -n kubeguard

# Check raw KubeGuard /metrics endpoint directly
kubectl port-forward -n kubeguard svc/kubeguard 8000:8000
curl -s http://localhost:8000/metrics | grep '^kubeguard_'
```
