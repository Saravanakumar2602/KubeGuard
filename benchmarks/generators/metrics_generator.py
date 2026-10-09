"""Synthetic pod metrics generator for benchmarking KubeGuard AI feature extraction and ML pipelines."""

from __future__ import annotations

import random
import time
from typing import List, Dict, Any


class SyntheticMetricsGenerator:
    """Generates synthetic pod CPU, memory, and restart metrics for benchmark scaling (10 to 1,000 pods)."""


# Alias for compatibility
SyntheticMetricGenerator = SyntheticMetricsGenerator

    def __init__(self, pod_count: int = 100, history_length: int = 60, seed: int = 42) -> None:
        self.pod_count = pod_count
        self.history_length = history_length
        self.seed = seed
        random.seed(seed)

    def generate_pods(self) -> List[Dict[str, Any]]:
        """Generate list of pod identities across namespaces."""
        namespaces = ["demo", "prod-a", "prod-b", "kubeguard-test"]
        pods = []
        for i in range(self.pod_count):
            ns = namespaces[i % len(namespaces)]
            name = f"workload-pod-{i:04d}"
            pods.append({"namespace": ns, "pod": name})
        return pods

    def generate_metrics_batch(self, pod: Dict[str, Any], is_anomalous: bool = False) -> List[Dict[str, Any]]:
        """Generate historical metrics series for a single pod."""
        base_cpu = 0.5 if is_anomalous else 0.1
        base_mem = 256.0 * 1024 * 1024 if not is_anomalous else 1024.0 * 1024 * 1024
        restart_count = 5 if is_anomalous else 0

        now = time.time()
        metrics = []
        for step in range(self.history_length):
            ts = now - (self.history_length - step) * 30.0
            cpu_val = base_cpu + (random.random() * 0.2)
            mem_val = base_mem + (random.random() * 1024 * 1024 * 10)

            metrics.append({
                "timestamp": ts,
                "cpu_usage": cpu_val,
                "memory_bytes": mem_val,
                "restart_count": restart_count,
            })
        return metrics

    def generate_all_workload_features(self) -> List[Dict[str, Any]]:
        """Generate full synthetic feature dataset for all configured pods."""
        pods = self.generate_pods()
        dataset = []
        for idx, pod in enumerate(pods):
            is_anom = (idx % 10 == 0)  # 10% anomalous pods
            history = self.generate_metrics_batch(pod, is_anomalous=is_anom)
            dataset.append({
                "namespace": pod["namespace"],
                "pod": pod["pod"],
                "history": history,
                "is_anomalous": is_anom,
            })
        return dataset
