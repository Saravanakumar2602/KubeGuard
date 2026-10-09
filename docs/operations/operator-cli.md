# KubeGuard Operator CLI Guide

The `kubeguard` CLI provides platform operators with tools for diagnostics, status checks, model lifecycle management, auto-healing inspection, disaster recovery backups, and fleet monitoring.

---

## Global Options
```bash
kubeguard --namespace kubeguard --context my-cluster <command>
```

- `--namespace`, `-n`: Target Kubernetes namespace (default: `kubeguard`).
- `--context`: Target Kubernetes context.
- `--token`: API Bearer token for protected API endpoints.

---

## Subcommands Summary

| Command | Description |
| :--- | :--- |
| `kubeguard version` | Display CLI and application version metadata |
| `kubeguard status` | Show cluster deployment status and monitoring vitality |
| `kubeguard health` | Report API process vitality and background worker health |
| `kubeguard diagnostics` | Execute comprehensive component diagnostics |
| `kubeguard pods` | Display real-time pod anomaly risk scores |
| `kubeguard incidents` | Query active and historical incident correlations |
| `kubeguard model` | Inspect model registry, evaluations, and execute rollbacks |
| `kubeguard healing history` | View audit records of healing decisions and executions |
| `kubeguard backup` | Perform DB backups and disaster recovery restores |
| `kubeguard fleet` | Inspect multi-cluster fleet synchronization status |

---

## CLI Output Formatting
All CLI commands support `--json` for automation and script integration:

```bash
kubeguard diagnostics --json
kubeguard status --json
kubeguard incidents --json
```
