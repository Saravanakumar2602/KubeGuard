"""Lightweight Gemini REST API client optimized for low-token Shift / Ops Digests."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict

import requests

logger = logging.getLogger("kubeguard-digest-gemini")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

SYSTEM_PROMPT = (
    "You are KubeGuard AI SRE Assistant. Summarize Kubernetes cluster health, ML predictions, "
    "active incidents, and auto-healing actions from the JSON telemetry snapshot. "
    "Be concise, factual, and actionable. Always output exactly these 4 markdown headings: "
    "### Cluster Status, ### Predictions & Trends, ### Incidents, ### Recommended Actions. "
    "In Cluster Status, explain the Average Risk Score using pods.avg_formula, pods.scoring_metrics, "
    "and each pod's score_breakdown so it is clear how every pod's risk score was calculated. "
    "In Incidents, clearly state the Pod name (namespace/pod) and list every container name and image "
    "from 'containers' (with container restarts if shown). "
    "In Recommended Actions, provide concrete next steps for each active incident and auto-healing status. "
    "Never invent metrics, container names, or images not present in the JSON."
)


@dataclass
class GeminiResult:
    """Structured response from Gemini API call."""

    summary_text: str
    model_used: str
    prompt_tokens: int = 0
    output_tokens: int = 0


class GeminiClient:
    """Minimal HTTP client for Google Gemini generateContent API."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        max_output_tokens: int = 900,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.max_output_tokens = max_output_tokens
        self.timeout_seconds = timeout_seconds

    def summarize(self, snapshot: Dict[str, Any]) -> GeminiResult:
        """Send compact JSON snapshot to Gemini and return concise SRE digest."""
        if not self.api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")

        url = f"{GEMINI_API_BASE}/{self.model}:generateContent"
        compact_json = json.dumps(snapshot, separators=(",", ":"))
        user_prompt = (
            f"Generate a Shift Ops Digest for the last {snapshot.get('window_hours', 6)} hours "
            f"from this KubeGuard telemetry JSON:\n{compact_json}"
        )

        body = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": self.max_output_tokens,
            },
        }

        resp = requests.post(
            url,
            headers={"x-goog-api-key": self.api_key},
            json=body,
            timeout=self.timeout_seconds,
        )
        resp.raise_for_status()
        data = resp.json()

        candidates = data.get("candidates") or []
        if not candidates:
            raise RuntimeError(f"Gemini returned no candidates: {data}")

        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            raise RuntimeError("Gemini returned empty summary text.")

        usage = data.get("usageMetadata") or {}
        return GeminiResult(
            summary_text=text,
            model_used=self.model,
            prompt_tokens=int(usage.get("promptTokenCount", 0)),
            output_tokens=int(usage.get("candidatesTokenCount", 0)),
        )
