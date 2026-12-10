"""Production MCP Server exposing KubeGuard AI observability, predictions, digests, and incidents."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from kubeguard_cli import CLI_VERSION
from kubeguard_cli.commands.pods import _parse_metrics
from kubeguard_cli.mcp.client import KubeGuardApiClient, KubeGuardApiError

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def _error_payload(exc: Exception) -> Dict[str, Any]:
    return {
        "error": str(exc),
        "hint": "Ensure Kubernetes is running and KubeGuard is deployed (or pass --url / KUBEGUARD_API_URL).",
    }


def create_mcp_server(
    api_client: Optional[KubeGuardApiClient] = None,
) -> MCPServer:
    """Create and configure the KubeGuard MCPServer with tools, resources, and prompts."""
    client = api_client or KubeGuardApiClient()

    mcp = MCPServer(
        name="KubeGuard AI",
        version=CLI_VERSION,
        instructions=(
            "KubeGuard AI Kubernetes health monitoring, ML anomaly prediction, incident correlation, "
            "and Shift/Ops Digest MCP server. All tools are read-only and safe for production triage."
        ),
    )

    # ------------------------------------------------------------------
    # Tools (Read-Only SRE & Observability)
    # ------------------------------------------------------------------
    @mcp.tool(
        name="get_cluster_health",
        title="Get Cluster Health & Diagnostics",
        description=(
            "Check overall KubeGuard health, database, Prometheus connectivity, background worker, "
            "ML model integrity, healing mode, and fleet status."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_cluster_health() -> Dict[str, Any]:
        try:
            health = client.get_json("/health")
            diagnostics = client.get_json("/diagnostics")
            return {
                "health": health,
                "diagnostics": diagnostics,
            }
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="list_pod_risks",
        title="List Pod Risk Scores",
        description=(
            "Return current KubeGuard operational risk scores (0-100) and risk levels (LOW, MEDIUM, HIGH) "
            "for monitored Kubernetes pods, sorted highest risk first."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def list_pod_risks(
        namespace: Optional[str] = None,
        risk_level: Optional[str] = None,
        limit: int = 25,
    ) -> Dict[str, Any]:
        try:
            raw_metrics = client.get_text("/metrics")
            records = _parse_metrics(raw_metrics)

            if namespace:
                records = [r for r in records if r["namespace"] == namespace]
            if risk_level:
                target_lvl = risk_level.strip().upper()
                records = [r for r in records if r["risk_level"].upper() == target_lvl]

            capped_limit = min(max(limit, 1), 100)
            return {
                "total_matching": len(records),
                "returned": min(len(records), capped_limit),
                "pods": records[:capped_limit],
            }
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="list_incidents",
        title="List Correlated Incidents",
        description=(
            "List KubeGuard correlated incidents with risk scores, signals, recent escalations, "
            "and remediation recommendations."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def list_incidents(
        status: Optional[str] = "active",
        namespace: Optional[str] = None,
        limit: int = 15,
    ) -> Dict[str, Any]:
        try:
            params: Dict[str, Any] = {"limit": min(max(limit, 1), 50)}
            if status and status.lower() != "all":
                params["status"] = status.lower()
            if namespace:
                params["namespace"] = namespace

            data = client.get_json("/incidents", params=params)
            incidents: List[Dict[str, Any]] = data if isinstance(data, list) else data.get("incidents", [])
            return {
                "count": len(incidents),
                "incidents": incidents,
            }
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="get_shift_digest",
        title="Get Shift / Ops Digest",
        description=(
            "Retrieve the latest AI-generated Shift / Ops Digest summarizing cluster health, "
            "per-pod risk score breakdowns, container images, ML predictions, incidents, and recommended actions."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_shift_digest(
        hours: float = 6.0,
        generate: bool = False,
        force: bool = False,
    ) -> Dict[str, Any]:
        try:
            if generate or force:
                return client.post_json(
                    "/digest/generate",
                    params={"hours": hours, "force": str(force).lower()},
                )
            latest = client.get_json("/digest/latest")
            if not latest.get("digest"):
                return client.post_json(
                    "/digest/generate",
                    params={"hours": hours, "force": "false"},
                )
            return latest
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="get_healing_status",
        title="Get Auto-Healing Policy & History",
        description=(
            "Inspect KubeGuard auto-healing mode (DISABLED, DRY-RUN, ACTIVE), SRE safety guardrails "
            "(cooldowns, rate limits, excluded namespaces), and recent remediation attempts."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_healing_status(
        include_history: bool = True,
        history_limit: int = 10,
    ) -> Dict[str, Any]:
        try:
            status_data = client.get_json("/healing/status")
            result: Dict[str, Any] = {"status": status_data}
            if include_history:
                hist = client.get_json("/healing/history", params={"limit": min(max(history_limit, 1), 50)})
                result["history"] = hist
            return result
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="get_model_status",
        title="Get Isolation Forest ML Model Status",
        description=(
            "Inspect the active Isolation Forest anomaly detection model version, training source, "
            "sample count, SHA-256 checksum, and optional version history."
        ),
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_model_status(include_history: bool = False) -> Dict[str, Any]:
        try:
            active = client.get_json("/model/active")
            result: Dict[str, Any] = {"active_model": active}
            if include_history:
                result["history"] = client.get_json("/model/history")
            return result
        except Exception as exc:
            return _error_payload(exc)

    @mcp.tool(
        name="get_fleet_overview",
        title="Get Multi-Cluster Fleet Overview",
        description="Inspect multi-cluster fleet health summary and registered Kubernetes clusters.",
        annotations=READ_ONLY_ANNOTATIONS,
    )
    def get_fleet_overview() -> Dict[str, Any]:
        try:
            return {
                "health": client.get_json("/fleet/health"),
                "clusters": client.get_json("/fleet/clusters"),
            }
        except Exception as exc:
            return _error_payload(exc)

    # ------------------------------------------------------------------
    # Resources (Passive Read-Only URIs)
    # ------------------------------------------------------------------
    @mcp.resource(
        "kubeguard://cluster/health",
        name="cluster_health",
        title="KubeGuard Cluster Health",
        description="Current KubeGuard platform diagnostics and component health.",
        mime_type="application/json",
    )
    def resource_cluster_health() -> str:
        return json.dumps(get_cluster_health(), indent=2)

    @mcp.resource(
        "kubeguard://incidents/active",
        name="active_incidents",
        title="Active KubeGuard Incidents",
        description="Currently active correlated incidents across monitored namespaces.",
        mime_type="application/json",
    )
    def resource_active_incidents() -> str:
        return json.dumps(list_incidents(status="active", limit=15), indent=2)

    @mcp.resource(
        "kubeguard://digest/latest",
        name="latest_shift_digest",
        title="Latest Shift / Ops Digest",
        description="Most recent Shift / Ops Digest summary and telemetry snapshot.",
        mime_type="application/json",
    )
    def resource_latest_digest() -> str:
        return json.dumps(get_shift_digest(generate=False), indent=2)

    # ------------------------------------------------------------------
    # Prompts (Reusable Corporate SRE Workflows)
    # ------------------------------------------------------------------
    @mcp.prompt(
        name="triage_high_risk_pods",
        title="Triage High-Risk Kubernetes Pods",
        description="Step-by-step SRE triage workflow for HIGH risk pods in KubeGuard.",
    )
    def prompt_triage_high_risk_pods(namespace: str = "") -> str:
        ns_clause = f" in namespace '{namespace}'" if namespace else " across all monitored namespaces"
        return (
            f"Perform an SRE triage of high-risk Kubernetes pods{ns_clause}:\n"
            "1. Call `get_cluster_health` to confirm Prometheus and the KubeGuard worker are healthy.\n"
            f"2. Call `list_pod_risks` (risk_level='HIGH'{f', namespace={namespace!r}' if namespace else ''}).\n"
            "3. Call `list_incidents` (status='active') and `get_shift_digest` to inspect triggered signals, "
            "affected container names/images, and score breakdowns.\n"
            "4. Call `get_healing_status` to check whether auto-healing is enabled or in dry-run.\n"
            "5. Summarize root causes and prioritized remediation steps."
        )

    @mcp.prompt(
        name="shift_handover_brief",
        title="SRE Shift Handover Brief",
        description="Generate a concise SRE shift handover brief from KubeGuard digests and healing audit.",
    )
    def prompt_shift_handover_brief(hours: float = 6.0) -> str:
        return (
            f"Prepare an SRE shift handover brief covering the last {hours} hours:\n"
            f"1. Call `get_shift_digest(hours={hours})`.\n"
            "2. Call `get_healing_status(include_history=True)`.\n"
            "3. Present: Cluster Status, Per-Pod Score Drivers, Active Incidents & Container Images, "
            "and Recommended Next-Shift Actions."
        )

    return mcp
