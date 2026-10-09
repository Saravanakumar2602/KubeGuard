"""Environment context collector for KubeGuard benchmarks."""

from __future__ import annotations

import os
import sys
import platform
import psutil
from typing import Dict, Any


def collect_environment_metadata(database_backend: str = "sqlite", cluster_mode: str = "offline") -> Dict[str, Any]:
    """Collect host system, CPU, memory, python version, and environment metadata."""
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "python_version": platform.python_version(),
        "architecture": platform.machine(),
        "cpu_count": os.cpu_count() or 1,
        "total_memory_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        "database_backend": database_backend,
        "cluster_mode": cluster_mode,
        "docker_available": False,
        "kubernetes_available": False,
        "prometheus_available": False,
    }
