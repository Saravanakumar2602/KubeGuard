"""kubeguard diagnostics — run comprehensive diagnostic checks on KubeGuard installation."""

from __future__ import annotations

import sys
import typer
import requests
from typing import Optional

from kubeguard_cli.utils import helm, kubectl
from kubeguard_cli.utils.output import console, print_json
from kubeguard_cli.utils.portforward import PortForwardContext


def diagnostics(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
    api_url: Optional[str] = typer.Option(None, "--api-url", help="Override prediction service API URL."),
    namespace: Optional[str] = typer.Option(None, "--namespace", "-n", hidden=True),
    release: Optional[str] = typer.Option(None, "--release", hidden=True),
) -> None:
    """Perform detailed diagnostic checks across all KubeGuard platform components."""
    from kubeguard_cli.main import state
    context = state.context
    ns = namespace or state.namespace
    rel = release or state.release

    diag_data = None

    if api_url:
        try:
            r = requests.get(f"{api_url.rstrip('/')}/diagnostics", timeout=10)
            if r.ok:
                diag_data = r.json()
        except Exception:
            pass
    else:
        # Check if release is installed first
        installed = helm.helm_release_exists(rel, ns, context=context)
        if not installed:
            if as_json:
                print_json({
                    "overall": "UNHEALTHY",
                    "error": f"KubeGuard release '{rel}' is not installed in namespace '{ns}'."
                })
            else:
                console.print(f"\n[bold red]Diagnostics Error:[/bold red] KubeGuard is not installed in namespace '{ns}'.\n")
            sys.exit(1)

        # Port forward to service
        try:
            with PortForwardContext(
                target=f"svc/{rel}",
                remote_port=8000,
                namespace=ns,
                context=context,
                timeout=10,
            ) as base_url:
                r = requests.get(f"{base_url}/diagnostics", timeout=10)
                if r.ok:
                    diag_data = r.json()
        except Exception as e:
            diag_data = {
                "overall": "UNHEALTHY",
                "checks": {
                    "api": "UNREACHABLE",
                    "database": "UNKNOWN",
                    "prometheus": "UNKNOWN",
                    "kubernetes_api": "HEALTHY" if kubectl.get_deployment(rel, ns, context=context) else "UNREACHABLE",
                    "worker": "UNKNOWN",
                    "active_model": "UNKNOWN",
                    "model_integrity": "UNKNOWN",
                    "fleet": "UNKNOWN",
                    "healing": "UNKNOWN",
                    "configuration": "UNKNOWN",
                },
                "details": {"error": f"Failed to connect to KubeGuard API: {str(e)}"},
            }

    if not diag_data:
        diag_data = {
            "overall": "UNHEALTHY",
            "checks": {
                "api": "UNREACHABLE",
                "database": "UNKNOWN",
                "prometheus": "UNKNOWN",
                "kubernetes_api": "UNKNOWN",
                "worker": "UNKNOWN",
                "active_model": "UNKNOWN",
                "model_integrity": "UNKNOWN",
                "fleet": "UNKNOWN",
                "healing": "UNKNOWN",
                "configuration": "UNKNOWN",
            },
            "details": {"error": "API returned an invalid or empty response"},
        }

    if as_json:
        print_json(diag_data)
        return

    console.print("\n[bold cyan]KubeGuard Diagnostics[/bold cyan]")
    console.print("=====================", style="dim")

    checks = diag_data.get("checks", {})
    
    def _format_status(val: str) -> str:
        upper = val.upper()
        if upper in {"HEALTHY", "VERIFIED", "VALID", "ACTIVE"}:
            return f"[bold green]{upper:<15}[/bold green]"
        elif upper in {"DRY-RUN", "BOOTSTRAP", "DEGRADED"}:
            return f"[bold yellow]{upper:<15}[/bold yellow]"
        elif upper in {"DISABLED", "NOT CONFIGURED"}:
            return f"[dim]{upper:<15}[/dim]"
        elif upper in {"UNHEALTHY", "CORRUPTED", "UNREACHABLE", "FAILED"}:
            return f"[bold red]{upper:<15}[/bold red]"
        return f"[cyan]{upper:<15}[/cyan]"

    ordered_keys = [
        ("API", checks.get("api", "UNKNOWN")),
        ("Database", checks.get("database", "UNKNOWN")),
        ("Prometheus", checks.get("prometheus", "UNKNOWN")),
        ("Kubernetes API", checks.get("kubernetes_api", "UNKNOWN")),
        ("Worker", checks.get("worker", "UNKNOWN")),
        ("Active Model", checks.get("active_model", "UNKNOWN")),
        ("Model Integrity", checks.get("model_integrity", "UNKNOWN")),
        ("Fleet", checks.get("fleet", "UNKNOWN")),
        ("Healing", checks.get("healing", "UNKNOWN")),
        ("Configuration", checks.get("configuration", "UNKNOWN")),
    ]

    for label, status_str in ordered_keys:
        console.print(f"  {label:<20} {_format_status(status_str)}")

    overall = diag_data.get("overall", "UNKNOWN").upper()
    console.print("-------------------------------------", style="dim")
    if overall == "HEALTHY":
        console.print("Overall: [bold green]HEALTHY[/bold green]\n")
    elif overall == "DEGRADED":
        console.print("Overall: [bold yellow]DEGRADED[/bold yellow]\n")
    else:
        console.print("Overall: [bold red]UNHEALTHY[/bold red]\n")


