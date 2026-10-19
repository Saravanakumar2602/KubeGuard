"""kubeguard version — display CLI and chart version."""

from __future__ import annotations

import typer
from rich.console import Console

from kubeguard_cli import CLI_VERSION, CHART_APP_VERSION

console = Console()


def version(
    json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """Display the KubeGuard CLI and application version."""
    if json:
        import json as _json
        from kubeguard_cli.utils.output import print_json
        print_json({"cli_version": CLI_VERSION, "app_version": CHART_APP_VERSION})
    else:
        cli_ver = CLI_VERSION if CLI_VERSION.startswith("v") else f"v{CLI_VERSION}"
        app_ver = CHART_APP_VERSION if CHART_APP_VERSION.startswith("v") else f"v{CHART_APP_VERSION}"
        console.print(
            f"\n[bold cyan]KubeGuard CLI[/bold cyan]  [bold]{cli_ver}[/bold]"
        )
        console.print(
            f"[dim]KubeGuard App[/dim]   [dim]{app_ver}[/dim]\n"
        )
