# KubeGuard AI — Multi-Cluster Fleet Observability & Edge Synchronization

**Phase 28 Target Classification:** `Production Fleet Observability Validated`  
**Document Version:** 1.0.0  
**Application Version:** 0.1.6  

---

## 1. Executive Summary & Architecture Overview

KubeGuard AI Phase 28 extends KubeGuard from a single-cluster / HA Kubernetes reliability platform into a multi-cluster fleet observability platform. Using a hub-and-spoke architecture, lightweight KubeGuard cluster agents run within each Kubernetes cluster and stream telemetry summaries, heartbeat statuses, and incident contexts to a centralized KubeGuard Fleet Hub.

```
                    KUBEGUARD FLEET HUB
                           │
          ┌────────────────┼────────────────┐
          │                │                │
          ▼                ▼                ▼
      Cluster A        Cluster B        Cluster C
          │                │                │
       Agent A          Agent B          Agent C
          │                │                │
          └────────────────┼────────────────┘
                           │
                    Fleet Telemetry
                           │
          ┌────────────────┼────────────────┐
          ▼                ▼                ▼
       Health           Incidents          Risk
       Status           & Alerts          Trends
                           │
                           ▼
                   Central Dashboard
```

> **CRITICAL SECURITY BOUNDARY**: Cross-cluster auto-healing is explicitly **NOT** allowed. The Fleet Hub does not execute remote remediation actions (`RESTART_POD`, `ROLLOUT_RESTART`, `POD_EVICT`, `WEBHOOK`) on spoke clusters. Cluster-local auto-healing remains cluster-local.

---

## 2. Core Components

### 2.1 Cluster Registry (`ClusterRegistry`)
Manages immutable cluster identities (`cluster_id`), registration metadata, region (`ap-south-1`, etc.), environment (`production`, `staging`), Kubernetes version, KubeGuard version, and heartbeat statuses (`ONLINE`, `DEGRADED`, `OFFLINE`).

### 2.2 Synchronization Engine (`FleetSyncEngine`)
Ingests telemetry summaries and incident batches from cluster agents. Ensures idempotency via sequence ACK checkpoints (`last_acknowledged_sequence`) and deduplicates incident records using the globally unique composite key (`cluster_id + local_incident_id`).

### 2.3 Edge Event Buffer (`LocalEventBuffer`)
A bounded, thread-safe SQLite FIFO buffer (`max_events=10000`) operating within edge cluster agents. If the Fleet Hub becomes unreachable, local monitoring, anomaly detection, risk scoring, and local healing continue uninterrupted. Events are buffered locally and replayed automatically upon Hub reconnection.

### 2.4 Fleet Security & Token Authorizer (`FleetAuthorizer`)
Enforces Bearer / `X-API-Token` authentication across all `/fleet/*` REST endpoints. Differentiates roles (`fleet_admin`, `cluster_agent`, `read_only`).

---

## 3. Fleet Database Schema (Migration V4)

Migration V4 introduces 5 fleet-level tables:
1. `fleet_clusters`: Stores registered cluster metadata, region, status, and last seen timestamp.
2. `fleet_heartbeats`: Ingests lightweight agent heartbeats and sync sequence numbers.
3. `fleet_sync_state`: Maintains sequence ACK checkpoints for each cluster.
4. `fleet_incidents`: Aggregates incidents across clusters with unique constraint (`cluster_id`, `local_incident_id`).
5. `fleet_telemetry`: Stores aggregated health trends, CPU/memory summaries, and anomaly counts.

---

## 4. Operational Workflows & CLI Commands

### 4.1 Cluster Agent Registration
```bash
# Agents register via POST /fleet/clusters/register
curl -X POST http://kubeguard-fleet-hub:8000/fleet/clusters/register \
  -H "Authorization: Bearer <FLEET_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{
    "cluster_id": "cluster-chennai-01",
    "cluster_name": "Chennai Production Cluster",
    "region": "ap-south-1",
    "environment": "production"
  }'
```

### 4.2 CLI Fleet Subcommands
```bash
# List all registered fleet clusters
kubeguard fleet clusters --region ap-south-1

# Display high-level fleet health summary
kubeguard fleet health

# Query aggregated fleet incidents
kubeguard fleet incidents --risk-level HIGH --limit 20
```

---

## 5. Security & Isolation Guarantee Checklist

- [x] Multi-cluster fleet functionality disabled by default (`fleet.enabled = false`).
- [x] Absolute boundary against cross-cluster auto-healing (Hub possesses no remote cluster execution endpoints).
- [x] Edge clusters continue local monitoring and healing during Hub disconnections.
- [x] Bounded FIFO event buffer prevents disk exhaustion during network partitions.
- [x] Sequence ACK checkpoints prevent duplicate event ingestion.
- [x] 214 total unit/integration tests passing (0 failures).
