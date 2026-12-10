"""kubeguard mcp — launch the production Model Context Protocol (MCP) server for AI agents."""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Optional

import typer

from kubeguard_cli.mcp.client import KubeGuardApiClient
from kubeguard_cli.mcp.server import create_mcp_server


def mcp(
    transport: str = typer.Option(
        "stdio",
        "--transport",
        "-t",
        help="MCP transport protocol: 'stdio' (local IDE/agent) or 'streamable-http' (corporate server).",
    ),
    url: Optional[str] = typer.Option(
        None,
        "--url",
        envvar="KUBEGUARD_API_URL",
        help="Direct KubeGuard API URL (e.g. http://kubeguard.kubeguard.svc:8000). Uses kubectl port-forward if omitted.",
    ),
    host: str = typer.Option(
        "127.0.0.1",
        "--host",
        help="Bind host when using --transport streamable-http.",
    ),
    port: int = typer.Option(
        8088,
        "--port",
        help="Bind port when using --transport streamable-http.",
    ),
) -> None:
    """Start the KubeGuard MCP server so corporate AI agents can safely inspect cluster health, risks, incidents, and digests."""
    from kubeguard_cli.main import state

    # CRITICAL for stdio MCP: keep stdout strictly reserved for JSON-RPC frames
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        force=True,
    )

    transport_clean = transport.strip().lower()
    if transport_clean not in {"stdio", "streamable-http", "sse"}:
        typer.echo(
            f"Invalid transport '{transport}'. Choose 'stdio' or 'streamable-http'.",
            err=True,
        )
        raise typer.Exit(code=1)

    api_client = KubeGuardApiClient(
        base_url=url,
        namespace=state.namespace,
        release=state.release,
        context=state.context,
        token=state.token,
    )
    server = create_mcp_server(api_client=api_client)

    try:
        if transport_clean == "stdio":
            if sys.stdin is not None and sys.stdin.isatty():
                typer.echo(
                    "KubeGuard MCP server listening on stdio (waiting for JSON-RPC messages from an MCP client). "
                    "Press Ctrl+C to stop, or use --transport streamable-http for HTTP mode.",
                    err=True,
                )
            server.run(transport="stdio")
        elif transport_clean == "sse":
            server.run(transport="sse")
        else:
            import uvicorn

            typer.echo(
                f"KubeGuard MCP server listening on http://{host}:{port}/mcp (streamable-http). Press Ctrl+C to stop.",
                err=True,
            )
            uvicorn.run(
                server.streamable_http_app(),
                host=host,
                port=port,
                log_level="warning",
            )
    except (KeyboardInterrupt, asyncio.CancelledError):
        raise typer.Exit(code=0)
