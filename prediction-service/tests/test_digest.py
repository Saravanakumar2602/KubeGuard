"""Unit tests for Shift / Ops Digest, AI quota optimization, and Gemini client."""

from __future__ import annotations

import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from config import KubeGuardConfig
from digest.collector import DigestPayloadBuilder
from digest.gemini_client import GeminiClient, GeminiResult
from digest.service import DigestService
from incident import CorrelatedAlert, Incident, Signal, TimelineEvent
from incident_store import IncidentStore
from metrics import kubeguard_pod_risk_score, kubeguard_pod_risk_level
from storage.migrations import MigrationManager
from storage.sqlite_backend import SQLiteBackend


class _DummyDetector:
    model_version = 1
    model_source = "bootstrap"
    is_fitted = True


class _DummyFeatureStore:
    def count_features(self) -> int:
        return 120


class _DummyOrchestrator:
    def __init__(self, db_path: str, gemini_api_key: str = "") -> None:
        self.config = KubeGuardConfig(
            feature_store_path=db_path,
            digest_enabled=True,
            gemini_api_key=gemini_api_key,
            gemini_model="gemini-3.5-flash-lite",
            digest_interval_hours=6.0,
            digest_cache_ttl_seconds=300.0,
            digest_skip_unchanged=True,
        )
        self.backend = SQLiteBackend(db_path=db_path)
        MigrationManager(self.backend).initialize_schema()
        self.incident_store = IncidentStore(backend=self.backend)
        self.detector = _DummyDetector()
        self.feature_store = _DummyFeatureStore()


def test_digest_fallback_and_persistence(tmp_path):
    """When GEMINI_API_KEY is empty, DigestService produces and persists a deterministic fallback summary."""
    kubeguard_pod_risk_score.clear()
    kubeguard_pod_risk_level.clear()
    kubeguard_pod_risk_score.labels(namespace="demo", pod="payment-high-risk").set(90)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="payment-high-risk", level="HIGH").set(1)

    db_path = str(tmp_path / "digest_test.db")
    orch = _DummyOrchestrator(db_path=db_path, gemini_api_key="")
    orch.incident_store.create_incident(
        Incident(
            incident_id="demo/payment-high-risk/1",
            namespace="demo",
            pod="payment-high-risk",
            risk_level="HIGH",
            risk_score=90,
            recommendation="Inspect memory leak.",
        )
    )

    svc = DigestService(orch)
    digest = svc.generate_digest(window_hours=6.0)

    assert digest["source"] == "local_fallback"
    assert "payment-high-risk" in digest["summary_text"]
    assert digest["prompt_tokens"] == 0
    latest = svc.get_latest_digest()
    assert latest is not None
    assert latest["digest_id"] == digest["digest_id"]
    assert len(svc.list_digests()) == 1


def test_digest_ai_optimization_cache_and_fingerprint_dedup(tmp_path):
    """Verify TTL cache and state-fingerprint deduplication skip redundant Gemini API calls."""
    kubeguard_pod_risk_score.clear()
    kubeguard_pod_risk_level.clear()
    kubeguard_pod_risk_score.labels(namespace="demo", pod="frontend-low-risk").set(0)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="frontend-low-risk", level="LOW").set(1)

    db_path = str(tmp_path / "digest_opt.db")
    orch = _DummyOrchestrator(db_path=db_path, gemini_api_key="test-key")

    mock_gemini = MagicMock(spec=GeminiClient)
    mock_gemini.provider_name = "gemini"
    mock_gemini.summarize.return_value = GeminiResult(
        summary_text=(
            "### Cluster Status\n"
            "Cluster healthy. 1 LOW risk pod.\n\n"
            "### Predictions & Trends\n"
            "No anomalies detected.\n\n"
            "### Incidents\n"
            "No active incidents.\n\n"
            "### Recommended Actions\n"
            "Continue monitoring."
        ),
        model_used="gemini-3.5-flash-lite",
        provider="gemini",
        prompt_tokens=150,
        output_tokens=30,
    )

    svc = DigestService(orch, gemini_client=mock_gemini)

    # 1. First call invokes Gemini once
    d1 = svc.generate_digest(window_hours=6.0)
    assert d1["source"] == "gemini"
    assert d1["prompt_tokens"] == 150
    assert mock_gemini.summarize.call_count == 1

    # 2. Second call within TTL uses cache (0 Gemini calls)
    d2 = svc.generate_digest(window_hours=6.0)
    assert d2["cached"] is True
    assert mock_gemini.summarize.call_count == 1

    # 3. Expire TTL manually; fingerprint is unchanged so Gemini is STILL skipped!
    svc._last_cached_at = 0.0
    d3 = svc.generate_digest(window_hours=6.0)
    assert d3["cached"] is True
    assert d3["source"] == "cached"
    assert mock_gemini.summarize.call_count == 1

    # 4. Force=True bypasses both cache & fingerprint deduplication
    d4 = svc.generate_digest(window_hours=6.0, force=True)
    assert d4["cached"] is False
    assert d4["source"] == "gemini"
    assert mock_gemini.summarize.call_count == 2


def test_gemini_client_parses_response():
    """Verify GeminiClient parses candidates and usageMetadata from REST response."""
    mock_resp = MagicMock()
    mock_resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": "All systems nominal."}]}}],
        "usageMetadata": {"promptTokenCount": 120, "candidatesTokenCount": 18},
    }
    mock_resp.raise_for_status.return_value = None

    with patch("digest.providers.requests.post", return_value=mock_resp) as mock_post:
        client = GeminiClient(api_key="secret-key", model="gemini-3.5-flash-lite")
        res = client.summarize({"window_hours": 6, "pods": {"total": 1}})

    assert res.summary_text == "All systems nominal."
    assert res.prompt_tokens == 120
    assert res.output_tokens == 18
    mock_post.assert_called_once()


