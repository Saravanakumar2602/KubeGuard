"""kubeguard install — install KubeGuard via Helm with pre-flight checks."""

from __future__ import annotations

import os
import sys
from typing import Optional

import typer

from kubeguard_cli import (
    DEFAULT_CHART_PATH,
    DEFAULT_CHART_VERSION,
    DEFAULT_IMAGE_REPOSITORY,
    DEFAULT_IMAGE_TAG,
    DEFAULT_NAMESPACE,
    DEFAULT_OCI_CHART,
    DEFAULT_RELEASE,
)
from kubeguard_cli.utils import helm, kubectl
from kubeguard_cli.utils.output import (
    console,
    print_error,
    print_info,
    print_success,
    print_warning,
)
from kubeguard_cli.utils.portforward import PortForwardContext


def install(
    namespace: str = typer.Option(
        DEFAULT_NAMESPACE,
        "--namespace", "-n",
        help="Kubernetes namespace to install KubeGuard into.",
    ),
    interval: Optional[int] = typer.Option(
        None,
        "--interval",
        help="Monitoring scan interval in seconds (monitoring.intervalSeconds).",
        min=10,
    ),
    namespaces: Optional[str] = typer.Option(
        None,
        "--namespaces",
        help="Comma-separated namespaces for the monitoring worker (monitoring.namespaces).",
    ),
    chart_path: Optional[str] = typer.Option(
        None,
        "--chart-path",
        help="Path to a local KubeGuard Helm chart directory.",
    ),
    chart_ref: Optional[str] = typer.Option(
        None,
        "--chart-ref",
        help="Helm chart reference or OCI URI (default: oci://ghcr.io/saravanakumar2602/charts/kubeguard).",
    ),
    chart_version: Optional[str] = typer.Option(
        None,
        "--chart-version", "--version",
        help="Helm chart version pin (default: 0.1.7).",
    ),
    image_repository: Optional[str] = typer.Option(
        None,
        "--image-repository",
        help="Container image repository override.",
    ),
    image_tag: Optional[str] = typer.Option(
        None,
        "--image-tag",
        help="Container image tag override.",
    ),
    release: str = typer.Option(
        DEFAULT_RELEASE,
        "--release",
        help="Helm release name.",
        hidden=True,
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Simulate installation without deploying.",
    ),
    enable_digest: bool = typer.Option(
        False,
        "--enable-digest",
        help="Enable scheduled Shift / Ops Digest summaries.",
    ),
    llm_provider: Optional[str] = typer.Option(
        None,
        "--llm-provider",
        envvar="LLM_PROVIDER",
        help="Enterprise LLM provider for Shift / Ops Digests: auto, gemini, openai, anthropic, or none.",
    ),
    gemini_api_key: Optional[str] = typer.Option(
        None,
        "--gemini-api-key",
        envvar="GEMINI_API_KEY",
        help="Gemini API key (stored securely in Kubernetes Secret 'kubeguard-gemini').",
    ),
    openai_api_key: Optional[str] = typer.Option(
        None,
        "--openai-api-key",
        envvar="OPENAI_API_KEY",
        help="OpenAI API key (stored securely in Kubernetes Secret 'kubeguard-openai').",
    ),
    anthropic_api_key: Optional[str] = typer.Option(
        None,
        "--anthropic-api-key",
        envvar="ANTHROPIC_API_KEY",
        help="Anthropic API key (stored securely in Kubernetes Secret 'kubeguard-anthropic').",
    ),
    digest_interval_hours: Optional[float] = typer.Option(
        None,
        "--digest-interval-hours",
        help="Shift / Ops Digest interval in hours (default: 6).",
    ),
) -> None:
    """Install KubeGuard into a Kubernetes cluster using Helm.

    Supports local charts via --chart-path or public versioned OCI charts from GHCR.
    Runs pre-flight checks, displays deployment parameters, validates chart templates,
    and verifies application health after installation.
    """
    # Pull global context from parent state
    from kubeguard_cli.main import state
    context = state.context

    console.print("\n[bold cyan]Installing KubeGuard...[/bold cyan]\n")

    # ------------------------------------------------------------------
    # 1. Pre-flight binary and cluster checks
    # ------------------------------------------------------------------
    if not kubectl.kubectl_exists():
        print_error(
            "kubectl is not installed or not on PATH.",
            hint="Install kubectl: https://kubernetes.io/docs/tasks/tools/",
        )

    if not helm.helm_exists():
        print_error(
            "helm is not installed or not on PATH.",
            hint="Install Helm: https://helm.sh/docs/intro/install/",
        )
    print_success("kubectl and helm found")

    if not kubectl.cluster_reachable(context=context):
        print_error(
            "Kubernetes cluster is unreachable.",
            hint="Run: kubectl cluster-info",
        )
    print_success("Kubernetes connection verified")

    # Determine target cluster context for display
    active_context = context or kubectl.get_current_context() or "current-context"

    # ------------------------------------------------------------------
    # 2. Resolve Helm Chart Source (Local vs OCI)
    # ------------------------------------------------------------------
    is_oci = False
    if chart_path is not None:
        # User explicitly supplied a local chart path
        resolved_chart = os.path.abspath(chart_path)
        if not os.path.isdir(resolved_chart):
            print_error(
                f"Local Helm chart directory not found: {resolved_chart}",
                hint="Pass a valid directory path to --chart-path, or omit --chart-path to use the public OCI chart.",
            )
        chart_yaml = os.path.join(resolved_chart, "Chart.yaml")
        if not os.path.isfile(chart_yaml):
            print_error(
                f"Directory '{resolved_chart}' is not a valid Helm chart (missing Chart.yaml).",
                hint="Verify that the path points to the root of the KubeGuard Helm chart.",
            )
        selected_version = chart_version or DEFAULT_CHART_VERSION
        chart_target = resolved_chart
        print_success(f"Local Helm chart found: {resolved_chart}")
    else:
        # No local chart path explicitly provided
        if chart_ref is not None:
            chart_target = chart_ref
        else:
            # Fallback check: check if running inside repo root checkout
            local_default = os.path.abspath(DEFAULT_CHART_PATH)
            if os.path.isdir(local_default) and os.path.isfile(os.path.join(local_default, "Chart.yaml")):
                chart_target = local_default
            else:
                chart_target = DEFAULT_OCI_CHART

        if chart_target.startswith("oci://") or (chart_ref is not None and not os.path.isdir(chart_target)):
            is_oci = True
            selected_version = chart_version or DEFAULT_CHART_VERSION
            resolved_chart = chart_target

            # Verify that the OCI chart can be retrieved
            print_info(f"Checking OCI chart reference: {chart_target} (version: {selected_version})...")
            show_res = helm.helm_show_chart(chart_target, version=selected_version, context=context)
            if show_res.returncode != 0:
                print_error(
                    f"Could not retrieve Helm chart from OCI reference: {chart_target} (version: {selected_version}).\n"
                    f"Error details: {show_res.stderr.strip()}",
                    hint="Ensure the chart is published and accessible in GHCR, or specify a local chart using --chart-path <path>.",
                )
            print_success(f"OCI Helm chart verified: {chart_target}:{selected_version}")
        else:
            resolved_chart = os.path.abspath(chart_target)
            if not os.path.isdir(resolved_chart):
                print_error(
                    f"Helm chart directory not found: {resolved_chart}",
                    hint="Run from the KubeGuard repo root, pass --chart-path <path>, or specify an OCI chart reference with --chart-ref.",
                )
            selected_version = chart_version or DEFAULT_CHART_VERSION
            print_success(f"Helm chart found: {resolved_chart}")

    # Determine image configuration
    selected_image_repo = image_repository or DEFAULT_IMAGE_REPOSITORY
    selected_image_tag = image_tag or DEFAULT_IMAGE_TAG

    # Display pre-flight deployment configuration
    console.print(
        f"\n[dim]Target Deployment Configuration:\n"
        f"  Target Context:    [bold cyan]{active_context}[/bold cyan]\n"
        f"  Target Namespace:  [bold cyan]{namespace}[/bold cyan]\n"
        f"  Helm Chart:        [bold cyan]{chart_target}[/bold cyan]\n"
        f"  Chart Version:     [bold cyan]{selected_version}[/bold cyan]\n"
        f"  Image Reference:   [bold cyan]{selected_image_repo}:{selected_image_tag}[/bold cyan][/dim]\n"
    )

    # Check if release is already installed
    if helm.helm_release_exists(release, namespace, context=context):
        print_warning(f"KubeGuard release '{release}' is already installed in namespace '{namespace}'.")
        console.print(
            "\n[dim]Run [bold]kubeguard status[/bold] to inspect the current state."
            "\nTo upgrade, use:[/dim]\n"
            f"  [bold]helm upgrade {release} {chart_target} -n {namespace}[/bold]\n"
        )
        sys.exit(0)

    # ------------------------------------------------------------------
    # 3. Build --set values & Render Validation
    # ------------------------------------------------------------------
    set_values: dict = {}
    if interval is not None:
        set_values["monitoring.intervalSeconds"] = str(interval)
    if namespaces is not None:
        set_values["monitoring.namespaces"] = namespaces
    if image_repository is not None:
        set_values["image.repository"] = image_repository
    if image_tag is not None:
        set_values["image.tag"] = image_tag
    if enable_digest or gemini_api_key or openai_api_key or anthropic_api_key:
        set_values["digest.enabled"] = "true"
    if llm_provider is not None:
        prov_clean = llm_provider.strip().lower()
        if prov_clean not in {"auto", "gemini", "openai", "anthropic", "none"}:
            print_error(
                f"Invalid --llm-provider '{llm_provider}'.",
                hint="Choose one of: auto, gemini, openai, anthropic, none.",
            )
        set_values["digest.provider"] = prov_clean
    if digest_interval_hours is not None:
        set_values["digest.intervalHours"] = str(digest_interval_hours)
    if gemini_api_key:
        set_values["digest.existingSecret"] = "kubeguard-gemini"
        set_values["digest.gemini.existingSecret"] = "kubeguard-gemini"
    if openai_api_key:
        set_values["digest.openai.existingSecret"] = "kubeguard-openai"
    if anthropic_api_key:
        set_values["digest.anthropic.existingSecret"] = "kubeguard-anthropic"

    # Render/validate template before execution where templates exist or for OCI
    has_templates = is_oci or os.path.isdir(os.path.join(resolved_chart, "templates"))
    if has_templates:
        print_info("Validating chart templates with values...")
        tmpl_res = helm.helm_template(
            release=release,
            chart_path=resolved_chart,
            namespace=namespace,
            set_values=set_values or None,
            version=selected_version if is_oci else None,
            context=context,
        )
        if tmpl_res.returncode != 0:
            print_error(
                f"Chart template validation failed: {tmpl_res.stderr.strip()}",
                hint="Check values, configuration parameters, and Helm template compatibility.",
            )
        print_success("Chart templates validated")

    if dry_run:
        print_success("Dry-run: Pre-flight checks and chart template rendering completed successfully. No changes applied.")
        return

    # Create provider Secrets if API keys were provided
    provider_secrets = [
        ("kubeguard-gemini", "gemini-api-key", gemini_api_key, "Gemini"),
        ("kubeguard-openai", "openai-api-key", openai_api_key, "OpenAI"),
        ("kubeguard-anthropic", "anthropic-api-key", anthropic_api_key, "Anthropic"),
    ]
    for sec_name, sec_key, sec_val, label in provider_secrets:
        if not sec_val:
            continue
        print_info(f"Creating Kubernetes Secret '{sec_name}' for {label} API key...")
        sec_res = kubectl.create_or_update_secret(
            name=sec_name,
            namespace=namespace,
            literals={sec_key: sec_val},
            context=context,
        )
        if sec_res.returncode != 0:
            print_error(
                f"Failed to create Secret '{sec_name}': {sec_res.stderr.strip()}",
                hint=f"Check RBAC permissions in namespace '{namespace}'.",
            )
        print_success(f"Secret '{sec_name}' configured")

    # ------------------------------------------------------------------
    # 4. Install
    # ------------------------------------------------------------------
    print_info(f"Installing release '{release}' into namespace '{namespace}'...")
    install_kwargs = {}
    if is_oci and selected_version:
        install_kwargs["version"] = selected_version
    result = helm.helm_install(
        release=release,
        chart_path=resolved_chart,
        namespace=namespace,
        create_namespace=True,
        set_values=set_values or None,
        context=context,
        **install_kwargs,
    )
    if result.returncode != 0:
        console.print(f"[red]{result.stderr.strip()}[/red]")
        print_error("Helm install failed. See output above.")
    print_success("KubeGuard installed via Helm")

    # ------------------------------------------------------------------
    # 5. Post-install validation
    # ------------------------------------------------------------------
    print_info("Waiting for deployment to become ready (up to 120s)...")
    ready = kubectl.wait_for_deployment(release, namespace, context=context, timeout=120)
    if not ready:
        print_warning(
            f"Deployment '{release}' in namespace '{namespace}' did not become ready within 120s. "
            "Check: kubectl get pods -n " + namespace
        )
    else:
        print_success("Deployment ready")

    # Verify /health via port-forward
    health_ok = False
    try:
        import requests as _req
        with PortForwardContext(
            target=f"svc/{release}",
            remote_port=8000,
            namespace=namespace,
            context=context,
            timeout=15,
        ) as base_url:
            resp = _req.get(f"{base_url}/health", timeout=5)
            if resp.ok and resp.json().get("status") == "healthy":
                print_success("Monitoring worker running and healthy")
                health_ok = True
            else:
                print_warning("Service responded but worker status was not healthy.")
    except Exception as e:
        print_warning(f"Could not verify /health via port-forward: {e}")

    if not health_ok:
        print_warning("Installation finished, but health verification could not be confirmed.")
    else:
        console.print(
            f"\n[bold green]KubeGuard is installed and verified healthy.[/bold green] "
            f"Run [bold cyan]kubeguard status[/bold cyan] to inspect.\n"
        )
