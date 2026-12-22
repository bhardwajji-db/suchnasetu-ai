"""Production email, CORS, URL, and secret-redaction validation helpers (Phase C — Task C6)."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import urlparse

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_INSECURE_SECRET_DEFAULT = "suchnasetu-dev-insecure-secret-key-change-in-production"
_SENSITIVE_KEY_TOKENS = ("password", "secret", "token", "api_key", "apikey", "authorization", "credential")


def is_loopback_url(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    return host in _LOOPBACK_HOSTS


def get_strict_production_cors_origins(
    configured_origins: List[str],
    public_app_url: Optional[str] = None,
    app_env: str = "production",
) -> List[str]:
    """Filters loopback origins out in production while preserving explicit HTTPS/trusted origins."""
    is_prod = (app_env or "").lower().strip() == "production"
    origins: List[str] = []
    candidates = list(configured_origins or [])
    if public_app_url:
        candidates.append(public_app_url)
    for raw in candidates:
        clean = (raw or "").strip().rstrip("/")
        if not clean:
            continue
        if is_prod and (clean == "*" or is_loopback_url(clean)):
            continue
        if clean not in origins:
            origins.append(clean)
    return origins


def validate_production_readiness_config(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Validates production environment configuration without exposing any secret values."""
    src = os.environ if env is None else env
    app_env = (src.get("APP_ENV") or "development").lower().strip()
    errors: List[str] = []
    warnings: List[str] = []

    if app_env != "production":
        return {"ok": True, "app_env": app_env, "errors": errors, "warnings": warnings}

    secret = (src.get("AUTH_SECRET_KEY") or "").strip()
    if not secret or secret == _INSECURE_SECRET_DEFAULT or len(secret) < 16:
        errors.append("AUTH_SECRET_KEY must be set to a strong (>=16 char) secret in production.")

    cookie_secure = (src.get("AUTH_COOKIE_SECURE") or "false").lower().strip()
    if cookie_secure not in ("true", "1", "yes"):
        errors.append("AUTH_COOKIE_SECURE must be true in production.")

    public_url = (src.get("AUTH_PUBLIC_APP_URL") or "").strip()
    if not public_url or not public_url.startswith("https://") or is_loopback_url(public_url):
        errors.append("AUTH_PUBLIC_APP_URL must be an explicit non-loopback https:// URL in production.")

    cors_raw = (src.get("CORS_ALLOWED_ORIGINS") or "").strip()
    cors_origins = get_strict_production_cors_origins(
        cors_raw.split(",") if cors_raw else [],
        public_app_url=public_url if public_url.startswith("https://") else None,
        app_env="production",
    )
    if not cors_origins:
        errors.append("CORS_ALLOWED_ORIGINS must specify at least one non-loopback origin in production.")

    email_backend = (src.get("AUTH_EMAIL_BACKEND") or "console").lower().strip()
    allow_console_staging = (src.get("ALLOW_CONSOLE_EMAIL_IN_STAGING") or "false").lower().strip() in ("true", "1", "yes")
    if email_backend == "console" and not allow_console_staging:
        errors.append("AUTH_EMAIL_BACKEND='console' is disallowed in production (configure SMTP or set ALLOW_CONSOLE_EMAIL_IN_STAGING=true).")
    elif email_backend == "smtp":
        for key in ("SMTP_HOST", "SMTP_FROM_EMAIL"):
            if not (src.get(key) or "").strip():
                errors.append(f"{key} is required when AUTH_EMAIL_BACKEND='smtp'.")
    elif email_backend == "console" and allow_console_staging:
        warnings.append("Console email backend enabled explicitly for staging.")

    trusted_proxies = (src.get("TRUSTED_PROXIES") or "").strip()
    if not trusted_proxies:
        warnings.append("TRUSTED_PROXIES is unset; verify reverse-proxy client IP handling.")

    return {"ok": len(errors) == 0, "app_env": app_env, "errors": errors, "warnings": warnings}


def redact_sensitive_context(data: Mapping[str, Any]) -> Dict[str, Any]:
    """Redacts passwords, tokens, API keys, and credentials from structured log payloads."""
    redacted: Dict[str, Any] = {}
    for key, value in data.items():
        lowered = key.lower()
        if any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS):
            redacted[key] = "[REDACTED]"
        elif isinstance(value, Mapping):
            redacted[key] = redact_sensitive_context(value)
        else:
            redacted[key] = value
    return redacted
