"""HTTP client adapter for KubeGuard MCP Server (supports direct URL or kubectl port-forward)."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, Optional

import requests

from kubeguard_cli import DEFAULT_NAMESPACE, DEFAULT_RELEASE
from kubeguard_cli.utils.portforward import PortForwardContext


class KubeGuardApiError(RuntimeError):
    """Actionable error raised when KubeGuard API cannot be reached."""


class KubeGuardApiClient:
    """Connects to KubeGuard prediction-service via direct URL or automatic kubectl port-forward."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        namespace: str = DEFAULT_NAMESPACE,
        release: str = DEFAULT_RELEASE,
        context: Optional[str] = None,
        token: Optional[str] = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = base_url.rstrip("/") if base_url else None
        self.namespace = namespace
        self.release = release
        self.context = context
        self.token = token
        self.timeout = timeout

    def _headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    @contextmanager
    def _connection(self) -> Iterator[str]:
        if self.base_url:
            yield self.base_url
            return

        with PortForwardContext(
            target=f"svc/{self.release}",
            remote_port=8000,
            namespace=self.namespace,
            context=self.context,
            timeout=int(self.timeout),
        ) as pf_url:
            yield pf_url

    def get_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute a GET request and return parsed JSON."""
        with self._connection() as url:
            resp = requests.get(
                f"{url}{path}",
                params=params,
                headers=self._headers(),
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.json()

    def post_json(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Execute a POST request and return parsed JSON."""
        with self._connection() as url:
            resp = requests.post(
                f"{url}{path}",
                params=params,
                headers=self._headers(),
                timeout=max(self.timeout, 30.0),
            )
            resp.raise_for_status()
            return resp.json()

    def get_text(self, path: str) -> str:
        """Execute a GET request and return raw text (e.g. /metrics)."""
        with self._connection() as url:
            resp = requests.get(
                f"{url}{path}",
                headers=self._headers(),
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.text
