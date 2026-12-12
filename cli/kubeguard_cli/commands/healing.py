"""kubeguard healing — inspect auto-healing configuration, status, and execution history."""

from __future__ import annotations

import sys
import time
from typing import Optional

import requests
import typer

from kubeguard_cli.utils import helm
from kubeguard_cli.utils.output import console, print_error, print_json, print_table

healing_app = typer.Typer(
    name="healing",
    help="Inspect auto-healing configuration, status, and execution history.",
    no_args_is_help=True,
)


@healing_app.command("status")
def status(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display the current auto-healing configuration and status."""
    from kubeguard_cli.main import state
    context = state.context
    kg_ns = state.namespace
    rel = state.release

    if not helm.helm_release_exists(rel, kg_ns, context=context):
        console.print(
            f"\n[yellow]KubeGuard is not installed in namespace '{kg_ns}'.[/yellow]\n"
            "Run [bold cyan]kubeguard install[/bold cyan] to install.\n"
        )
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
            resp = requests.get(f"{base_url}/healing/status", headers=headers, timeout=10)
            resp.raise_for_status()
            data = resp.json()

            if as_json:
                print_json(data)
                return

            console.print("\n[bold cyan]KubeGuard Auto-Healing Status[/bold cyan]")
            console.print("----------------------------------------", style="dim")

            enabled_str = "[bold green]ENABLED[/bold green]" if data.get("enabled") else "[bold red]DISABLED[/bold red]"
            mode_str = f"[bold yellow]{data.get('mode', 'DRY-RUN')}[/bold yellow]" if data.get("mode") == "DRY-RUN" else f"[bold green]{data.get('mode')}[/bold green]"

            rows = [
                ("Healing", enabled_str),
                ("Mode", mode_str),
                ("Require High Risk", str(data.get("require_high_risk", True))),
                ("Allowed Actions", ", ".join(data.get("allowed_actions", []))),
                ("Cooldown", f"{data.get('cooldown_seconds', 300)}s"),
                ("Max Actions/Hour", str(data.get("max_actions_per_hour", 3))),
                ("Min Incident Age", f"{data.get('min_incident_age_seconds', 60)}s"),
                ("Excluded Namespaces", ", ".join(data.get("excluded_namespaces", []))),
                ("Excluded Workloads", ", ".join(data.get("excluded_workloads", [])) or "(None)"),
            ]

            max_key = max(len(r[0]) for r in rows)
            for key, val in rows:
                console.print(f"  [dim]{key:<{max_key}}[/dim] : {val}")

            console.print()

    except Exception as e:
        print_error(f"Failed to fetch healing status from KubeGuard API: {e}")


@healing_app.command("history")
def history(
    incident_id: Optional[str] = typer.Option(
        None,
        "--incident-id",
        help="Filter healing history by incident ID.",
    ),
    limit: int = typer.Option(
        50,
        "--limit",
        help="Maximum number of healing records to display.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display recent auto-healing attempt decisions and results."""
    from kubeguard_cli.main import state
    context = state.context
    kg_ns = state.namespace
    rel = state.release

    if not helm.helm_release_exists(rel, kg_ns, context=context):
        console.print(
            f"\n[yellow]KubeGuard is not installed in namespace '{kg_ns}'.[/yellow]\n"
            "Run [bold cyan]kubeguard install[/bold cyan] to install.\n"
        )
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
            params = {"limit": limit}
            if incident_id:
                params["incident_id"] = incident_id

            resp = requests.get(f"{base_url}/healing/history", params=params, headers=headers, timeout=10)
            resp.raise_for_status()
            records = resp.json()

            if as_json:
                print_json(records)
                return

            if not records:
                console.print("\n[dim]No healing history records found.[/dim]\n")
                return

            console.print("\n[bold cyan]KubeGuard Healing History[/bold cyan]")
            console.print("----------------------------------------", style="dim")

            rows = []
            for r in records:
                st = r.get("status", "").upper()
                if st == "SUCCEEDED":
                    st_styled = f"[bold green]{st}[/bold green]"
                elif st in ("DRY_RUN", "RECOMMENDED"):
                    st_styled = f"[bold cyan]{st}[/bold cyan]"
                elif st in ("FAILED", "BLOCKED"):
                    st_styled = f"[bold red]{st}[/bold red]"
                else:
                    st_styled = f"[bold yellow]{st}[/bold yellow]"

                dry_run_str = "YES" if r.get("dry_run") else "NO"
                raw_ts = r.get("requested_at", "")
                if isinstance(raw_ts, (int, float)):
                    ts = time.strftime("%H:%M:%S", time.gmtime(float(raw_ts)))
                else:
                    ts = str(raw_ts)
                    if "T" in ts:
                        ts = ts.split("T")[1].rstrip("Z")

                target = str(r.get("pod") or r.get("workload", ""))
                rows.append([
                    str(r.get("attempt_id", ""))[:12],
                    str(r.get("incident_id", ""))[:12],
                    str(r.get("namespace", "")),
                    target,
                    str(r.get("action", "")),
                    st_styled,
                    dry_run_str,
                    ts,
                ])

            print_table(
                columns=["ATTEMPT ID", "INCIDENT ID", "NAMESPACE", "POD", "ACTION", "STATUS", "DRY RUN", "TIME"],
                rows=rows,
                column_styles=["cyan", "dim cyan", "cyan", "white", "yellow", "white", "dim", "dim"],
            )
            console.print()

    except Exception as e:
        print_error(f"Failed to fetch healing history from KubeGuard API: {e}")
