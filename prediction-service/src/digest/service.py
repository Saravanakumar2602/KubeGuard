"""Shift / Ops Digest orchestration, AI usage optimization (cache + dedup), and DB persistence."""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Dict, List, Optional

import requests

from digest.collector import DigestPayloadBuilder
from digest.gemini_client import GeminiClient

logger = logging.getLogger("kubeguard-digest-service")


class DigestService:
    """Coordinates Shift / Ops Digest generation, AI quota optimization, persistence, and webhook delivery."""

    def __init__(
        self,
        orchestrator: Any,
        gemini_client: Optional[GeminiClient] = None,
        payload_builder: Optional[DigestPayloadBuilder] = None,
    ) -> None:
        self.orchestrator = orchestrator
        self.config = orchestrator.config
        self.backend = orchestrator.backend
        self.builder = payload_builder or DigestPayloadBuilder(orchestrator)
        self.gemini_client = gemini_client or GeminiClient(
            api_key=self.config.gemini_api_key,
            model=self.config.gemini_model,
            max_output_tokens=self.config.digest_max_output_tokens,
        )
        self._last_cached_at: float = 0.0
        self._last_cached_digest: Optional[Dict[str, Any]] = None
        self._event_cooldowns: Dict[str, float] = {}

    def trigger_event_digest(
        self,
        pod_key: str,
        reason: str,
        window_hours: float = 1.0,
    ) -> Optional[Dict[str, Any]]:
        """Trigger an event-driven digest on HIGH risk or healing events with per-pod cooldown."""
        now = time.time()
        last_ts = self._event_cooldowns.get(pod_key, 0.0)
        cooldown = getattr(self.config, "digest_event_cooldown_seconds", 3600.0)
        if (now - last_ts) < cooldown:
            return None

        self._event_cooldowns[pod_key] = now
        logger.info(f"Triggering event-driven Shift Ops Digest for '{pod_key}' (reason: {reason})")
        return self.generate_digest(window_hours=window_hours, force=False, notify_webhook=True)

    def generate_digest(
        self,
        window_hours: Optional[float] = None,
        force: bool = False,
        notify_webhook: bool = False,
    ) -> Dict[str, Any]:
        """Generate or reuse an optimized Shift / Ops Digest."""
        hours = window_hours if window_hours and window_hours > 0 else self.config.digest_interval_hours
        now = time.time()

        # Optimization 1: Short-TTL in-memory cache for rapid repeated queries
        if (
            not force
            and self._last_cached_digest is not None
            and (now - self._last_cached_at) < self.config.digest_cache_ttl_seconds
            and self._last_cached_digest.get("window_hours") == hours
        ):
            cached = dict(self._last_cached_digest)
            cached["cached"] = True
            return cached

        latest = self.get_latest_digest()
        previous_avg_risk: Optional[float] = None
        if latest and isinstance(latest.get("snapshot"), dict):
            prev_pods = latest["snapshot"].get("pods") or {}
            if "avg_risk_score" in prev_pods:
                previous_avg_risk = float(prev_pods["avg_risk_score"])

        snapshot = self.builder.build_snapshot(window_hours=hours, previous_avg_risk=previous_avg_risk)
        fingerprint = self.builder.compute_fingerprint(snapshot)

        # Optimization 2: Fingerprint deduplication — skip Gemini API if cluster state is unchanged
        if not force and self.config.digest_skip_unchanged:
            if latest and latest.get("state_fingerprint") == fingerprint:
                latest_copy = dict(latest)
                latest_copy["source"] = "cached"
                latest_copy["cached"] = True
                self._last_cached_at = now
                self._last_cached_digest = latest_copy
                logger.info("Shift Ops Digest skipped Gemini API call (cluster state unchanged).")
                return latest_copy

        # Call Gemini if API key is configured, else fall back cleanly to deterministic summary
        model_used = self.config.gemini_model
        source = "local_fallback"
        prompt_tokens = 0
        output_tokens = 0

        if self.config.gemini_api_key:
            try:
                res = self.gemini_client.summarize(snapshot)
                summary_text = res.summary_text
                model_used = res.model_used
                prompt_tokens = res.prompt_tokens
                output_tokens = res.output_tokens
                source = "gemini"
            except Exception as err:
                logger.warning(f"Gemini digest call failed, using deterministic fallback: {err}")
                summary_text = self._build_fallback_summary(snapshot)
        else:
            summary_text = self._build_fallback_summary(snapshot)

        digest_record = {
            "digest_id": f"digest-{uuid.uuid4().hex[:12]}",
            "created_at": now,
            "created_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
            "window_hours": hours,
            "state_fingerprint": fingerprint,
            "summary_text": summary_text,
            "model_used": model_used,
            "source": source,
            "prompt_tokens": prompt_tokens,
            "output_tokens": output_tokens,
            "cached": False,
            "snapshot": snapshot,
        }

        self._save_digest(digest_record)
        self._last_cached_at = now
        self._last_cached_digest = digest_record

        if notify_webhook and self.config.digest_webhook_url:
            self._send_webhook(digest_record)

        return digest_record

    def get_latest_digest(self) -> Optional[Dict[str, Any]]:
        """Return the most recently persisted digest from the database."""
        row = self.backend.fetchone(
            "SELECT * FROM ops_digests ORDER BY created_at DESC LIMIT 1"
        )
        return self._row_to_dict(row) if row else None

    def list_digests(self, limit: int = 10) -> List[Dict[str, Any]]:
        """List recent Shift / Ops Digests."""
        rows = self.backend.fetchall(
            "SELECT * FROM ops_digests ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [self._row_to_dict(r) for r in rows]

    def _save_digest(self, record: Dict[str, Any]) -> None:
        self.backend.execute(
            """
            INSERT INTO ops_digests (
                digest_id, created_at, window_hours, state_fingerprint,
                summary_text, model_used, source, prompt_tokens, output_tokens, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record["digest_id"],
                record["created_at"],
                record["window_hours"],
                record["state_fingerprint"],
                record["summary_text"],
                record["model_used"],
                record["source"],
                record["prompt_tokens"],
                record["output_tokens"],
                json.dumps(record["snapshot"]),
            ),
        )

    def _row_to_dict(self, row: Dict[str, Any]) -> Dict[str, Any]:
        ts = float(row["created_at"])
        snapshot = {}
        if row.get("payload_json"):
            try:
                snapshot = json.loads(row["payload_json"])
            except Exception:
                snapshot = {}
        return {
            "digest_id": row["digest_id"],
            "created_at": ts,
            "created_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)),
            "window_hours": row["window_hours"],
            "state_fingerprint": row["state_fingerprint"],
            "summary_text": row["summary_text"],
            "model_used": row["model_used"],
            "source": row["source"],
            "prompt_tokens": row.get("prompt_tokens", 0),
            "output_tokens": row.get("output_tokens", 0),
            "cached": False,
            "snapshot": snapshot,
        }

    def _build_fallback_summary(self, snapshot: Dict[str, Any]) -> str:
        """Generate a clean deterministic summary when Gemini API is disabled or unreachable."""
        pods = snapshot["pods"]
        counts = pods["counts"]
        pred = snapshot["predictions"]
        inc = snapshot["incidents"]
        heal = snapshot["healing"]

        lines = [
            f"### Cluster Status",
            f"- **Monitored Pods:** {pods['total']} total ({counts.get('HIGH', 0)} HIGH, {counts.get('MEDIUM', 0)} MEDIUM, {counts.get('LOW', 0)} LOW).",
            f"- **Average Risk Score:** {pods.get('avg_risk_score', 0.0)} (trend: {pods.get('risk_trend', 'stable')}, delta: {pods.get('avg_risk_delta', 0.0)}) — Formula: `{pods.get('avg_formula', 'N/A')}`.",
            f"- **Metrics Used for Risk Scoring:** {'; '.join(pods.get('scoring_metrics', []))}.",
            "- **How Each Pod's Score Was Calculated:**",
        ]
        for p in pods["top_pods"][:10]:
            lines.append(
                f"  - Pod `{p['ns']}/{p['pod']}` = **{p['score']}/100 ({p['risk']})**: {p.get('score_breakdown', 'baseline')}."
            )

        lines.extend([
            "",
            "### Predictions & Trends",
            f"- **ML Model:** {pred['algorithm']} {pred['model_version']} ({pred['source']}, {pred['feature_samples']} stored samples).",
        ])
        for p in pods["top_pods"][:10]:
            c_desc = ""
            if p.get("containers"):
                c_desc = " | Containers: " + ", ".join(f"`{c['name']}` (`{c['image']}`)" for c in p["containers"])
            lines.append(
                f"- Pod `{p['ns']}/{p['pod']}`: {p['risk']} ({p['score']}/100) | anomaly={p['anomaly']} | mem_trend={p['mem_bps']} B/s | restarts={p['restarts']}{c_desc}"
            )

        lines.extend([
            "",
            "### Incidents",
            f"- **Active Incidents:** {inc['active']} (Resolved in window: {inc['resolved_in_window']}, Auto-Healing: {heal['mode']} with {heal['attempts_in_window']} attempts).",
        ])
        for item in inc.get("items", [])[:10]:
            c_desc = ""
            if item.get("containers"):
                c_desc = " | Affected containers: " + ", ".join(
                    f"`{c['name']}` (Image: `{c['image']}`, Restarts: {c.get('restarts', 0)})"
                    for c in item["containers"]
                )
            lines.append(
                f"- **Pod `{item['ns']}/{item['pod']}`** ({item['risk']}, score: {item['score']}, signals: {', '.join(item.get('signals', []))}).{c_desc}"
            )
        if inc.get("escalations"):
            lines.append(f"- **Recent Escalations:** {'; '.join(inc['escalations'][:3])}")

        lines.extend([
            "",
            "### Recommended Actions",
        ])
        if inc.get("items"):
            for item in inc["items"][:5]:
                lines.append(f"- **Pod `{item['ns']}/{item['pod']}`:** {item.get('rec', 'Monitor pod metrics.')}")
        else:
            lines.append("- All monitored pods are operating within normal baselines. No immediate action required.")

        return "\n".join(lines)

    def _send_webhook(self, record: Dict[str, Any]) -> None:
        """Send digest summary to configured Slack/Teams/Email webhook."""
        try:
            payload = {
                "text": f"*KubeGuard Shift Ops Digest ({record['window_hours']}h)*\n\n{record['summary_text']}",
                "digest_id": record["digest_id"],
                "source": record["source"],
            }
            requests.post(self.config.digest_webhook_url, json=payload, timeout=10.0)
        except Exception as err:
            logger.warning(f"Failed to deliver Shift Ops Digest webhook: {err}")
