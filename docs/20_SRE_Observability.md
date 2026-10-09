# KubeGuard AI — SRE Observability & Service Level Objectives (Phase 34)

## 1. Overview

Phase 34 establishes the SRE observability baseline for KubeGuard AI. It defines Service Level Indicators (SLIs), Service Level Objectives (SLOs), Error Budget calculations, Prometheus Alerting Rules, and Grafana Operational Dashboards.

---

## 2. Service Level Objectives (SLOs) & SLI Definitions

| SLI Category | Indicator Definition | Prometheus Metric Query | Target SLO | Aggregation Window | Error Budget Window |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **API Availability** | Ratio of non-5xx HTTP responses to total HTTP requests | `(sum(rate(kubeguard_http_requests_total{status!~"5.."}[5m])) / sum(rate(kubeguard_http_requests_total[5m]))) * 100` | **99.9%** | 30 days | 0.1% (~43.2 min downtime/mo) |
| **API Latency (p95)** | 95th percentile HTTP request processing latency | `histogram_quantile(0.95, sum(rate(kubeguard_prediction_duration_seconds_bucket[5m])) by (le))` | **< 500ms** | 30 days | 5.0% of requests exceeding 500ms |
| **Worker Cycle Vitality** | Ratio of successful background monitoring cycles to total cycles | `(sum(rate(kubeguard_monitoring_cycles_total[5m])) / (sum(rate(kubeguard_monitoring_cycles_total[5m])) + sum(rate(kubeguard_monitoring_cycle_failures_total[5m])))) * 100` | **99.5%** | 30 days | 0.5% failed cycles |
| **Database Latency (p95)**| 95th percentile database write/read transaction duration | `histogram_quantile(0.95, sum(rate(kubeguard_database_transaction_duration_seconds_bucket[5m])) by (le))` | **< 50ms** | 30 days | 5.0% of transactions exceeding 50ms |
| **Fleet Agent Sync** | Percentage of agent telemetry batches processed within buffer window | `(1 - (kubeguard_fleet_agent_buffer_size / 500)) * 100` | **99.0%** | 30 days | 1.0% buffer saturation |

---

## 3. Prometheus Alerting Rules

The Helm chart includes `helm/kubeguard/templates/prometheusrule.yaml` with the following SRE operational alerts:

1. `KubeGuardAPIErrorRateElevated` (Critical): Triggers when 5xx HTTP response rate > 5% for 2m.
2. `KubeGuardAPILatencyElevated` (Warning): Triggers when p95 prediction API latency > 500ms for 3m.
3. `KubeGuardDatabaseOperationErrors` (Critical): Triggers when database errors > 5 over 5 minutes.
4. `KubeGuardFleetSyncBacklog` (Warning): Triggers when Fleet agent sync buffer exceeds 100 events for 5m.
5. `KubeGuardPrometheusQueryFailures` (Warning): Triggers when PromQL collector query failures > 5 over 5 minutes.
6. `KubeGuardWorkerDown` (Critical): Triggers when background worker health ping is 0 for 2m.
7. `KubeGuardHighRiskPod` (Critical): Triggers when pod risk score >= 60 for 2m.

---

## 4. Grafana SRE Operations Dashboard

The Grafana dashboard at `grafana/kubeguard-operations-dashboard.json` features 6 dedicated monitoring sections:

- **Section A**: Platform Health (Worker vitality, Monitoring cycle rate, Cycle failures, API p95 latency)
- **Section B**: Workload Health (Monitored pods, Anomalies, High-risk pod count)
- **Section C**: ML Model Lifecycle (Active model version, Retraining operations, Accuracy)
- **Section D**: Multi-Cluster Fleet Governance (Fleet cluster state, Ingestion throughput, Sync failures)
- **Section E**: SRE Observability & Service Health (API availability %, DB transaction latency, Fleet buffer depth)
- **Section F**: Recovery & Audit (Backup operations, Restore operations, Lock acquisitions)
