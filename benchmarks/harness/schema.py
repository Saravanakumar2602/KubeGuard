"""Versioned JSON Benchmark Result Schema v1.0 for KubeGuard AI."""

from __future__ import annotations

import os
import sys
import time
import uuid
import platform
from dataclasses import dataclass, field, asdict
from typing import Dict, Any, List, Optional


@dataclass
class LatencyPercentiles:
    p50: float = 0.0
    p90: float = 0.0
    p95: float = 0.0
    p99: float = 0.0
    max: float = 0.0


@dataclass
class EnvironmentMetadata:
    os: str = field(default_factory=lambda: platform.system())
    os_release: str = field(default_factory=lambda: platform.release())
    python_version: str = field(default_factory=lambda: platform.python_version())
    architecture: str = field(default_factory=lambda: platform.machine())
    cpu_count: int = field(default_factory=lambda: os.cpu_count() or 1)
    database_backend: str = "sqlite"
    cluster_mode: str = "offline"


@dataclass
class BenchmarkResult:
    schema_version: str = "1.0"
    benchmark_run_id: str = field(default_factory=lambda: f"run-{uuid.uuid4().hex[:12]}")
    timestamp_utc: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    scenario: str = "unknown"
    environment: EnvironmentMetadata = field(default_factory=EnvironmentMetadata)
    parameters: Dict[str, Any] = field(default_factory=dict)
    requests_total: int = 0
    requests_success: int = 0
    requests_failed: int = 0
    timeouts: int = 0
    duration_seconds: float = 0.0
    throughput_per_second: float = 0.0
    latency_ms: LatencyPercentiles = field(default_factory=LatencyPercentiles)
    peak_rss_mb: Optional[float] = None
    limitations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert BenchmarkResult object to a clean serializable dictionary."""
        return asdict(self)
