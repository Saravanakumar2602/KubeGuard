"""Backwards-compatible Gemini client shim delegating to digest.providers."""

from __future__ import annotations

from digest.providers import (
    DEFAULT_GEMINI_BASE_URL as GEMINI_API_BASE,
    SYSTEM_PROMPT,
    GeminiLLMClient as GeminiClient,
    LLMResult as GeminiResult,
)

__all__ = [
    "GEMINI_API_BASE",
    "SYSTEM_PROMPT",
    "GeminiClient",
    "GeminiResult",
]