def health(
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
    api_url: Optional[str] = typer.Option(None, "--api-url", help="Override prediction service API URL."),
    namespace: Optional[str] = typer.Option(None, "--namespace", "-n", hidden=True),
    release: Optional[str] = typer.Option(None, "--release", hidden=True),
) -> None:
    """Report the health of KubeGuard API and core dependencies."""
    from kubeguard_cli.main import state
    context = state.context
    ns = namespace or state.namespace
    rel = release or state.release

    if api_url:
        try:
            r = requests.get(f"{api_url.rstrip('/')}/health", timeout=5)
            if r.ok:
                data = r.json()
                if as_json:
                    print_json(data)
                else:
                    console.print(f"\nAPI Health: [bold green]{data.get('status', 'healthy').upper()}[/bold green]")
                    console.print(f"Worker: [bold green]{data.get('worker', 'healthy').upper()}[/bold green]\n")
                return
        except Exception as e:
            if as_json:
                print_json({"status": "unhealthy", "error": str(e)})
            else:
                console.print(f"\n[bold red]API Unreachable:[/bold red] {e}\n")
            sys.exit(1)

    # Use portforward if installed
    installed = helm.helm_release_exists(rel, ns, context=context)
    if not installed:
        if as_json:
            print_json({"status": "not_installed"})
        else:
            console.print(f"\n[yellow]KubeGuard is not installed in namespace '{ns}'.[/yellow]\n")
        sys.exit(1)

    try:
        with PortForwardContext(
            target=f"svc/{rel}",
            remote_port=8000,
            namespace=ns,
            context=context,
            timeout=10,
        ) as base_url:
            r = requests.get(f"{base_url}/health", timeout=5)
            if r.ok:
                data = r.json()
                if as_json:
                    print_json(data)
                else:
                    console.print(f"\nAPI Health: [bold green]{data.get('status', 'healthy').upper()}[/bold green]")
                    console.print(f"Worker: [bold green]{data.get('worker', 'healthy').upper()}[/bold green]\n")
            else:
                if as_json:
                    print_json({"status": "unhealthy", "http_code": r.status_code})
                else:
                    console.print(f"\n[bold red]API Unhealthy (HTTP {r.status_code})[/bold red]\n")
                sys.exit(1)
    except Exception as e:
        if as_json:
            print_json({"status": "unreachable", "error": str(e)})
        else:
            console.print(f"\n[bold red]Health Check Failed:[/bold red] {e}\n")
        sys.exit(1)

