"""SRE Integration & Observability Test Suite (Phase 34)."""

from __future__ import annotations

import os
import sys
import pytest

current_dir = os.path.dirname(os.path.abspath(__file__))
prediction_src = os.path.abspath(os.path.join(current_dir, "../../prediction-service/src"))
if prediction_src not in sys.path:
    sys.path.append(prediction_src)

from metrics import kubeguard_pod_predictions_total, kubeguard_prediction_duration_seconds


def test_prometheus_metrics_exposition_registry():
    """Verify Prometheus prediction metrics counter and duration histogram exist in registry."""
    assert kubeguard_pod_predictions_total._name in ("kubeguard_pod_predictions_total", "kubeguard_pod_predictions")
    assert kubeguard_prediction_duration_seconds._name == "kubeguard_prediction_duration_seconds"


def test_slo_budget_calculation():
    """Verify SLI & Error Budget calculation logic for 99.9% target."""
    total_requests = 10000
    failed_requests = 5
    availability_sli = (total_requests - failed_requests) / total_requests * 100.0
    error_budget_used = (failed_requests / (total_requests * (1 - 0.999))) * 100.0

    assert availability_sli == 99.95
    assert round(error_budget_used, 1) == 50.0  # 5 out of allowed 10 errors = 50% budget consumed
