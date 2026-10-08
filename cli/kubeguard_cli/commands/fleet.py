"""kubeguard fleet — inspect multi-cluster fleet registry, health status, and aggregated incidents."""

from __future__ import annotations

import sys
from typing import Optional

import requests
import typer

from kubeguard_cli.utils import helm
from kubeguard_cli.utils.output import console, print_error, print_json, print_table

fleet_app = typer.Typer(
    name="fleet",
    help="Inspect multi-cluster fleet registry, cluster heartbeats, and aggregated incidents.",
    no_args_is_help=True,
)


@fleet_app.command("clusters")
def clusters(
    region: Optional[str] = typer.Option(None, "--region", help="Filter clusters by cloud region."),
    status: Optional[str] = typer.Option(None, "--status", help="Filter by cluster status (ONLINE, DEGRADED, OFFLINE)."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List registered Kubernetes clusters in the KubeGuard fleet."""
    from kubeguard_cli.main import state
    context = state.context
    kg_ns = state.namespace
    rel = state.release

    if not helm.helm_release_exists(rel, kg_ns, context=context):
        console.print(f"\n[yellow]KubeGuard is not installed in namespace '{kg_ns}'.[/yellow]\n")
        sys.exit(1)

    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{rel}",
            remote_port=8000,
            namespace=kg_ns,
            context=context,
            timeout=15,
        ) as base_url:
            params = {}
            if region:
                params["region"] = region
            if status:
                params["status"] = status

            resp = requests.get(f"{base_url}/fleet/clusters", params=params, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to query fleet clusters (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            if not data:
                console.print("\n[yellow]No fleet clusters currently registered.[/yellow]\n")
                return

            rows = []
            for c in data:
                st = c.get("status", "UNKNOWN")
                st_color = "green" if st == "ONLINE" else ("yellow" if st == "DEGRADED" else "red")
                rows.append([
                    c.get("cluster_id", "-"),
                    c.get("cluster_name", "-"),
                    c.get("region", "-"),
                    c.get("environment", "-"),
                    f"[{st_color}]{st}[/{st_color}]",
                    c.get("kubernetes_version", "-"),
                    c.get("agent_version", "-"),
                ])

            print_table(
                title="Registered KubeGuard Fleet Clusters",
                columns=["Cluster ID", "Name", "Region", "Environment", "Status", "K8s Version", "Agent"],
                rows=rows,
            )

    except Exception as e:
        print_error(f"Error querying fleet clusters: {e}")
        sys.exit(1)


@fleet_app.command("health")
def health(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display high-level fleet health summary."""
    from kubeguard_cli.main import state
    context = state.context
    kg_ns = state.namespace
    rel = state.release

    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{rel}",
            remote_port=8000,
            namespace=kg_ns,
            context=context,
            timeout=15,
        ) as base_url:
            resp = requests.get(f"{base_url}/fleet/health", headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to query fleet health (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print("\n[bold cyan]KubeGuard Fleet Health Overview[/bold cyan]")
            console.print(f"[bold]Total Clusters:[/bold] {data.get('total_clusters', 0)}")
            console.print(f"[bold green]Online Clusters:[/bold green] {data.get('online_clusters', 0)}")
            console.print(f"[bold yellow]Degraded Clusters:[/bold yellow] {data.get('degraded_clusters', 0)}")
            console.print(f"[bold red]Offline Clusters:[/bold red] {data.get('offline_clusters', 0)}")
            console.print(f"[bold]Active Fleet Incidents:[/bold] {data.get('active_incidents', 0)}")
            console.print(f"[bold red]High-Risk Incidents:[/bold red] {data.get('high_risk_incidents', 0)}\n")

    except Exception as e:
        print_error(f"Error querying fleet health: {e}")
        sys.exit(1)


@fleet_app.command("incidents")
def incidents(
    cluster_id: Optional[str] = typer.Option(None, "--cluster", help="Filter incidents by cluster ID."),
    risk_level: Optional[str] = typer.Option(None, "--risk-level", help="Filter by risk level (LOW, MEDIUM, HIGH)."),
    limit: int = typer.Option(50, "--limit", help="Maximum incidents to return."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display aggregated fleet incidents across registered clusters."""
    from kubeguard_cli.main import state
    context = state.context
    kg_ns = state.namespace
    rel = state.release

    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{rel}",
            remote_port=8000,
            namespace=kg_ns,
            context=context,
            timeout=15,
        ) as base_url:
            params = {"limit": limit}
            if cluster_id:
                params["cluster_id"] = cluster_id
            if risk_level:
                params["risk_level"] = risk_level

            resp = requests.get(f"{base_url}/fleet/incidents", params=params, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to query fleet incidents (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            if not data:
                console.print("\n[green]No active fleet incidents found.[/green]\n")
                return

            rows = []
            for inc in data:
                rl = inc.get("risk_level", "LOW")
                rl_color = "red" if rl == "HIGH" else ("yellow" if rl == "MEDIUM" else "green")
                rows.append([
                    inc.get("global_incident_id", "-"),
                    inc.get("cluster_id", "-"),
                    inc.get("namespace", "-"),
                    inc.get("workload", "-"),
                    f"[{rl_color}]{rl}[/{rl_color}]",
                    str(inc.get("risk_score", 0)),
                    inc.get("status", "-"),
                ])

            print_table(
                title="Aggregated Fleet Incidents",
                columns=["Global Incident ID", "Cluster", "Namespace", "Workload", "Risk Level", "Score", "Status"],
                rows=rows,
            )

    except Exception as e:
        print_error(f"Error querying fleet incidents: {e}")
        sys.exit(1)


# -------------------------------------------------------------
# Phase 29 Fleet Model Distribution Commands
# -------------------------------------------------------------
@fleet_app.command("models")
def fleet_models(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Inspect model distribution and rollout status across the fleet."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            resp = requests.get(f"{base_url}/fleet/models", headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to query fleet models (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print("\n[bold cyan]Fleet ML Model Distribution Overview[/bold cyan]")
            console.print(f"[bold]Active Model Version:[/bold] {data.get('active_model_version', 'None')}")
            console.print(f"[bold]Feature Schema Version:[/bold] {data.get('feature_schema_version', '1.0.0')}")
            console.print(f"[bold]Active Rollouts Count:[/bold] {data.get('rollout_count', 0)}\n")

            dist = data.get("cluster_distribution", [])
            if dist:
                rows = []
                for c in dist:
                    st = c.get("status", "UNKNOWN")
                    st_color = "green" if st in ("ACTIVE", "VALIDATED") else ("yellow" if st in ("CANARY", "SHADOW") else "red")
                    rows.append([
                        c.get("cluster_id", "-"),
                        str(c.get("desired_model_version", c.get("desired_version", "-"))),
                        str(c.get("actual_model_version", c.get("actual_version", "-"))),
                        f"[{st_color}]{st}[/{st_color}]",
                        c.get("validation_reason", "In sync"),
                    ])
                print_table(
                    title="Cluster Model Distribution States",
                    columns=["Cluster ID", "Desired Model", "Actual Model", "Status", "Validation Note"],
                    rows=rows,
                )
    except Exception as e:
        print_error(f"Error querying fleet models: {e}")
        sys.exit(1)


@fleet_app.command("rollout-create")
def fleet_rollout_create(
    version: int = typer.Argument(..., help="Model version to distribute."),
    strategy: str = typer.Option("ALL_CLUSTERS", "--strategy", help="Strategy: SINGLE_CLUSTER, CANARY, PROGRESSIVE, ALL_CLUSTERS."),
    target_clusters: Optional[str] = typer.Option(None, "--clusters", help="Comma-separated cluster IDs."),
    auto_approve: bool = typer.Option(False, "--approve", help="Automatically approve rollout."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Create a new fleet model distribution rollout."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    clusters_list = [c.strip() for c in target_clusters.split(",") if c.strip()] if target_clusters else []

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            payload = {
                "model_version": version,
                "strategy": strategy,
                "target_clusters": clusters_list,
                "auto_approve": auto_approve,
                "actor": "cli-user",
            }
            resp = requests.post(f"{base_url}/fleet/rollouts", json=payload, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to create model rollout (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print(f"\n[green]Successfully created fleet model rollout '{data.get('rollout_id')}' for version v{version}.[/green]")
            console.print(f"Status: {data.get('status')} | Approval: {data.get('approval_status')}\n")
    except Exception as e:
        print_error(f"Error creating fleet rollout: {e}")
        sys.exit(1)


@fleet_app.command("rollout-approve")
def fleet_rollout_approve(
    rollout_id: str = typer.Argument(..., help="Rollout ID to approve."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Approve a pending fleet model rollout."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            resp = requests.post(f"{base_url}/fleet/rollouts/{rollout_id}/approve", headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to approve rollout '{rollout_id}' (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print(f"\n[green]Successfully approved rollout '{rollout_id}'. New status: {data.get('status')}.[/green]\n")
    except Exception as e:
        print_error(f"Error approving rollout: {e}")
        sys.exit(1)


@fleet_app.command("rollout-rollback")
def fleet_rollout_rollback(
    cluster_id: str = typer.Argument(..., help="Cluster ID to rollback."),
    target_version: int = typer.Argument(..., help="Target model version to restore."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Rollback model version for a target cluster."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            payload = {"cluster_id": cluster_id, "target_version": target_version, "actor": "cli-user"}
            resp = requests.post(f"{base_url}/fleet/models/rollback", json=payload, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to rollback model for cluster '{cluster_id}' (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print(f"\n[yellow]Successfully rolled back cluster '{cluster_id}' model to version v{target_version}.[/yellow]\n")
    except Exception as e:
        print_error(f"Error rolling back model: {e}")
        sys.exit(1)


# -------------------------------------------------------------
# Phase 29 Declarative Policy Governance Commands
# -------------------------------------------------------------
@fleet_app.command("policy-list")
def fleet_policy_list(
    policy_id: Optional[str] = typer.Option(None, "--policy-id", help="Filter by policy ID."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List registered declarative fleet policies."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            params = {}
            if policy_id:
                params["policy_id"] = policy_id

            resp = requests.get(f"{base_url}/fleet/policies", params=params, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to list fleet policies (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            if not data:
                console.print("\n[yellow]No fleet policies registered.[/yellow]\n")
                return

            rows = []
            for p in data:
                rows.append([
                    p.get("policy_id", "-"),
                    str(p.get("version", "-")),
                    p.get("checksum", "-")[:16] + "...",
                    p.get("status", "-"),
                    p.get("created_by", "-"),
                ])

            print_table(
                title="Registered Declarative Fleet Policies",
                columns=["Policy ID", "Version", "Checksum (SHA-256)", "Status", "Created By"],
                rows=rows,
            )
    except Exception as e:
        print_error(f"Error listing fleet policies: {e}")
        sys.exit(1)


@fleet_app.command("policy-validate")
def fleet_policy_validate(
    file_path: str = typer.Argument(..., help="Path to policy JSON file."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Validate a declarative policy JSON file against schema and safety constraints."""
    import json
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            policy_data = json.load(f)
    except Exception as err:
        print_error(f"Failed to read policy file '{file_path}': {err}")
        sys.exit(1)

    policy_id = policy_data.get("policy_id", "local-validate")

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            resp = requests.post(f"{base_url}/fleet/policies/{policy_id}/validate", json=policy_data, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Policy validation failed endpoint (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            if data.get("valid"):
                console.print(f"\n[bold green]VALIDATED:[/bold green] Policy file '{file_path}' passed schema and safety constraints.\n")
            else:
                console.print(f"\n[bold red]REJECTED:[/bold red] {data.get('reason')}\n")
    except Exception as e:
        print_error(f"Error validating policy file: {e}")
        sys.exit(1)


@fleet_app.command("policy-rollback")
def fleet_policy_rollback(
    policy_id: str = typer.Argument(..., help="Policy ID."),
    cluster_id: str = typer.Argument(..., help="Target cluster ID."),
    target_version: int = typer.Argument(..., help="Target policy version to restore."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Rollback policy version for a target cluster."""
    from kubeguard_cli.main import state
    headers = {}
    if state.token:
        headers["Authorization"] = f"Bearer {state.token}"

    try:
        from kubeguard_cli.utils.portforward import PortForwardContext
        with PortForwardContext(
            target=f"svc/{state.release}",
            remote_port=8000,
            namespace=state.namespace,
            context=state.context,
            timeout=15,
        ) as base_url:
            payload = {
                "policy_id": policy_id,
                "cluster_id": cluster_id,
                "target_version": target_version,
                "actor": "cli-user",
            }
            resp = requests.post(f"{base_url}/fleet/policies/rollback", json=payload, headers=headers, timeout=10)
            if resp.status_code != 200:
                print_error(f"Failed to rollback policy for cluster '{cluster_id}' (HTTP {resp.status_code}): {resp.text}")
                sys.exit(1)

            data = resp.json()
            if as_json:
                print_json(data)
                return

            console.print(f"\n[yellow]Successfully rolled back policy '{policy_id}' for cluster '{cluster_id}' to version v{target_version}.[/yellow]\n")
    except Exception as e:
        print_error(f"Error rolling back policy: {e}")
        sys.exit(1)

