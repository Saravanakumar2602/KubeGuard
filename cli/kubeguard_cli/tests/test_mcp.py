"""Production unit & protocol tests for KubeGuard MCP Server."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

from typer.testing import CliRunner

from kubeguard_cli.main import app
from kubeguard_cli.mcp.client import KubeGuardApiClient
from kubeguard_cli.mcp.server import create_mcp_server

runner = CliRunner()

SAMPLE_METRICS = """# HELP kubeguard_pod_risk_score Operational risk score
# TYPE kubeguard_pod_risk_score gauge
kubeguard_pod_risk_score{namespace="demo",pod="payment-high-risk"} 80.0
kubeguard_pod_risk_score{namespace="demo",pod="worker-medium-risk"} 45.0
kubeguard_pod_risk_score{namespace="demo",pod="frontend-low-risk"} 0.0
# HELP kubeguard_pod_risk_level One-hot encoded risk level
# TYPE kubeguard_pod_risk_level gauge
kubeguard_pod_risk_level{level="HIGH",namespace="demo",pod="payment-high-risk"} 1.0
kubeguard_pod_risk_level{level="MEDIUM",namespace="demo",pod="worker-medium-risk"} 1.0
kubeguard_pod_risk_level{level="LOW",namespace="demo",pod="frontend-low-risk"} 1.0
"""


def _build_mock_client() -> KubeGuardApiClient:
    client = MagicMock(spec=KubeGuardApiClient)

    def fake_get_json(path: str, params=None):
        if path == "/health":
            return {"status": "healthy", "worker": "healthy", "model_version": 1}
        if path == "/diagnostics":
            return {"overall": "HEALTHY", "checks": {"prometheus": "HEALTHY", "model_integrity": "VERIFIED"}}
        if path == "/incidents":
            return [{"incident_id": "demo/payment-high-risk/1", "namespace": "demo", "pod": "payment-high-risk", "risk_level": "HIGH", "risk_score": 80}]
        if path == "/digest/latest":
            return {"status": "ok", "digest": {"digest_id": "digest-123", "summary_text": "### Cluster Status\n- 1 HIGH pod"}}
        if path == "/healing/status":
            return {"enabled": False, "mode": "DRY-RUN"}
        if path == "/healing/history":
            return {"attempts": []}
        if path == "/model/active":
            return {"model_version": 1, "status": "ACTIVE"}
        if path == "/model/history":
            return {"versions": [{"model_version": 1, "status": "ACTIVE"}]}
        if path == "/fleet/health":
            return {"total_clusters": 0}
        if path == "/fleet/clusters":
            return {"clusters": []}
        return {}

    client.get_json.side_effect = fake_get_json
    client.post_json.return_value = {"status": "ok", "digest": {"digest_id": "digest-new", "summary_text": "Fresh digest"}}
    client.get_text.return_value = SAMPLE_METRICS
    return client


def test_mcp_server_registers_readonly_tools_resources_and_prompts():
    """Verify all 7 tools (with readOnlyHint=True), 3 resources, and 2 prompts register cleanly."""
    mcp = create_mcp_server(api_client=_build_mock_client())

    async def _inspect():
        tools = await mcp.list_tools()
        resources = await mcp.list_resources()
        prompts = await mcp.list_prompts()
        return tools, resources, prompts

    tools, resources, prompts = asyncio.run(_inspect())

    tool_names = {t.name for t in tools}
    assert tool_names == {
        "get_cluster_health",
        "list_pod_risks",
        "list_incidents",
        "get_shift_digest",
        "get_healing_status",
        "get_model_status",
        "get_fleet_overview",
    }
    for t in tools:
        assert t.annotations is not None
        assert t.annotations.read_only_hint is True
        assert t.annotations.destructive_hint is False

    resource_uris = {str(r.uri) for r in resources}
    assert resource_uris == {
        "kubeguard://cluster/health",
        "kubeguard://incidents/active",
        "kubeguard://digest/latest",
    }

    prompt_names = {p.name for p in prompts}
    assert prompt_names == {"triage_high_risk_pods", "shift_handover_brief"}


def test_mcp_tool_calls_and_resources_return_structured_data():
    """Verify calling MCP tools and reading resources returns expected KubeGuard payloads."""
    mcp = create_mcp_server(api_client=_build_mock_client())

    async def _run():
        risks = await mcp.call_tool("list_pod_risks", {"risk_level": "HIGH"})
        health = await mcp.call_tool("get_cluster_health", {})
        digest = await mcp.call_tool("get_shift_digest", {"generate": False})
        res_health = await mcp.read_resource("kubeguard://cluster/health")
        prompt_msg = await mcp.get_prompt("triage_high_risk_pods", {"namespace": "demo"})
        return risks, health, digest, res_health, prompt_msg

    risks, health, digest, res_health, prompt_msg = asyncio.run(_run())

    risk_payload = json.loads(risks.content[0].text)
    assert risk_payload["total_matching"] == 1
    assert risk_payload["pods"][0]["pod"] == "payment-high-risk"

    assert json.loads(health.content[0].text)["diagnostics"]["overall"] == "HEALTHY"
    assert json.loads(digest.content[0].text)["digest"]["digest_id"] == "digest-123"

    res_items = list(res_health)
    assert "HEALTHY" in res_items[0].content

    assert len(prompt_msg.messages) >= 1
    assert "demo" in prompt_msg.messages[0].content.text


def test_cli_mcp_help_and_invalid_transport():
    """Verify `kubeguard mcp --help` and invalid transport validation."""
    help_res = runner.invoke(app, ["mcp", "--help"])
    assert help_res.exit_code == 0
    assert "streamable-http" in help_res.output

    bad_res = runner.invoke(app, ["mcp", "--transport", "invalid-proto"])
    assert bad_res.exit_code != 0
