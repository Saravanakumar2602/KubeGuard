"""CLI Runner to execute KubeGuard performance benchmarks and export JSON results."""

from __future__ import annotations

import os
import sys
import time
import json
import argparse
from typing import List, Dict, Any

# Ensure prediction-service src is in PYTHONPATH
current_dir = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if src_dir not in sys.path:
    sys.path.append(src_dir)

feature_src = os.path.abspath(os.path.join(current_dir, "../../feature-service/src"))
if feature_src not in sys.path:
    sys.path.append(feature_src)

from benchmarks.scenarios.feature_extraction import run_feature_extraction_benchmark
from benchmarks.scenarios.anomaly_detection import run_anomaly_detection_benchmark
from benchmarks.scenarios.database import run_database_benchmark
from benchmarks.scenarios.api_latency import run_api_latency_benchmark
from benchmarks.scenarios.fleet_sync import run_fleet_sync_benchmark
from benchmarks.scenarios.prometheus_queries import run_prometheus_queries_benchmark
from benchmarks.scenarios.incident_pipeline import run_incident_pipeline_benchmark
from benchmarks.scenarios.mixed_load import run_mixed_load_benchmark
from benchmarks.scenarios.sustained_load import run_sustained_load_benchmark


def main() -> None:
    parser = argparse.ArgumentParser(description="KubeGuard AI Performance Benchmarking CLI Runner")
    parser.add_argument(
        "--scenario",
        choices=[
            "all",
            "feature-extraction",
            "anomaly-detection",
            "database",
            "api-latency",
            "fleet-sync",
            "prometheus-queries",
            "incident-pipeline",
            "mixed-load",
            "sustained-load",
        ],
        default="all",
        help="Benchmark scenario to execute.",
    )
    parser.add_argument("--pods", type=int, default=100, help="Number of pods for workload scaling (e.g. 10, 50, 100, 500, 1000).")
    parser.add_argument("--iterations", type=int, default=50, help="Number of benchmark iterations.")
    parser.add_argument("--output-dir", type=str, default="benchmarks/results", help="Directory to save JSON benchmark results.")
    args = parser.parse_args()

    results = []

    print(f"\n=======================================================")
    print(f"KubeGuard AI Performance Benchmark Suite")
    print(f"=======================================================")
    print(f"Target Pod Count : {args.pods}")
    print(f"Iterations       : {args.iterations}")
    print(f"Output Directory : {args.output_dir}\n")

    os.makedirs(args.output_dir, exist_ok=True)

    if args.scenario in ["all", "feature-extraction"]:
        print("[+] Running Feature Extraction Benchmark...")
        res = run_feature_extraction_benchmark(pod_count=args.pods, iterations=args.iterations)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} ops/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "anomaly-detection"]:
        print("[+] Running Isolation Forest Anomaly Detection Benchmark...")
        res = run_anomaly_detection_benchmark(pod_count=args.pods, iterations=args.iterations)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} ops/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "database"]:
        print("[+] Running Database Transaction Benchmark...")
        res = run_database_benchmark(record_count=min(args.pods * 5, 500))
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} ops/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "api-latency"]:
        print("[+] Running API Latency & Throughput Benchmark...")
        res = run_api_latency_benchmark(requests_total=200)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} req/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "fleet-sync"]:
        print("[+] Running Fleet Synchronization Ingestion Benchmark...")
        res = run_fleet_sync_benchmark(cluster_count=10, events_per_batch=100)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} batches/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "prometheus-queries"]:
        print("[+] Running Prometheus Query Latency Benchmark...")
        res = run_prometheus_queries_benchmark(pod_count=args.pods, queries_total=args.iterations)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} queries/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "incident-pipeline"]:
        print("[+] Running Incident Processing Pipeline Benchmark...")
        res = run_incident_pipeline_benchmark(incident_count=args.iterations)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} incidents/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "mixed-load"]:
        print("[+] Running Mixed Workload Benchmark...")
        res = run_mixed_load_benchmark(iterations=min(args.iterations, 20))
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} runs/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    if args.scenario in ["all", "sustained-load"]:
        print("[+] Running Sustained Load Benchmark...")
        res = run_sustained_load_benchmark(duration_seconds=15, concurrency=5)
        results.append(res)
        print(f"    -> Throughput : {res.throughput_per_second} req/sec")
        print(f"    -> Latency    : p50={res.latency_ms.p50}ms, p95={res.latency_ms.p95}ms, p99={res.latency_ms.p99}ms\n")

    # Save output JSON
    output_file = os.path.join(args.output_dir, f"benchmark_results_{int(time.time())}.json")
    summary_dict = [r.to_dict() for r in results]
    with open(output_file, "w") as f:
        json.dump(summary_dict, f, indent=2)

    print(f"[✓] Benchmark execution completed. Saved results to: {output_file}\n")


if __name__ == "__main__":
    main()
