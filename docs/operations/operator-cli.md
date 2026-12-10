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
| `kubeguard digest` / `summary` | View or generate AI Shift / Ops Digests |
| `kubeguard mcp` | Run the read-only MCP server (`stdio` or `streamable-http`) for AI agents |

---

## CLI Output Formatting
All CLI commands support `--json` for automation and script integration:

```bash
kubeguard diagnostics --json
kubeguard status --json
kubeguard incidents --json
kubeguard digest --json
```

---

## AI Shift / Ops Digest & MCP Agent Integration

```bash
# View latest Shift / Ops Digest or generate a fresh 6h brief
kubeguard summary
kubeguard digest --generate --hours 6

# Start MCP server for AI agents (automatic via mcp_config.json stdio, or HTTP mode)
kubeguard mcp
kubeguard mcp --transport streamable-http --host 127.0.0.1 --port 8088
```
