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
