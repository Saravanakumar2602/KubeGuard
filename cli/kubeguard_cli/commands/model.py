"""kubeguard model — inspect model registry, active version, history, and trigger rollback."""

from __future__ import annotations

import sys
from typing import Optional

import requests
import typer

from kubeguard_cli.utils import helm
from kubeguard_cli.utils.output import console, print_error, print_json, print_table

model_app = typer.Typer(
    name="model",
    help="Inspect model registry, active version, history, and trigger rollback.",
    no_args_is_help=True,
)


@model_app.command("status")
def status(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display active model metadata and registry status."""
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
            resp = requests.get(f"{base_url}/model/active", headers=headers, timeout=10)
            if resp.status_code == 404:
                console.print("\n[yellow]No active model currently registered.[/yellow]\n")
                return
            resp.raise_for_status()
            data = resp.json()

            if as_json:
                print_json(data)
                return

            console.print("\n[bold cyan]KubeGuard Active Model Registry Status[/bold cyan]")
            console.print("----------------------------------------", style="dim")

            st = data.get("status", "UNKNOWN")
            st_str = f"[bold green]{st}[/bold green]" if st == "ACTIVE" else st

            chk = data.get("artifact_checksum") or "N/A"
            chk_str = chk[:16] + "..." if len(chk) > 16 else chk

            rows = [
                ("Model Version", f"v{data.get('model_version')}"),
                ("Status", st_str),
                ("Algorithm", data.get("algorithm", "IsolationForest")),
                ("Feature Schema", data.get("feature_schema_version", "v1")),
                ("Training Source", data.get("model_source", "historical")),
                ("Training Samples", str(data.get("training_sample_count", 0))),
                ("SHA-256 Checksum", chk_str),
                ("Trained At", data.get("trained_at", "unknown")),
            ]

            max_key = max(len(r[0]) for r in rows)
            for key, val in rows:
                console.print(f"  [dim]{key:<{max_key}}[/dim] : {val}")

            console.print()

    except Exception as e:
        print_error(f"Failed to fetch model status from KubeGuard API: {e}")


@model_app.command("list")
def list_models(
    limit: int = typer.Option(20, "--limit", help="Maximum model history records to display."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """List registered model version history."""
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
            resp = requests.get(f"{base_url}/model/history", params={"limit": limit}, headers=headers, timeout=10)
            resp.raise_for_status()
            records = resp.json()

            if as_json:
                print_json(records)
                return

            if not records:
                console.print("\n[dim]No model version records found in registry.[/dim]\n")
                return

            console.print("\n[bold cyan]KubeGuard Model Version History[/bold cyan]")
            console.print("----------------------------------------", style="dim")

            rows = []
            for m in records:
                st = m.get("status", "").upper()
                if st == "ACTIVE":
                    st_styled = f"[bold green]{st}[/bold green]"
                elif st in ("ROLLED_BACK", "SUPERSEDED"):
                    st_styled = f"[bold yellow]{st}[/bold yellow]"
                elif st == "FAILED":
                    st_styled = f"[bold red]{st}[/bold red]"
                else:
                    st_styled = f"[bold cyan]{st}[/bold cyan]"

                chk = m.get("artifact_checksum") or "N/A"
                rows.append([
                    f"v{m.get('model_version')}",
                    st_styled,
                    m.get("model_source", ""),
                    str(m.get("training_sample_count", 0)),
                    m.get("feature_schema_version", "v1"),
                    chk[:12],
                    m.get("trained_at", ""),
                ])

            print_table(
                columns=["VERSION", "STATUS", "SOURCE", "SAMPLES", "SCHEMA", "SHA-256", "TRAINED AT"],
                rows=rows,
                column_styles=["cyan", "white", "yellow", "white", "dim", "dim cyan", "dim"],
            )
            console.print()

    except Exception as e:
        print_error(f"Failed to fetch model history from KubeGuard API: {e}")


@model_app.command("rollback")
def rollback(
    version: Optional[int] = typer.Option(None, "--version", "-v", help="Target model version to rollback to."),
) -> None:
    """Rollback active model to previous valid version or target version."""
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
            params = {}
            if version is not None:
                params["target_version"] = version

            resp = requests.post(f"{base_url}/model/rollback", params=params, headers=headers, timeout=15)
            resp.raise_for_status()
            data = resp.json()

            active_ver = data.get("active_version")
            console.print(f"\n[bold green]Successfully rolled back active model to version v{active_ver}.[/bold green]\n")

    except Exception as e:
        print_error(f"Failed to execute model rollback via KubeGuard API: {e}")
