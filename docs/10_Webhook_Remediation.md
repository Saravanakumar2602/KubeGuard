# Phase 24 — Enterprise Observability & Custom Webhook Remediation

## Overview

Phase 24 extends KubeGuard AI from Kubernetes-native remediation actions (`RESTART_POD`, `ROLLOUT_RESTART`, `POD_EVICT`) to external enterprise orchestration systems via **Custom Webhook Remediation** (`WEBHOOK`).

Instead of requiring KubeGuard to directly manipulate cluster resources for complex custom pipelines, KubeGuard can now securely dispatch authenticated HTTP/HTTPS webhooks to external orchestrators (Argo Workflows, Ansible Automation Controller, ServiceNow, PagerDuty, or custom microservices).

---

## Unified Remediation Pipeline Architecture

Custom Webhook remediation is fully integrated into KubeGuard's strict multi-stage safety pipeline. It is **NOT** a standalone sideband channel:

```
Incident → Healing Policy → Action Selector → Distributed DB Lock → Cooldown & Rate Limits → Webhook Executor → Verification → Audit & Metrics
```

### Safety & Guardrails
1. **Disabled by Default**: `webhook_enabled: false` and `allowedActions: ["restart"]`.
2. **Global & Per-Action Controls**: Evaluated against high-risk requirements, excluded namespaces, cooldown timers (e.g. 300s), and hourly rate limits (e.g. 3 actions/hr).
3. **Distributed Locking**: Atomic PostgreSQL / SQLite DB locks (`healing_lock:<namespace>:<workload>`) ensure only one replica dispatches a webhook for a given workload.
4. **HMAC SHA-256 Signature Verification**: Requests include an `X-KubeGuard-Signature` header calculated using a shared secret key.

---

## Configuration Reference

### Environment Variables

| Variable | Type | Default | Description |
|---|---|---|---|
| `WEBHOOK_ENABLED` | boolean | `false` | Enable or disable custom webhook remediation |
| `WEBHOOK_URL` | string | `""` | Target HTTP/HTTPS endpoint URL |
| `WEBHOOK_METHOD` | string | `POST` | HTTP Method (`POST`, `PUT`, `PATCH`) |
| `WEBHOOK_HEADERS` | string | `""` | Comma-separated custom headers (`Header: Value`) |
| `WEBHOOK_TIMEOUT_SECONDS` | float | `10.0` | Timeout in seconds for HTTP response |
| `WEBHOOK_SECRET` | string | `""` | Secret key for HMAC SHA-256 signature generation |

### Helm Values (`values.yaml`)

```yaml
webhook:
  enabled: true
  url: "https://automation.internal/api/v1/remediate"
  method: "POST"
  headers: "X-Cluster-Env: production, X-Source: KubeGuard"
  timeoutSeconds: 10
  existingSecret: "kubeguard-webhook-secret"
  secretKey: "webhook-secret"

healing:
  enabled: true
  dryRun: false
  allowedActions: "restart,rollout_restart,pod_evict,webhook"
```

---

## Webhook Payload Schema

KubeGuard transmits a JSON payload structured as follows:

```json
{
  "event": "kubeguard.remediation.webhook",
  "incident_id": "inc-9a8b7c6d",
  "namespace": "production",
  "pod": "payment-service-6789456-abcde",
  "workload": "payment-service",
  "risk_level": "HIGH",
  "risk_score": 92,
  "timestamp": "2026-10-08T19:30:00Z"
}
```

### Security & Signature Validation

When `WEBHOOK_SECRET` is configured, KubeGuard adds the HMAC header:
```
X-KubeGuard-Signature: sha256=<hex_digest>
```
Receiver Python verification snippet:

```python
import hmac, hashlib

def verify_signature(body_bytes, signature_header, secret):
    expected = "sha256=" + hmac.new(secret.encode('utf-8'), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)
```

---

## Enterprise Observability Metrics

Phase 24 introduces detailed Prometheus metrics for webhooks and database lock latency:

| Metric Name | Type | Labels | Description |
|---|---|---|---|
| `kubeguard_webhook_requests_total` | Counter | `status_code` | Total webhook HTTP requests issued |
| `kubeguard_webhook_duration_seconds` | Histogram | None | Webhook HTTP response duration |
| `kubeguard_db_lock_acquisition_duration_seconds` | Histogram | None | Distributed lock acquisition duration |
| `kubeguard_db_lock_conflicts_total` | Counter | None | Total distributed lock conflict events |
