"""kubeguard digest — view and generate Shift / Ops Digests powered by Gemini AI."""

from __future__ import annotations

import sys
from typing import Optional

import requests
import typer

from kubeguard_cli.utils import helm
from kubeguard_cli.utils.output import console, print_error, print_json, print_table


def digest(
    generate: bool = typer.Option(
        False,
        "--generate",
        "-g",
        help="Generate a new Shift / Ops Digest instead of only reading the latest stored digest.",
    ),
    hours: Optional[float] = typer.Option(
        None,
        "--hours",
        help="Lookback window in hours for the digest (defaults to server DIGEST_INTERVAL_HOURS, e.g. 6).",
    ),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help="Force a fresh AI summary even if cluster state has not changed.",
    ),
    history: bool = typer.Option(
        False,
        "--history",
        help="List recent Shift / Ops Digests with token usage and source.",
    ),
    limit: int = typer.Option(10, "--limit", help="Maximum number of history records to show."),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON."),
) -> None:
    """View or generate Shift / Ops Digests summarizing cluster health, predictions, and incidents."""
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
            if history:
                resp = requests.get(
                    f"{base_url}/digest/history",
                    params={"limit": limit},
                    headers=headers,
                    timeout=10,
                )
                resp.raise_for_status()
                data = resp.json()
                digests = data.get("digests", [])
                if as_json:
                    print_json(data)
                    return

                console.print("\n[bold cyan]KubeGuard Shift / Ops Digest History[/bold cyan]")
                console.print("----------------------------------------", style="dim")
                if not digests:
                    console.print("\nNo digests recorded yet. Run [bold cyan]kubeguard digest --generate[/bold cyan].\n")
                    return

                rows = [
                    [
                        d.get("digest_id", ""),
                        f"{d.get('window_hours', 6)}h",
                        d.get("source", ""),
                        d.get("model_used", ""),
                        f"{d.get('prompt_tokens', 0)}/{d.get('output_tokens', 0)}",
                        d.get("created_at_iso", ""),
                    ]
                    for d in digests
                ]
                print_table(
                    columns=["DIGEST ID", "WINDOW", "SOURCE", "MODEL", "TOKENS (IN/OUT)", "CREATED AT"],
                    rows=rows,
                )
                return

            if generate or force:
                params = {"force": str(force).lower()}
                if hours is not None:
                    params["hours"] = str(hours)
                resp = requests.post(
                    f"{base_url}/digest/generate",
                    params=params,
                    headers=headers,
                    timeout=30,
                )
                resp.raise_for_status()
                data = resp.json()
            else:
                resp = requests.get(f"{base_url}/digest/latest", headers=headers, timeout=10)
                resp.raise_for_status()
                data = resp.json()
                if not data.get("digest"):
                    # Auto-generate once if none stored yet
                    gen_params = {"force": "false"}
                    if hours is not None:
                        gen_params["hours"] = str(hours)
                    resp = requests.post(
                        f"{base_url}/digest/generate",
                        params=gen_params,
                        headers=headers,
                        timeout=30,
                    )
                    resp.raise_for_status()
                    data = resp.json()

            if as_json:
                print_json(data)
                return

            from rich.markdown import Markdown
            from rich.panel import Panel

            d = data.get("digest") or {}
            source_val = d.get("source", "unknown")
            source_style = "green" if source_val == "gemini" else ("cyan" if source_val == "cached" else "yellow")
            meta_line = (
                f"[dim]ID:[/dim] [bold]{d.get('digest_id')}[/bold]   "
                f"[dim]Window:[/dim] {d.get('window_hours')}h   "
                f"[dim]Source:[/dim] [{source_style}]{source_val}[/{source_style}]   "
                f"[dim]Model:[/dim] {d.get('model_used')}\n"
                f"[dim]Generated:[/dim] {d.get('created_at_iso')}   "
                f"[dim]Tokens (in/out):[/dim] {d.get('prompt_tokens', 0)}/{d.get('output_tokens', 0)}   "
                f"[dim]Cached:[/dim] {d.get('cached', False)}"
            )

            console.print()
            console.print(
                Panel(
                    meta_line,
                    title="[bold cyan]KubeGuard Shift / Ops Digest[/bold cyan]",
                    border_style="cyan",
                    padding=(0, 1),
                )
            )
            console.print(
                Panel(
                    Markdown(d.get("summary_text", "(empty)")),
                    border_style="dim",
                    padding=(1, 2),
                )
            )
            console.print()

    except RuntimeError as e:
        print_error(str(e), hint=f"Check: kubectl get pods -n {kg_ns}")
    except Exception as e:
        print_error(f"Failed to retrieve Shift / Ops Digest: {e}")
