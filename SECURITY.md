# Security Policy

## Security Overview
KubeGuard AI is committed to maintaining a high security standard across all platform components, container images, Helm charts, and APIs.

---

## Reporting a Vulnerability

If you discover a potential security vulnerability in KubeGuard AI, please report it privately rather than creating a public GitHub issue.

- **Email Contact**: `security@kubeguard.io` (or report directly to project maintainers)
- **Response Timeframe**: We acknowledge reports within 48 hours and aim to provide a triage decision within 5 business days.

Please include the following in your report:
1. Component name and version affected.
2. Steps to reproduce or proof-of-concept.
3. Potential impact assessment.

---

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `v0.1.6` (Phase 32+) | :white_check_mark: Supported |
| `< v0.1.6` | :x: Unsupported |

---

## Security Invariants & Policy Defaults
- **Auto-Healing**: Disabled by default (`healing.enabled = false`).
- **Healing Mode**: Dry-run mode active by default (`healing.dryRun = true`).
- **Fleet Sync**: Disabled by default (`fleet.enabled = false`).
- **Container Execution**: Non-root UID 10001 with dropped capabilities (`drop: [ALL]`).