def test_digest_4_buckets_trend_escalations_and_event_cooldown(tmp_path):
    """Verify Bucket A risk trend, Bucket C escalations/alerts, and event-driven 1h cooldown."""
    kubeguard_pod_risk_score.clear()
    kubeguard_pod_risk_level.clear()
    kubeguard_pod_risk_score.labels(namespace="demo", pod="payment-high-risk").set(20)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="payment-high-risk", level="LOW").set(1)

    db_path = str(tmp_path / "digest_full.db")
    orch = _DummyOrchestrator(db_path=db_path, gemini_api_key="")
    svc = DigestService(orch)

    # First digest: baseline avg_risk_score = 20
    d1 = svc.generate_digest(window_hours=6.0)
    assert d1["snapshot"]["pods"]["avg_risk_score"] == 20.0
    assert d1["snapshot"]["pods"]["risk_trend"] == "stable"

    # Now escalate pod to 90 and add timeline escalation + correlated alert
    kubeguard_pod_risk_score.labels(namespace="demo", pod="payment-high-risk").set(90)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="payment-high-risk", level="LOW").set(0)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="payment-high-risk", level="HIGH").set(1)

    inc = Incident(
        incident_id="demo/payment-high-risk/2",
        namespace="demo",
        pod="payment-high-risk",
        risk_level="HIGH",
        risk_score=90,
        recommendation="Rolling restart recommended.",
        signals=[Signal(signal_name="ml_anomaly", severity="HIGH", value="-0.67", description="Anomaly", detected_at="2026-12-09T06:00:00Z")],
        timeline=[TimelineEvent(timestamp="2026-12-09T06:00:00Z", event_type="risk_escalated", description="Escalated 20 -> 90", severity="high")],
        alerts=[CorrelatedAlert(alert_name="KubeGuardHighRiskPod", severity="critical", fired_at="2026-12-09T06:00:00Z")],
    )
    orch.incident_store.create_incident(inc)

    # Event-driven trigger succeeds once, then is blocked by 1h cooldown
    d_event = svc.trigger_event_digest("demo/payment-high-risk", reason="high_risk_incident")
    assert d_event is not None
    assert d_event["snapshot"]["pods"]["avg_risk_score"] == 90.0
    assert d_event["snapshot"]["pods"]["risk_trend"] == "up"
    assert d_event["snapshot"]["pods"]["avg_risk_delta"] == 70.0
    assert len(d_event["snapshot"]["incidents"]["escalations"]) == 1
    assert "KubeGuardHighRiskPod:critical" in d_event["snapshot"]["incidents"]["items"][0]["alerts"]
    assert d_event["snapshot"]["pods"]["top_pods"][0]["ml_raw"] == "-0.67"

    # Second immediate trigger for same pod is suppressed by cooldown
    d_event_2 = svc.trigger_event_digest("demo/payment-high-risk", reason="high_risk_incident")
    assert d_event_2 is None


def test_digest_includes_avg_formula_and_multi_container_images(tmp_path):
    """Verify avg_formula, scoring_metrics, and multi-container image details appear in snapshot and summary."""
    kubeguard_pod_risk_score.clear()
    kubeguard_pod_risk_level.clear()
    kubeguard_pod_risk_score.labels(namespace="demo", pod="payment-high-risk").set(70)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="payment-high-risk", level="HIGH").set(1)
    kubeguard_pod_risk_score.labels(namespace="demo", pod="frontend-low-risk").set(0)
    kubeguard_pod_risk_level.labels(namespace="demo", pod="frontend-low-risk", level="LOW").set(1)

    db_path = str(tmp_path / "digest_containers.db")
    orch = _DummyOrchestrator(db_path=db_path, gemini_api_key="")
    orch.incident_store.create_incident(
        Incident(
            incident_id="demo/payment-high-risk/3",
            namespace="demo",
            pod="payment-high-risk",
            risk_level="HIGH",
            risk_score=70,
            recommendation="Check container image.",
        )
    )

    builder = DigestPayloadBuilder(orch)
    fake_containers = {
        ("demo", "payment-high-risk"): [
            {"name": "payment-api", "image": "ghcr.io/company/payment:v2.4.1", "restarts": 5, "ready": True},
            {"name": "envoy-sidecar", "image": "envoyproxy/envoy:v1.29", "restarts": 0, "ready": True},
        ]
    }
    with patch.object(builder, "_collect_pod_containers", return_value=fake_containers):
        svc = DigestService(orch, payload_builder=builder)
        digest = svc.generate_digest(window_hours=6.0)

    pods_block = digest["snapshot"]["pods"]
    assert "(70 + 0) / 2 = 35.0" in pods_block["avg_formula"]
    assert len(pods_block["scoring_metrics"]) >= 4
    inc_containers = digest["snapshot"]["incidents"]["items"][0]["containers"]
    assert inc_containers[0]["image"] == "ghcr.io/company/payment:v2.4.1"
    assert inc_containers[1]["image"] == "envoyproxy/envoy:v1.29"
    assert "ghcr.io/company/payment:v2.4.1" in digest["summary_text"]
    assert "envoyproxy/envoy:v1.29" in digest["summary_text"]
