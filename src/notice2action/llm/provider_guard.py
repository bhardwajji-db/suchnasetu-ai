"""AI provider privacy-consent guard, readiness check, and bounded retry helper (Phase C — Task C7)."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, TypeVar

T = TypeVar("T")

EXTERNAL_AI_PROVIDERS = frozenset({"openrouter", "gemini", "huggingface"})
LOCAL_AI_PROVIDERS = frozenset({"ollama"})


@dataclass(frozen=True)
class ProviderReadiness:
    provider: str
    is_external: bool
    configured: bool
    consent_required: bool
    detail: str


def assert_external_ai_consent(
    provider: Optional[str],
    external_ai_consent: bool,
    consent_required: bool = True,
) -> None:
    """Raises PermissionError before sending notice content to an external AI provider without consent."""
    effective = (provider or "ollama").lower().strip()
    if effective in EXTERNAL_AI_PROVIDERS and consent_required and not external_ai_consent:
        raise PermissionError(
            f"Explicit user consent is required before sending notice content to external AI provider '{effective}'."
        )


def check_provider_readiness(
    provider: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> ProviderReadiness:
    """Returns non-secret readiness status for the configured AI provider (never exposes API keys)."""
    src = os.environ if env is None else env
    effective = (provider or src.get("LLM_PROVIDER") or "ollama").lower().strip()
    consent_req = (src.get("ALLOW_EXTERNAL_AI_CONSENT_REQUIRED") or "true").lower().strip() in ("true", "1", "yes")

    if effective in LOCAL_AI_PROVIDERS:
        base_url = (src.get("OLLAMA_BASE_URL") or "http://127.0.0.1:11434").strip()
        return ProviderReadiness(
            provider=effective,
            is_external=False,
            configured=bool(base_url),
            consent_required=False,
            detail="Local Ollama provider configured.",
        )

    key_map = {
        "openrouter": ("OPENROUTER_API_KEY",),
        "gemini": ("GEMINI_API_KEY",),
        "huggingface": ("HF_TOKEN", "HUGGINGFACE_API_KEY"),
    }
    required_keys = key_map.get(effective)
    if not required_keys:
        return ProviderReadiness(
            provider=effective,
            is_external=True,
            configured=False,
            consent_required=consent_req,
            detail=f"Unknown provider '{effective}'.",
        )
    configured = any(bool((src.get(k) or "").strip()) for k in required_keys)
    return ProviderReadiness(
        provider=effective,
        is_external=True,
        configured=configured,
        consent_required=consent_req,
        detail="API key present." if configured else f"Missing required key ({' or '.join(required_keys)}).",
    )


def call_with_bounded_retry(
    fn: Callable[[], T],
    max_attempts: int = 2,
    base_delay_s: float = 0.05,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """Executes an AI provider call with bounded exponential backoff on transient failures."""
    tries = max(1, int(max_attempts))
    last_exc: Optional[BaseException] = None
    for attempt in range(1, tries + 1):
        try:
            return fn()
        except PermissionError:
            # Never retry consent/authorization failures
            raise
        except Exception as exc:
            last_exc = exc
            if attempt < tries:
                sleep_fn(base_delay_s * (2 ** (attempt - 1)))
    assert last_exc is not None
    raise last_exc
