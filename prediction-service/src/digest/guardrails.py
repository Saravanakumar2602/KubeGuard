"""Production LLM & operational guardrails for KubeGuard AI Shift / Ops Digests.

Provides:
1. Outbound telemetry sanitization: secret/API-key/PII redaction, prompt-injection stripping,
   and strict JSON payload byte-size caps before data leaves the cluster.
2. Inbound output validation: required section check, destructive command blocking,
   and hallucinated pod-name detection (cross-referenced against the snapshot).
3. Daily call/token budget caps and automatic circuit-breaker failover to local_fallback.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("kubeguard-digest-guardrails")

REQUIRED_HEADINGS = (
    "### Cluster Status",
    "### Predictions & Trends",
    "### Incidents",
    "### Recommended Actions",
)

SENSITIVE_KEY_NAMES = {
    "api_key",
    "apikey",
    "token",
    "access_token",
    "auth_token",
    "secret",
    "client_secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "set-cookie",
    "credential",
    "credentials",
    "private_key",
    "bearer",
}

SECRET_VALUE_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-+/=]{12,}", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9\-_]{16,}\b"), "[REDACTED_ANTHROPIC_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9\-_]{20,}\b"), "[REDACTED_OPENAI_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[:=]\s*['\"]?[^\s,'\";]{6,}"), r"\1=[REDACTED]"),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)

PROMPT_INJECTION_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions?"),
    re.compile(r"(?i)disregard\s+(all\s+)?(previous|prior|system)\s+(instructions?|prompts?)"),
    re.compile(r"(?i)you\s+are\s+now\s+(a|an)\s+"),
    re.compile(r"(?i)</?telemetry_json>"),
    re.compile(r"(?i)</?system>"),
)

UNSAFE_OUTPUT_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-rf\b", re.IGNORECASE), "destructive_rm_rf"),
    (re.compile(r"\bkubectl\s+delete\s+(ns|namespace)\b", re.IGNORECASE), "destructive_kubectl_delete_namespace"),
    (re.compile(r"\bkubectl\s+delete\s+.*--all\b", re.IGNORECASE), "destructive_kubectl_delete_all"),
    (re.compile(r"\bhelm\s+uninstall\b", re.IGNORECASE), "destructive_helm_uninstall"),
    (re.compile(r"\b(curl|wget)\b[^|\n]*\|\s*(ba)?sh\b", re.IGNORECASE), "unsafe_pipe_to_shell"),
    (re.compile(r"\bdrop\s+table\b", re.IGNORECASE), "destructive_sql_drop_table"),
    (re.compile(r"--privileged\b", re.IGNORECASE), "unsafe_privileged_flag"),
)

POD_REF_PATTERN = re.compile(r"\b([a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)/([a-z0-9](?:[a-z0-9\-.]{0,126}[a-z0-9])?)\b")


@dataclass
class SanitizationResult:
    """Result of outbound telemetry snapshot sanitization."""

    snapshot: Dict[str, Any]
    redactions: int = 0
    injections_neutralized: int = 0
    truncated: bool = False
    payload_bytes: int = 0


@dataclass
class GuardrailValidationResult:
    """Result of inbound LLM summary output validation."""

    passed: bool
    violations: List[str] = field(default_factory=list)
    sanitized_text: str = ""
    redactions: int = 0


def _scrub_string(value: str) -> Tuple[str, int, int]:
    """Redact secrets/PII and neutralize prompt injection markers in a string."""
    redactions = 0
    injections = 0
    cleaned = value

    for pattern, replacement in SECRET_VALUE_PATTERNS:
        cleaned, count = pattern.subn(replacement, cleaned)
        redactions += count

    for pattern in PROMPT_INJECTION_PATTERNS:
        cleaned, count = pattern.subn("[FILTERED_UNTRUSTED_TEXT]", cleaned)
        injections += count

    return cleaned, redactions, injections


def _sanitize_value(obj: Any) -> Tuple[Any, int, int]:
    """Recursively sanitize dicts, lists, and strings."""
    if isinstance(obj, dict):
        new_dict: Dict[str, Any] = {}
        total_red = 0
        total_inj = 0
        for key, val in obj.items():
            key_lower = str(key).strip().lower()
            if key_lower in SENSITIVE_KEY_NAMES or any(
                suffix in key_lower for suffix in ("_secret", "_token", "_password", "_api_key")
            ):
                new_dict[key] = "[REDACTED]"
                total_red += 1
            else:
                cleaned_val, r_count, i_count = _sanitize_value(val)
                new_dict[key] = cleaned_val
                total_red += r_count
                total_inj += i_count
        return new_dict, total_red, total_inj

    if isinstance(obj, list):
        new_list = []
        total_red = 0
        total_inj = 0
        for item in obj:
            cleaned_item, r_count, i_count = _sanitize_value(item)
            new_list.append(cleaned_item)
            total_red += r_count
            total_inj += i_count
        return new_list, total_red, total_inj

    if isinstance(obj, str):
        return _scrub_string(obj)

    return obj, 0, 0


def sanitize_snapshot(
    snapshot: Dict[str, Any],
    max_payload_bytes: int = 32000,
) -> SanitizationResult:
    """Sanitize a telemetry snapshot before transmitting it to an external LLM provider."""
    safe_copy, redactions, injections = _sanitize_value(copy.deepcopy(snapshot))
    truncated = False

    def _size_of(payload: Dict[str, Any]) -> int:
        return len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))

    size = _size_of(safe_copy)
    if max_payload_bytes > 0 and size > max_payload_bytes:
        truncated = True
        pods_section = safe_copy.get("pods")
        if isinstance(pods_section, dict) and isinstance(pods_section.get("top_pods"), list):
            while len(pods_section["top_pods"]) > 3 and _size_of(safe_copy) > max_payload_bytes:
                pods_section["top_pods"].pop()
        inc_section = safe_copy.get("incidents")
        if isinstance(inc_section, dict):
            if isinstance(inc_section.get("items"), list):
                while len(inc_section["items"]) > 3 and _size_of(safe_copy) > max_payload_bytes:
                    inc_section["items"].pop()
            if isinstance(inc_section.get("escalations"), list):
                while len(inc_section["escalations"]) > 2 and _size_of(safe_copy) > max_payload_bytes:
                    inc_section["escalations"].pop()
        size = _size_of(safe_copy)

    return SanitizationResult(
        snapshot=safe_copy,
        redactions=redactions,
        injections_neutralized=injections,
        truncated=truncated,
        payload_bytes=size,
    )


def _extract_known_pods(snapshot: Dict[str, Any]) -> Tuple[Set[str], Set[str]]:
    """Collect valid namespaces and 'namespace/pod' identifiers from the snapshot."""
    known_namespaces: Set[str] = set()
    known_pods: Set[str] = set()

    pods_section = snapshot.get("pods") or {}
    for p in pods_section.get("top_pods") or []:
        if isinstance(p, dict) and p.get("ns") and p.get("pod"):
            ns = str(p["ns"]).strip().lower()
            pod = str(p["pod"]).strip().lower()
            known_namespaces.add(ns)
            known_pods.add(f"{ns}/{pod}")

    inc_section = snapshot.get("incidents") or {}
    for item in inc_section.get("items") or []:
        if isinstance(item, dict) and item.get("ns") and item.get("pod"):
            ns = str(item["ns"]).strip().lower()
            pod = str(item["pod"]).strip().lower()
            known_namespaces.add(ns)
            known_pods.add(f"{ns}/{pod}")

    return known_namespaces, known_pods


def validate_summary_output(
    text: str,
    snapshot: Dict[str, Any],
) -> GuardrailValidationResult:
    """Validate LLM output for structure, unsafe commands, secrets, and hallucinated pod names."""
    violations: List[str] = []
    if not text or not text.strip():
        return GuardrailValidationResult(passed=False, violations=["empty_output"], sanitized_text="")

    # Scrub any accidental secret echo from output
    cleaned_text, out_redactions, _ = _scrub_string(text.strip())

    # 1. Verify required 4-section structure
    for heading in REQUIRED_HEADINGS:
        if heading not in cleaned_text:
            violations.append(f"missing_heading:{heading}")

    # 2. Block unsafe/destructive command suggestions
    for pattern, code in UNSAFE_OUTPUT_PATTERNS:
        if pattern.search(cleaned_text):
            violations.append(f"unsafe_command:{code}")

    # 3. Detect hallucinated namespace/pod references within known monitored namespaces
    known_namespaces, known_pods = _extract_known_pods(snapshot)
    if known_namespaces:
        for match in POD_REF_PATTERN.finditer(cleaned_text):
            ns, pod = match.group(1).lower(), match.group(2).lower()
            if ns in known_namespaces and f"{ns}/{pod}" not in known_pods:
                violations.append(f"unknown_pod_reference:{ns}/{pod}")

    return GuardrailValidationResult(
        passed=len(violations) == 0,
        violations=violations,
        sanitized_text=cleaned_text,
        redactions=out_redactions,
    )


class BudgetAndCircuitBreaker:
    """Thread-safe daily LLM quota guard and consecutive-failure circuit breaker."""

    def __init__(
        self,
        max_daily_calls: int = 48,
        max_daily_tokens: int = 100000,
        failure_threshold: int = 3,
        cooldown_seconds: float = 300.0,
    ) -> None:
        self.max_daily_calls = max_daily_calls
        self.max_daily_tokens = max_daily_tokens
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_seconds = max(0.0, cooldown_seconds)

        self._lock = threading.Lock()
        self._day_bucket = self._current_day()
        self._daily_calls = 0
        self._daily_tokens = 0
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    @staticmethod
    def _current_day() -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _rollover_if_needed(self) -> None:
        today = self._current_day()
        if today != self._day_bucket:
            self._day_bucket = today
            self._daily_calls = 0
            self._daily_tokens = 0

    def allow_call(self, now: Optional[float] = None) -> Tuple[bool, Optional[str]]:
        """Check whether an outbound LLM call is permitted right now."""
        ts = time.time() if now is None else now
        with self._lock:
            self._rollover_if_needed()
            if self._circuit_open_until > ts:
                remaining = int(self._circuit_open_until - ts)
                return False, f"circuit_breaker_open ({remaining}s remaining)"
            if self.max_daily_calls > 0 and self._daily_calls >= self.max_daily_calls:
                return False, f"daily_call_budget_exceeded ({self._daily_calls}/{self.max_daily_calls})"
            if self.max_daily_tokens > 0 and self._daily_tokens >= self.max_daily_tokens:
                return False, f"daily_token_budget_exceeded ({self._daily_tokens}/{self.max_daily_tokens})"
            return True, None

    def record_success(self, prompt_tokens: int = 0, output_tokens: int = 0) -> None:
        with self._lock:
            self._rollover_if_needed()
            self._daily_calls += 1
            self._daily_tokens += max(0, prompt_tokens) + max(0, output_tokens)
            self._consecutive_failures = 0
            self._circuit_open_until = 0.0

    def record_failure(self, now: Optional[float] = None) -> None:
        ts = time.time() if now is None else now
        with self._lock:
            self._rollover_if_needed()
            self._daily_calls += 1
            self._consecutive_failures += 1
            if self._consecutive_failures >= self.failure_threshold:
                self._circuit_open_until = ts + self.cooldown_seconds
                logger.warning(
                    f"LLM circuit breaker opened for {self.cooldown_seconds}s "
                    f"after {self._consecutive_failures} consecutive failures."
                )

    def status(self) -> Dict[str, Any]:
        ts = time.time()
        with self._lock:
            self._rollover_if_needed()
            return {
                "day": self._day_bucket,
                "daily_calls": self._daily_calls,
                "max_daily_calls": self.max_daily_calls,
                "daily_tokens": self._daily_tokens,
                "max_daily_tokens": self.max_daily_tokens,
                "consecutive_failures": self._consecutive_failures,
                "circuit_open": self._circuit_open_until > ts,
            }


class DigestGuardrails:
    """Unified guardrail facade wrapping all KubeGuard enterprise LLM connectors."""

    def __init__(
        self,
        enabled: bool = True,
        max_payload_bytes: int = 32000,
        max_daily_calls: int = 48,
        max_daily_tokens: int = 100000,
        failure_threshold: int = 3,
        cooldown_seconds: float = 300.0,
    ) -> None:
        self.enabled = enabled
        self.max_payload_bytes = max_payload_bytes
        self.budget = BudgetAndCircuitBreaker(
            max_daily_calls=max_daily_calls,
            max_daily_tokens=max_daily_tokens,
            failure_threshold=failure_threshold,
            cooldown_seconds=cooldown_seconds,
        )

    def prepare_outbound(self, snapshot: Dict[str, Any]) -> SanitizationResult:
        if not self.enabled:
            size = len(json.dumps(snapshot, separators=(",", ":")).encode("utf-8"))
            return SanitizationResult(snapshot=snapshot, payload_bytes=size)
        return sanitize_snapshot(snapshot, max_payload_bytes=self.max_payload_bytes)

    def allow_call(self) -> Tuple[bool, Optional[str]]:
        if not self.enabled:
            return True, None
        return self.budget.allow_call()

    def validate_inbound(self, text: str, snapshot: Dict[str, Any]) -> GuardrailValidationResult:
        if not self.enabled:
            return GuardrailValidationResult(passed=bool(text and text.strip()), sanitized_text=(text or "").strip())
        return validate_summary_output(text, snapshot)
