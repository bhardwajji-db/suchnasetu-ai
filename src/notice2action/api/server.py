"""

SuchnaSetu AI — FastAPI REST Backend

Modular REST layer supporting:

- Multi-provider LLMs (Ollama, OpenRouter, Gemini, Hugging Face)

- Evidence indexing and citation retrieval (EvidenceService)

- Isolated analysis sessions (SessionStore)

- Six Core Legal Notice Fields and human-in-the-loop confirmation

- Adaptive OCR (Tesseract / RapidOCR)

- Multilingual translation (English and Hindi)

- Reading-level calibration (Simple, Standard, Detailed)

- Multi-Notice Revision Ledger and Corrigendum Tracking

- Explainable Applicant Eligibility Engine

"""



from __future__ import annotations



import io

import os

import time

import uuid

import hashlib

import asyncio

import threading

import logging

from pathlib import Path
from typing import List, Optional, Dict, Any
from contextlib import asynccontextmanager



from fastapi import FastAPI, UploadFile, File, Form, Header, HTTPException, Request, Response, Depends, Body

from fastapi.middleware.cors import CORSMiddleware

from fastapi.responses import JSONResponse, FileResponse

from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel, Field

from PIL import Image



from notice2action.config import config, run_preflight_diagnostics, PROJECT_ROOT

from notice2action.schemas import (

    StructuredNotice,

    SixCoreFields,

    PlainLanguageSummary,

    ActionChecklist,

    FollowUpAnswer,

    ExtractedFact,

    RevisionLedger,

    RevisionEntry,

    NoticeRelationship,

    RelationshipType,

    ChangeCategory,

    CompareNoticesRequest,

    EligibilityCriterion,

    CriterionType,

    ApplicantProfile,

    CriterionEvaluationResult,

    EligibilityAssessment,

    EvaluateEligibilityRequest,

    VerifyEvidenceRequest,

    VerifyEvidenceResponse,

    TrustEvidence,

    EvaluatePersonalImpactRequest,

    PersonalImpactReport,

    GenerateActionPlanRequest,

    UpdateActionStatusRequest,

    PersonalizedActionPlan,

    NoticeMetadata,

    WorkspaceTimelineReport,

)

from notice2action.ingestion import ingest_pasted_text, ingest_uploaded_file

from notice2action.security import validate_uploaded_file, SecurityValidationError

from notice2action.ocr import extract_text_from_image, get_ocr_engine

from notice2action.analysis import NoticeAnalyzer

from notice2action.summary import generate_deterministic_summary

from notice2action.checklist import generate_action_checklist

from notice2action.translation import (

    SUPPORTED_LANGUAGES,

    translate_summary,

    translate_checklist,

    translate_summary_to_hindi,

    translate_checklist_to_hindi,

    translate_notice_package,

)

from notice2action.followup import FollowUpAssistant

from notice2action.tts import generate_audio_bytes

from notice2action.llm import (

    get_llm_client,

    get_all_provider_statuses,

    LLMClientError,

    LLMConfigError,

    LLMAuthError,

    LLMConnectionError,

    LLMTimeoutError,

    LLMRateLimitError,

    LLMModelError,

)

from notice2action.services.evidence_service import evidence_service, EvidenceCitation

from notice2action.services.session_store import session_store, SessionState

from notice2action.storage.db import get_db

from notice2action.language_detection import detect_document_language

from notice2action.services.relationship_engine import relationship_engine

from notice2action.services.revision_engine import revision_engine

from notice2action.services.eligibility_engine import eligibility_engine

from notice2action.services.trust_engine import TrustEngine

from notice2action.services.impact_engine import PersonalImpactEngine

from notice2action.services.action_navigator_service import ActionNavigatorService

from notice2action.services.workspace_service import get_workspace

from notice2action.services.weekly_planner_service import weekly_planner

from notice2action.api.auth_routes import router as auth_router, get_current_user, get_current_user_or_guest, _is_request_https

from notice2action.auth.auth_service import auth_service



logger = logging.getLogger("notice2action.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager: handles startup maintenance and clean shutdown."""
    config.validate_production_security()
    try:
        from notice2action.auth.production_config import validate_production_readiness_config
        readiness = validate_production_readiness_config()
        for warn_msg in readiness.get("warnings", []):
            logger.warning("Readiness warning: %s", warn_msg)
        if not readiness.get("ok", True):
            for err_msg in readiness.get("errors", []):
                logger.warning("Production readiness check: %s", err_msg)
    except Exception as cfg_exc:
        logger.warning(f"Production readiness audit warning: {cfg_exc}")
    try:
        from notice2action.storage.db import get_db
        db_inst = get_db()
        cleanup_stats = db_inst.cleanup_stale_records()
        owner_stats = db_inst.backfill_unambiguous_document_owners()
        pruned_sessions = session_store.cleanup_expired_sessions()
        ocr_queue = _get_durable_ocr_queue()
        recovered_ocr_jobs = ocr_queue.recover_abandoned_jobs()
        pruned_ocr_jobs = ocr_queue.cleanup_expired_jobs()
        r2_reconcile_stats = None
        try:
            from notice2action.storage.storage_sync import storage_sync
            if storage_sync.is_configured:
                r2_reconcile_stats = db_inst._get_r2_reconciler(storage_sync).reconcile_pending(limit=20)
        except Exception as r2_exc:
            logger.warning(f"Startup R2 reconciliation warning: {r2_exc}")
        logger.info(
            "Startup maintenance completed: %s, owner_backfill=%s, pruned_sessions=%s, recovered_ocr_jobs=%s, pruned_ocr_jobs=%s, r2_reconcile=%s",
            cleanup_stats,
            owner_stats,
            pruned_sessions,
            recovered_ocr_jobs,
            pruned_ocr_jobs,
            r2_reconcile_stats,
        )
    except Exception as e:
        logger.warning(f"Startup maintenance warning: {e}")
    yield
    try:
        from notice2action.storage.db import get_db
        db_inst = get_db()
        try:
            db_inst.backup_to_remote_storage(force=True)
        except Exception as backup_exc:
            logger.warning(f"Shutdown R2 backup skipped/failed: {backup_exc}")
        db_inst.close()
    except Exception:
        pass


app = FastAPI(

    title="SuchnaSetu AI API",

    version="2.1.0",

    description="REST backend for SuchnaSetu AI Notice-to-Action Accessibility Assistant (PS02)",
    docs_url="/docs" if getattr(config, "enable_api_docs", True) else None,
    redoc_url="/redoc" if getattr(config, "enable_api_docs", True) else None,
    openapi_url="/openapi.json" if getattr(config, "enable_api_docs", True) else None,
    lifespan=lifespan,

)



# Authorized CORS origins configuration (Vite dev, local clients, and configured app URL)

import re

cors_regex = getattr(config, "cors_origin_regex", None)
pages_allowed = getattr(config, "cors_allow_pages_dev", True)
cloud_part = r"|([a-zA-Z0-9-]+\.)*(pages\.dev|hf\.space)" if pages_allowed else ""

if not cors_regex:
    if getattr(config, "app_env", "development").lower() != "production":
        cors_regex = rf"^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+|169\.254\.\d+\.\d+|([a-zA-Z0-9-]+\.)*trycloudflare\.com{cloud_part})(:\d+)?$"
    else:
        cors_regex = rf"^https?://(([a-zA-Z0-9-]+\.)*trycloudflare\.com{cloud_part})$"
elif pages_allowed and "pages.dev" not in cors_regex and "hf.space" not in cors_regex:
    inner = cors_regex.lstrip("^https?://").rstrip("$")
    cors_regex = rf"^https?://({inner}{cloud_part})$"

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.get_cors_origins(),
    allow_origin_regex=cors_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)



# Structured Request ID and Redacted Audit Logging Middleware

@app.middleware("http")

async def request_id_and_audit_logging(request: Request, call_next):

    req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())

    request.state.request_id = req_id

    t0 = time.time()

    

    # Safe redacted log of incoming request

    client_host = request.client.host if request.client else "unknown"

    query_str = str(request.url.query)

    if any(k in query_str.lower() for k in ("password", "token", "secret", "otp")):

        query_str = "[REDACTED_SENSITIVE_PARAMS]"

    

    logger.info(f"[{req_id}] -> {request.method} {request.url.path} from {client_host}")

    

    response = await call_next(request)

    duration_ms = (time.time() - t0) * 1000

    response.headers["X-Request-ID"] = req_id

    response.headers["X-Process-Time"] = f"{duration_ms:.2f}ms"

    

    logger.info(f"[{req_id}] <- {response.status_code} {request.method} {request.url.path} in {duration_ms:.2f}ms")

    return response





def _is_private_dev_origin(origin: str) -> bool:

    """Verifies whether an origin originates from a private RFC1918 / link-local network during local dev."""

    try:

        from urllib.parse import urlparse

        import ipaddress

        parsed = urlparse(origin)

        hostname = parsed.hostname

        port = parsed.port or (443 if parsed.scheme == "https" else 80)

        if not hostname:

            return False

        if hostname in ("localhost", "127.0.0.1", "::1", "testserver"):

            return True

        ip = ipaddress.ip_address(hostname)

        return (ip.is_private or ip.is_loopback) and port in (5173, 8000, 3000)

    except Exception:

        return False





# CSRF and Trusted-Origin Protection Middleware for state-changing requests

@app.middleware("http")

async def verify_csrf_and_origin(request: Request, call_next):

    if request.method in ("POST", "PUT", "DELETE", "PATCH"):

        origin = request.headers.get("origin")
        client_host = request.client.host if request.client else "127.0.0.1"

        if not origin:
            referer = request.headers.get("referer")
            if referer:
                try:
                    from urllib.parse import urlparse
                    ref_p = urlparse(referer)
                    if ref_p.scheme and ref_p.netloc:
                        origin = f"{ref_p.scheme}://{ref_p.netloc}"
                except Exception:
                    origin = None


        has_session_cookie = bool(
            request.cookies.get("suchnasetu_session")
            or request.cookies.get("notice2action_session")
            or request.cookies.get(getattr(config, "auth_cookie_name", "suchnasetu_session"))
        )
        trusted_origins = set(config.get_cors_origins())
        is_dev = getattr(config, "app_env", "development").lower() != "production"

        # Check trusted reverse proxy (e.g. cloudflared bound to loopback 127.0.0.1)
        client_host = request.client.host if request.client else "127.0.0.1"
        trusted_proxies = set(getattr(config, "trusted_proxies", ["127.0.0.1", "::1", "localhost", "testclient"]))

        if client_host in trusted_proxies:
            # Trust forwarded origin ONLY when request originates from a verified trusted proxy
            forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
            forwarded_proto = request.headers.get("x-forwarded-proto") or (
                "https" if _is_request_https(request) else "http"
            )
            if forwarded_host:
                forwarded_host_clean = forwarded_host.split(",")[0].strip()
                if forwarded_host_clean and not any(c in forwarded_host_clean for c in " /\\?#@"):
                    trusted_origins.add(f"{forwarded_proto}://{forwarded_host_clean}".rstrip("/"))

        if origin:
            clean_origin = origin.rstrip("/")
            pages_allowed = bool(getattr(config, "cors_allow_pages_dev", is_dev))
            is_tunnel_origin = bool(re.match(r"^https?://[a-zA-Z0-9-]+\.trycloudflare\.com$", clean_origin, re.IGNORECASE)) if (is_dev or pages_allowed) else False
            is_pages_origin = bool(re.match(r"^https?://([a-zA-Z0-9-]+\.)*(pages\.dev|hf\.space)$", clean_origin, re.IGNORECASE)) if pages_allowed else False
            explicit_regex = getattr(config, "cors_origin_regex", None)
            is_matched_regex = False
            if explicit_regex:
                try:
                    is_matched_regex = bool(re.match(explicit_regex, clean_origin, re.IGNORECASE))
                except Exception:
                    pass
            elif is_dev and cors_regex:
                try:
                    is_matched_regex = bool(re.match(cors_regex, clean_origin, re.IGNORECASE))
                except Exception:
                    pass
            if clean_origin not in trusted_origins and not (is_dev and _is_private_dev_origin(clean_origin)) and not is_tunnel_origin and not is_pages_origin and not is_matched_regex:
                logger.warning(f"Blocked state-changing request from untrusted origin: {clean_origin}")
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Untrusted request origin / CSRF verification failed."}
                )
        elif has_session_cookie:
            logger.warning("Blocked state-changing request with session cookie but missing Origin/Referer")
            return JSONResponse(
                status_code=403,
                content={"detail": "Origin or Referer header required for cookie-authenticated state-changing requests."}
            )

    response = await call_next(request)
    is_dev_runtime = getattr(config, "app_env", "development").lower() != "production"
    # Enforce dynamic production CORS check (overrides import-time CORSMiddleware regex if app_env/cors_allow_pages_dev is restricted)
    req_origin = request.headers.get("origin")
    if req_origin and not is_dev_runtime:
        clean_req_origin = req_origin.rstrip("/")
        trusted_origins_runtime = set(config.get_cors_origins())
        pages_allowed = bool(getattr(config, "cors_allow_pages_dev", False))
        explicit_regex = getattr(config, "cors_origin_regex", None)
        origin_trusted = (
            clean_req_origin in trusted_origins_runtime
            or (pages_allowed and bool(re.match(r"^https?://([a-zA-Z0-9-]+\.)*(pages\.dev|hf\.space|trycloudflare\.com)$", clean_req_origin, re.IGNORECASE)))
            or (bool(explicit_regex) and bool(re.match(explicit_regex, clean_req_origin, re.IGNORECASE)))
        )
        if not origin_trusted:
            if "access-control-allow-origin" in response.headers:
                del response.headers["access-control-allow-origin"]
            if "access-control-allow-credentials" in response.headers:
                del response.headers["access-control-allow-credentials"]

    new_guest_cookie = getattr(request.state, "new_guest_cookie", None)
    if new_guest_cookie:
        is_https = _is_request_https(request)
        cookie_secure = getattr(config, "auth_cookie_secure", not is_dev_runtime) or is_https
        cookie_samesite = getattr(config, "auth_cookie_samesite", "lax")
        if cookie_samesite == "none" and not cookie_secure:
            cookie_samesite = "lax"
        response.set_cookie(
            key="suchnasetu_guest_id",
            value=new_guest_cookie,
            httponly=True,
            secure=cookie_secure,
            samesite=cookie_samesite,
            max_age=30 * 24 * 3600,
            path="/",
        )

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=()"
    if getattr(config, "auth_cookie_secure", False) or request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response



# Include Authentication Routes

app.include_router(auth_router)


def require_operator_in_production(
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
) -> Dict[str, Any]:
    """Requires authenticated admin/operator in production; preserves local dev/test workflows."""
    is_prod = getattr(config, "app_env", "development").lower() == "production"
    if is_prod:
        if current_user.get("is_guest", True):
            raise HTTPException(
                status_code=401,
                detail="Authentication required for provider or model operations in production.",
            )
        admin_emails = getattr(config, "admin_emails", set()) or set()
        if admin_emails and not current_user.get("is_admin", False):
            raise HTTPException(
                status_code=403,
                detail="Operator/admin authorization required for global provider or model operations.",
            )
    return current_user


_EXTERNAL_AI_PROVIDERS = frozenset(("openrouter", "gemini", "huggingface"))


def _require_external_ai_consent(provider: Optional[str], consent: bool) -> None:
    """Fail closed (403) if an external AI provider would be called without explicit consent."""
    from notice2action.llm.provider_guard import assert_external_ai_consent

    effective_provider = (provider or config.llm_provider or "ollama").lower().strip()
    consent_required = os.getenv("ALLOW_EXTERNAL_AI_CONSENT_REQUIRED", "false").lower() in ("true", "1", "yes")
    try:
        assert_external_ai_consent(effective_provider, consent, consent_required=consent_required)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


def _assert_owner(owner_id: Optional[str], current_user: Dict[str, Any], resource_name: str = "resource") -> None:
    """Enforces strict resource ownership; unowned/ambiguous legacy records are denied by default unless admin."""
    if current_user.get("is_admin", False):
        return
    if not owner_id or owner_id != current_user.get("id"):
        raise HTTPException(
            status_code=403,
            detail=f"You do not have permission to access this {resource_name}.",
        )


def _get_owned_session(session_id: Optional[str], current_user: Dict[str, Any]) -> Optional[SessionState]:
    """Fetches a session and enforces ownership if it has an owner_id."""
    if not session_id:
        return None
    sess = session_store.get_session(session_id)
    if sess:
        owner_id = sess.metadata.get("owner_id") if getattr(sess, "metadata", None) else None
        _assert_owner(owner_id, current_user, "session")
    return sess





# ---------------------------------------------------------

# Thread-Safe Analysis Cache & Configuration Locks

# ---------------------------------------------------------

_ANALYSIS_CACHE: Dict[str, StructuredNotice] = {}

_MAX_CACHE_ENTRIES = 64

_CACHE_LOCK = threading.Lock()

_PROVIDER_LOCK = threading.Lock()

_IN_FLIGHT_ANALYSES: Dict[str, Any] = {}

_IN_FLIGHT_LOCK = threading.Lock()





# ---------------------------------------------------------

# Centralized Error Handlers

# ---------------------------------------------------------



_ACTIVE_ANALYSIS_COUNTER = 0

_ACTIVE_COUNTER_LOCK = threading.Lock()





@app.exception_handler(LLMTimeoutError)

async def llm_timeout_handler(request: Request, exc: LLMTimeoutError):

    return JSONResponse(

        status_code=504,

        content={"detail": str(exc), "error_type": "model_timeout", "category": "model"},

    )





@app.exception_handler(LLMConfigError)

async def llm_config_error_handler(request: Request, exc: LLMConfigError):

    return JSONResponse(

        status_code=400,

        content={"detail": str(exc), "error_type": "model_config", "category": "model"},

    )





@app.exception_handler(LLMAuthError)

async def llm_auth_error_handler(request: Request, exc: LLMAuthError):

    return JSONResponse(

        status_code=401,

        content={"detail": str(exc), "error_type": "model_auth", "category": "model"},

    )





@app.exception_handler(LLMRateLimitError)

async def llm_rate_limit_handler(request: Request, exc: LLMRateLimitError):

    return JSONResponse(

        status_code=429,

        content={"detail": str(exc), "error_type": "model_rate_limit", "category": "model"},

    )





@app.exception_handler(LLMConnectionError)

async def llm_connection_handler(request: Request, exc: LLMConnectionError):

    return JSONResponse(

        status_code=503,

        content={"detail": str(exc), "error_type": "model_offline", "category": "model"},

    )





@app.exception_handler(LLMModelError)

async def llm_model_error_handler(request: Request, exc: LLMModelError):

    return JSONResponse(

        status_code=503,

        content={"detail": str(exc), "error_type": "model_missing", "category": "model"},

    )











# ---------------------------------------------------------

# Request / Response Models

# ---------------------------------------------------------



class IngestTextRequest(BaseModel):

    text: str = Field(..., max_length=100_000, description="Raw text of the notice")





class IngestTextResponse(BaseModel):

    raw_text: str

    char_count: int

    line_count: int

    security_warning: Optional[str] = None

    fingerprint: str

    document_id: Optional[str] = None





class OCRResponse(BaseModel):

    extracted_text: str

    confidence_score: float

    languages_used: str

    line_count: int

    char_count: int

    is_preprocessed: bool

    engine_used: str = "tesseract"

    is_uncertain: bool = False

    uncertainty_reason: Optional[str] = None

    warning: Optional[str] = None

    error: Optional[str] = None

    fingerprint: str

    raw_ocr_text: Optional[str] = None

    document_quality_score: Optional[float] = None

    deskew_angle: Optional[float] = None

    orientation_applied: Optional[int] = None

    uncertain_spans: Optional[List[Dict[str, Any]]] = None
    critical_fields: Optional[Dict[str, Any]] = None
    field_accuracy_score: Optional[float] = None
    word_boxes: Optional[List[Dict[str, Any]]] = None
    image_dimensions: Optional[List[int]] = None
    document_id: Optional[str] = None
    detected_language: Optional[str] = None
    language_confidence: Optional[float] = None
    is_mixed_language: Optional[bool] = None





class AnalyzeRequest(BaseModel):

    notice_text: str = Field(..., description="Notice text to analyze")

    source_language: Optional[str] = Field(default=None, description="Source document language (or None for auto-detect)")

    target_language: str = Field(default="en", description="Target language code: en, hi, bn, ta, te, mr, gu, pa, kn, ur")

    output_language: Optional[str] = Field(default=None, description="Alias for target_language")

    reading_level: str = Field(default="standard", description="'simple', 'standard', 'detailed'")

    session_id: Optional[str] = Field(default=None, description="Optional persistent session ID")

    provider: Optional[str] = Field(default=None, description="Optional LLM provider override")

    document_id: Optional[str] = Field(default=None, description="Optional persistent document ID")

    external_ai_consent: bool = Field(
        default=False,
        description="Explicit consent required before sending notice text to an external AI provider.",
    )





class AnalyzeResponse(BaseModel):

    session_id: str

    document_id: Optional[str] = None

    source_language: str = "en"

    detected_language: str = "en"

    language_confidence: float = 1.0

    is_mixed_language: bool = False

    structured_notice: StructuredNotice

    six_core_fields: SixCoreFields

    summary_en: PlainLanguageSummary

    summary_hi: PlainLanguageSummary

    checklist_en: ActionChecklist

    checklist_hi: ActionChecklist

    target_language: str = "en"

    localized_summary: Optional[PlainLanguageSummary] = None

    localized_checklist: Optional[ActionChecklist] = None

    fingerprint: str

    duration_seconds: float





class ConfirmFactRequest(BaseModel):

    field_name: str = Field(..., description="Fact attribute being confirmed (e.g. 'deadline', 'notice_date')")

    confirmed_value: str = Field(..., description="User confirmed or corrected value")

    structured_notice: StructuredNotice = Field(..., description="Active structured notice")

    reading_level: str = Field(default="standard", description="'simple', 'standard', 'detailed'")

    target_language: str = Field(default="en", description="Target language code")

    session_id: Optional[str] = Field(default=None, description="Optional session ID")

    external_ai_consent: bool = Field(
        default=False,
        description="Explicit user consent to send notice content to an external AI provider.",
    )





class ConfirmFactResponse(BaseModel):

    structured_notice: StructuredNotice

    six_core_fields: SixCoreFields

    summary_en: PlainLanguageSummary

    summary_hi: PlainLanguageSummary

    checklist_en: ActionChecklist

    checklist_hi: ActionChecklist

    target_language: str = "en"

    localized_summary: Optional[PlainLanguageSummary] = None

    localized_checklist: Optional[ActionChecklist] = None





class ReadingLevelRequest(BaseModel):

    structured_notice: StructuredNotice

    reading_level: str = Field(default="standard", description="'simple', 'standard', 'detailed'")

    target_language: str = Field(default="en", description="Target language code: en, hi, bn, ta, te, mr, gu, pa, kn, ur")

    session_id: Optional[str] = Field(default=None, description="Optional active session ID to synchronize cached state")

    external_ai_consent: bool = Field(
        default=False,
        description="Explicit user consent to send notice content to an external AI provider.",
    )





class ReadingLevelResponse(BaseModel):

    summary_en: PlainLanguageSummary

    summary_hi: PlainLanguageSummary

    reading_level: str

    target_language: str = "en"

    localized_summary: Optional[PlainLanguageSummary] = None





class FollowUpRequest(BaseModel):

    question: str = Field(..., description="User's query")

    notice_text: str = Field(..., description="Active ground-truth notice text")

    session_id: Optional[str] = Field(default=None, description="Session ID for context isolation")

    target_language: str = Field(default="en", description="Target language code: en, hi, bn, ta, te, mr, gu, pa, kn, ur")

    external_ai_consent: bool = Field(
        default=False,
        description="Explicit user consent to send notice content to an external AI provider.",
    )





class SelectProviderRequest(BaseModel):

    provider: str = Field(..., description="Provider name: 'ollama', 'openrouter', 'gemini', 'huggingface'")





class EvidenceSearchRequest(BaseModel):

    query: str = Field(..., description="Search query")

    notice_text: str = Field(..., description="Raw text of the active notice")

    max_results: int = Field(default=5, description="Max citations to return")





class ExportMarkdownRequest(BaseModel):

    structured_notice: StructuredNotice

    summary: Optional[PlainLanguageSummary] = None

    checklist: Optional[ActionChecklist] = None





class ExportIcsRequest(BaseModel):

    checklist: ActionChecklist

    title: str = "Notice Action Plan"





class TTSRequest(BaseModel):

    text: str = Field(..., description="Text to read aloud")

    lang: str = Field(default="en", description="'en' or 'hi'")

    allow_cloud: bool = Field(default=False, description="Set True to allow external Google TTS network requests")





class DetectRelationshipRequest(BaseModel):

    source_session_id: Optional[str] = None

    target_session_id: Optional[str] = None

    source_text: Optional[str] = None

    target_text: Optional[str] = None





class ExtractCriteriaRequest(BaseModel):

    session_id: Optional[str] = None

    notice_text: Optional[str] = None

    target_language: str = "en"

    output_language: Optional[str] = None

    external_ai_consent: bool = Field(
        default=False,
        description="Explicit user consent to send notice content to an external AI provider.",
    )





# ---------------------------------------------------------

# Health & Diagnostic Routes

# ---------------------------------------------------------



@app.get("/health")
@app.get("/healthz")
def root_health_check() -> Dict[str, Any]:
    """Lightweight 200 OK health check for cloud container orchestrators and Render."""
    return {"status": "ok", "app": "SuchnaSetu AI", "version": "2.0.0"}


@app.get("/api/health")
def get_health() -> Dict[str, Any]:
    """Runs preflight diagnostics and returns system health status."""
    report = run_preflight_diagnostics()

    ollama_item = next((i for i in report.items if i.name == "Ollama Server"), None)
    tesseract_item = next((i for i in report.items if "Tesseract" in i.name), None)
    model_item = next(
        (i for i in report.items if "LLM Model" in i.name or "API Key" in i.name or "Token" in i.name),
        None,
    )

    db_item = next((i for i in report.items if i.name == "SQLite Database"), None)
    ollama_connected = (ollama_item.status == "ok") if ollama_item else False
    tesseract_available = (tesseract_item.status == "ok") if tesseract_item else False
    database_ready = (db_item.status == "ok") if db_item else False
    model_ready = (model_item.status == "ok") if model_item else False

    return {
        "overall_status": report.overall_status,
        "database_ready": database_ready,
        "active_provider": config.llm_provider,
        "model_name": config.ollama_model if config.llm_provider == "ollama" else getattr(config, f"{config.llm_provider}_model", "unknown"),
        "is_ready_for_inference": report.is_ready_for_inference(),
        "ollama_connected": ollama_connected,
        "tesseract_available": tesseract_available,
        "model_ready": model_ready,
        "items": [
            {
                "name": item.name,
                "status": item.status,
                "details": item.details,
                "remedy": item.remedy,
            }
            for item in report.items
        ],
    }





# ---------------------------------------------------------

# LLM Provider Management Routes

# ---------------------------------------------------------



@app.get("/api/providers")

def get_providers() -> List[Dict[str, Any]]:

    """Returns configuration and credential status for all supported LLM providers."""

    return get_all_provider_statuses()





@app.post("/api/providers/select")

def select_provider(
    payload: SelectProviderRequest,
    current_user: Dict[str, Any] = Depends(require_operator_in_production),
) -> Dict[str, Any]:

    """Selects the active LLM provider for subsequent inference operations (thread-safe)."""

    prov = payload.provider.lower().strip()

    valid = ["ollama", "openrouter", "gemini", "huggingface"]

    if prov not in valid:

        raise HTTPException(

            status_code=400,

            detail=f"Invalid provider '{prov}'. Valid providers: {', '.join(valid)}"

        )



    with _PROVIDER_LOCK:

        config.llm_provider = prov



    client = get_llm_client(prov)

    health = client.check_health()

    return {

        "active_provider": prov,

        "status": health,

    }





# ---------------------------------------------------------

# Local Model Lifecycle Management (Ollama)

# ---------------------------------------------------------



@app.get("/api/models/status")
def get_models_status() -> Dict[str, Any]:
    """Retrieves real-time RAM/VRAM resource allocation and loaded model info."""
    if config.llm_provider != "ollama":
        cloud_model = getattr(config, f"{config.llm_provider}_model", "unknown")
        return {
            "provider": config.llm_provider,
            "target_model": cloud_model,
            "loaded_models_count": 1,
            "loaded_models": [{"name": cloud_model, "size": "hosted", "details": "cloud"}],
            "is_cloud": True,
        }
    client = get_llm_client("ollama")
    loaded = client.get_loaded_models() if hasattr(client, "get_loaded_models") else []
    return {
        "provider": "ollama",
        "target_model": config.ollama_model,
        "loaded_models_count": len(loaded),
        "loaded_models": loaded,
        "is_cloud": False,
    }





@app.post("/api/models/warmup")
def warmup_model_endpoint(
    current_user: Dict[str, Any] = Depends(require_operator_in_production),
) -> Dict[str, Any]:
    """Preloads model weights into RAM/VRAM to eliminate cold-start delay during demos."""
    if config.llm_provider != "ollama":
        return {"success": True, "message": f"Provider '{config.llm_provider}' is cloud-hosted; local VRAM warmup is not required."}
    client = get_llm_client("ollama")
    if hasattr(client, "warmup"):
        return client.warmup()
    return {"success": False, "message": "Provider does not support local warmup."}





@app.post("/api/models/unload")
def unload_model_endpoint(
    current_user: Dict[str, Any] = Depends(require_operator_in_production),
) -> Dict[str, Any]:
    """Unloads model weights from RAM/VRAM to immediately free system memory."""
    if config.llm_provider != "ollama":
        return {"success": True, "status": "skipped", "message": f"Provider '{config.llm_provider}' is cloud-hosted; local VRAM unload is not required."}
    client = get_llm_client("ollama")
    if hasattr(client, "unload_model"):
        res = client.unload_model()
        if isinstance(res, dict):
            return res
        return {
            "success": bool(res),
            "unloaded": bool(res),
            "model": getattr(client, "model", config.ollama_model),
            "message": "Model unloaded from memory." if res else "Failed to unload model.",
        }
    return {"success": False, "message": "Provider does not support local unload."}





# ---------------------------------------------------------

# Sample Notice Fixtures

# ---------------------------------------------------------



@app.get("/api/samples")

def list_samples() -> List[Dict[str, str]]:

    """Lists available synthetic demo fixtures and sample notices."""

    return [

        {

            "id": "demo_upsc_scholarship.txt",

            "title": "📜 Base Notice: National Merit Scholarship 2026",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_upsc_corrigendum.txt",

            "title": "📑 Corrigendum: Deadline Extension & OBC Quota",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_missing_compliance.txt",

            "title": "📋 Fictional Demo 1: Missing Documents & Compliance",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_outstanding_dues.txt",

            "title": "💰 Fictional Demo 2: Outstanding Dues & Demand",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_response_hearing.txt",

            "title": "⚖️ Fictional Demo 3: Show-Cause & Statutory Hearing",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_scholarship_ambiguous.txt",

            "title": "🎓 Demo A: Scholarship (Ambiguous Deadline)",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_campus_placement.txt",

            "title": "💼 Demo B: Campus Placement (CGPA & NOC)",

            "type": "text",

            "language": "en",

        },

        {

            "id": "demo_municipal_water_advisory.txt",

            "title": "🚰 Demo C: Municipal Water Advisory (Zero-Hallucination)",

            "type": "text",

            "language": "en",

        },

        {

            "id": "synthetic_scholarship_notice.txt",

            "title": "🎯 Competition Demo (TEST-SCH-2026-001)",

            "type": "text",

            "language": "en",

        },

        {

            "id": "sample_scholarship_notice.txt",

            "title": "📄 Scholarship Notice (EN)",

            "type": "text",

            "language": "en",

        },

        {

            "id": "sample_hindi_notice.txt",

            "title": "🇮🇳 Notice (Hindi)",

            "type": "text",

            "language": "hi",

        },

        {

            "id": "synthetic_notice_ocr.png",

            "title": "🖼️ Scanned Notice (OCR Demo)",

            "type": "image",

            "language": "en",

        },

        {

            "id": "sample_uncertain_notice.txt",

            "title": "⚠️ Tentative Dates Notice",

            "type": "text",

            "language": "en",

        },

        {

            "id": "sample_missing_fields_notice.txt",

            "title": "❓ Missing Fields Notice",

            "type": "text",

            "language": "en",

        },

    ]





@app.get("/api/samples/{filename}")

def get_sample_content(filename: str):

    """Retrieves content of a synthetic demo notice fixture."""

    clean_name = Path(filename).name

    p = config.synthetic_fixtures_dir / clean_name

    if not p.is_file():

        raise HTTPException(status_code=404, detail=f"Sample fixture '{clean_name}' not found.")



    if clean_name.endswith(".png") or clean_name.endswith(".jpg"):

        return Response(content=p.read_bytes(), media_type="image/png")



    text = p.read_text(encoding="utf-8")

    fp = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

    return {

        "filename": clean_name,

        "content": text,

        "fingerprint": fp,

    }





# ---------------------------------------------------------

# Ingestion & OCR Endpoints

# ---------------------------------------------------------



@app.post("/api/ingest/text", response_model=IngestTextResponse)

def ingest_text_endpoint(
    payload: IngestTextRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Sanitizes text and calculates its fingerprint."""

    if not payload.text or not payload.text.strip():

        raise HTTPException(status_code=422, detail="Notice text cannot be empty.")



    res = ingest_pasted_text(payload.text)

    if res.error:

        raise HTTPException(status_code=400, detail=res.error)



    raw_text = res.raw_text or ""

    fp = hashlib.sha256(raw_text.strip().encode("utf-8")).hexdigest()

    line_count = len(raw_text.splitlines()) if raw_text else 0



    # Index into EvidenceService

    evidence_service.index_notice(raw_text, owner_id=current_user.get("id"))



    # Detect language and save to SQLite

    det = detect_document_language(raw_text)

    db_doc = get_db().save_document(

        raw_text=raw_text,

        filename="pasted_notice.txt",

        source_language=det.detected_language,

        detected_language=det.detected_language,

        language_confidence=det.confidence,

        is_mixed_language=det.is_mixed,

        owner_id=current_user.get("id"),

    )



    return IngestTextResponse(

        raw_text=raw_text,

        char_count=len(raw_text),

        line_count=line_count,

        security_warning=res.security_warning,

        fingerprint=fp,

        document_id=db_doc.id,

    )





@app.post("/api/ingest/upload")

async def ingest_upload_endpoint(
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Uploads and validates a document (text or image)."""
    ingest_t0 = time.perf_counter()

    max_bytes = config.max_upload_size_mb * 1024 * 1024

    if file.size and file.size > max_bytes:

        raise HTTPException(

            status_code=413,

            detail=f"File size exceeds maximum allowed limit of {config.max_upload_size_mb} MB."

        )

    file_bytes = await file.read()

    if len(file_bytes) > max_bytes:

        raise HTTPException(

            status_code=413,

            detail=f"File size exceeds maximum allowed limit of {config.max_upload_size_mb} MB."

        )

    res = ingest_uploaded_file(file.filename or "uploaded_notice", file_bytes)



    if res.error:

        raise HTTPException(status_code=400, detail=res.error)



    if res.source_type in ["text", "pdf", "docx"]:

        raw_text = res.raw_text or ""

        fp = hashlib.sha256(raw_text.strip().encode("utf-8")).hexdigest()

        evidence_service.index_notice(raw_text, owner_id=current_user.get("id"))

        det = detect_document_language(raw_text)

        mime_map = {

            "pdf": "application/pdf",

            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",

            "text": "text/plain",

        }

        detected_mime = mime_map.get(res.source_type, f"application/{res.source_type}")

        doc_mime = file.content_type if (file.content_type and file.content_type != "application/octet-stream") else detected_mime



        db_doc = get_db().save_document(

            raw_text=raw_text,

            filename=res.filename or "uploaded_notice",

            content_bytes=file_bytes,

            mime_type=doc_mime,

            source_language=det.detected_language,

            detected_language=det.detected_language,

            language_confidence=det.confidence,

            is_mixed_language=det.is_mixed,

            owner_id=current_user.get("id"),

        )

        try:
            arch_path, arch_hash = get_db().archive_test_file(
                file_bytes,
                res.filename or "uploaded_notice",
                language=det.detected_language,
                batch="ui_manual",
            )
            get_db().upsert_ocr_test_record(
                document_id=db_doc.id,
                original_filename=res.filename or "uploaded_notice",
                archive_path=arch_path,
                file_hash=arch_hash,
                file_size_bytes=len(file_bytes),
                mime_type=doc_mime,
                selected_language="auto",
                detected_language=det.detected_language,
                language_confidence=det.confidence,
                ocr_engine="pypdf+tesseract" if res.source_type == "pdf" else res.source_type,
                processing_time_ms=round((time.perf_counter() - ingest_t0) * 1000.0, 2),
                status="ingested",
                error_message=res.security_warning,
                testing_batch="ui_manual",
                owner_id=current_user.get("id"),
                evaluation_result={
                    "char_count": len(raw_text),
                    "line_count": len(raw_text.splitlines()),
                    "source_type": res.source_type,
                },
            )
        except Exception as arch_err:
            logger.warning(f"Failed to archive uploaded document: {arch_err}")

        return {

            "document_id": db_doc.id,

            "source_type": res.source_type,

            "filename": res.filename,

            "raw_text": raw_text,

            "char_count": len(raw_text),

            "line_count": len(raw_text.splitlines()),

            "security_warning": res.security_warning,

            "fingerprint": fp,

            "detected_language": det.detected_language,

            "language_name": det.language_name,

            "native_name": det.native_name,

            "language_confidence": det.confidence,

            "is_mixed_language": det.is_mixed,

            "script_distribution": det.script_distribution,

        }

    else:
        # Image upload: perform fast pre-OCR language detection
        det = None
        suggested_ocr = "eng"
        try:
            from notice2action.language_detection import detect_image_language, get_ocr_language_for_detection
            if res.image:
                det = detect_image_language(res.image)
            else:
                img = Image.open(io.BytesIO(file_bytes)).convert("RGB")
                det = detect_image_language(img)
            suggested_ocr = get_ocr_language_for_detection(det)
        except Exception:
            pass

        doc_lang = det.detected_language if det else "en"
        doc_conf = det.confidence if det else 1.0
        doc_mixed = det.is_mixed if det else False

        db_doc = get_db().save_document(
            raw_text="",
            filename=res.filename or "uploaded_image",
            content_bytes=file_bytes,
            mime_type=file.content_type or "image/png",
            source_language=doc_lang,
            detected_language=doc_lang,
            language_confidence=doc_conf,
            is_mixed_language=doc_mixed,
            owner_id=current_user.get("id"),
        )

        try:
            arch_path, arch_hash = get_db().archive_test_file(
                file_bytes,
                res.filename or "uploaded_image",
                language=doc_lang,
                batch="ui_manual",
            )
            get_db().upsert_ocr_test_record(
                document_id=db_doc.id,
                original_filename=res.filename or "uploaded_image",
                archive_path=arch_path,
                file_hash=arch_hash,
                file_size_bytes=len(file_bytes),
                mime_type=file.content_type or "image/png",
                selected_language="auto",
                detected_language=doc_lang,
                language_confidence=doc_conf,
                ocr_engine="image_upload",
                processing_time_ms=round((time.perf_counter() - ingest_t0) * 1000.0, 2),
                status="ingested",
                testing_batch="ui_manual",
            )
        except Exception as arch_err:
            logger.warning(f"Failed to archive uploaded image: {arch_err}")

        return {
            "document_id": db_doc.id,
            "source_type": "image",
            "filename": res.filename,
            "size_bytes": len(file_bytes),
            "content_type": file.content_type,
            "security_warning": None,
            "detected_language": doc_lang,
            "language_name": det.language_name if det else "English",
            "native_name": det.native_name if det else "English",
            "language_confidence": doc_conf,
            "is_mixed_language": doc_mixed,
            "suggested_ocr_lang": suggested_ocr,
        }





@app.post("/api/ocr", response_model=OCRResponse)
async def ocr_endpoint(
    file: UploadFile = File(...),
    target_lang: str = Form("auto"),
    enhance_contrast: bool = Form(True),
    engine: Optional[str] = Form(None),
    document_id: Optional[str] = Form(None),
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Executes OCR on an uploaded image with automatic language detection and persistence."""
    client_ip = current_user.get("client_ip") or "unknown"
    is_authenticated = not bool(current_user.get("is_guest", True))
    guest_uid = current_user.get("id") if (not is_authenticated and current_user.get("has_guest_cookie")) else None
    allowed, remaining = auth_service.check_ocr_rate_limit(client_ip, is_authenticated=is_authenticated, guest_id=guest_uid)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="OCR request rate limit exceeded. Please wait a moment before extracting another document.",
        )

    max_bytes = config.max_upload_size_mb * 1024 * 1024
    if file.size and file.size > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File size exceeds maximum allowed limit of {config.max_upload_size_mb} MB.",
        )

    content = await file.read()
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File size exceeds maximum allowed limit of {config.max_upload_size_mb} MB.",
        )

    if len(content) == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty (0 bytes).")

    try:
        safe_name, file_type = validate_uploaded_file(file.filename or "image.png", content)
        if file_type != "image":
            raise HTTPException(
                status_code=400,
                detail=f"Uploaded file for OCR must be an image format (PNG, JPG, WEBP, TIFF). Detected: {file_type}",
            )
        img = Image.open(io.BytesIO(content)).convert("RGB")
    except HTTPException:
        raise
    except SecurityValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid image file: {e}")

    # Resolve target language: automatic detection if 'auto' or manual override
    clean_target = (target_lang or "auto").strip().lower()
    if clean_target in ("auto", "detect", ""):
        lang_code = "auto"
    else:
        lang_code = clean_target

    # Run blocking OCR extraction in threadpool
    ocr_t0 = time.perf_counter()
    ocr_res = await asyncio.to_thread(
        extract_text_from_image,
        img,
        target_lang=lang_code,
        apply_preprocessing=enhance_contrast,
        engine_name=engine,
    )

    # Persist document or update existing document
    if document_id:
        _assert_owner(get_db().get_document_owner(document_id), current_user, "document")
        resolved_doc_id = document_id
        get_db().update_document_text(resolved_doc_id, ocr_res.extracted_text)
    else:
        db_doc = get_db().save_document(
            raw_text=ocr_res.extracted_text,
            filename=file.filename or "ocr_notice",
            content_bytes=content,
            mime_type=file.content_type or "image/png",
            source_language=ocr_res.detected_language or "en",
            detected_language=ocr_res.detected_language or "en",
            language_confidence=ocr_res.language_confidence or 1.0,
            is_mixed_language=ocr_res.is_mixed_language or False,
            owner_id=current_user.get("id"),
        )
        resolved_doc_id = db_doc.id

    # Persist human review items into SQLite
    if ocr_res.uncertain_spans:
        try:
            get_db().save_human_review_items(resolved_doc_id, ocr_res.uncertain_spans)
        except Exception as e:
            logger.warning(f"Failed to persist human review items: {e}")

    try:
        arch_path, arch_hash = get_db().archive_test_file(
            content,
            file.filename or "ocr_notice.png",
            language=ocr_res.detected_language or clean_target or "en",
            batch="ui_manual",
        )
        get_db().upsert_ocr_test_record(
            document_id=resolved_doc_id,
            original_filename=file.filename or "ocr_notice.png",
            archive_path=arch_path,
            file_hash=arch_hash,
            file_size_bytes=len(content),
            mime_type=file.content_type or "image/png",
            selected_language=clean_target,
            detected_language=ocr_res.detected_language or "en",
            language_confidence=ocr_res.language_confidence or 1.0,
            ocr_engine=ocr_res.engine_used,
            processing_time_ms=round((time.perf_counter() - ocr_t0) * 1000.0, 2),
            status="ocr_failed" if ocr_res.error else "ocr_completed",
            error_message=ocr_res.error or ocr_res.warning,
            testing_batch="ui_manual",
            owner_id=current_user.get("id"),
            evaluation_result={
                "char_count": ocr_res.char_count,
                "line_count": ocr_res.line_count,
                "confidence_score": ocr_res.confidence_score,
                "document_quality_score": ocr_res.document_quality_score,
            },
        )
    except Exception as arch_err:
        logger.warning(f"Failed to archive OCR test record: {arch_err}")

    fp = hashlib.sha256(ocr_res.extracted_text.strip().encode("utf-8")).hexdigest() if ocr_res.extracted_text else ""
    if ocr_res.extracted_text:
        evidence_service.index_notice(ocr_res.extracted_text, owner_id=current_user.get("id"))

    return OCRResponse(
        extracted_text=ocr_res.extracted_text,
        confidence_score=ocr_res.confidence_score,
        languages_used=ocr_res.languages_used,
        line_count=ocr_res.line_count,
        char_count=ocr_res.char_count,
        is_preprocessed=ocr_res.is_preprocessed,
        engine_used=ocr_res.engine_used,
        is_uncertain=ocr_res.is_uncertain,
        uncertainty_reason=ocr_res.uncertainty_reason,
        warning=ocr_res.warning,
        error=ocr_res.error,
        fingerprint=fp,
        raw_ocr_text=ocr_res.raw_ocr_text,
        document_quality_score=ocr_res.document_quality_score,
        deskew_angle=ocr_res.deskew_angle,
        orientation_applied=ocr_res.orientation_applied,
        uncertain_spans=ocr_res.uncertain_spans,
        critical_fields=ocr_res.critical_fields,
        field_accuracy_score=ocr_res.field_accuracy_score,
        word_boxes=ocr_res.word_boxes,
        image_dimensions=ocr_res.image_dimensions,
        document_id=resolved_doc_id,
        detected_language=ocr_res.detected_language,
        language_confidence=ocr_res.language_confidence,
        is_mixed_language=ocr_res.is_mixed_language,
    )


# ---------------------------------------------------------
# Async OCR Job Processing (Phase A Staging)
# ---------------------------------------------------------

_OCR_JOBS: Dict[str, Dict[str, Any]] = {}
_OCR_JOBS_LOCK = threading.Lock()
_MAX_OCR_JOBS = 128
_OCR_JOB_TTL_SECONDS = max(60, int(os.getenv("OCR_JOB_TTL_SECONDS", "900")))
_OCR_MAX_CONCURRENT = max(1, int(os.getenv("OCR_MAX_CONCURRENT_JOBS", "2")))
_OCR_MAX_JOBS_PER_OWNER = max(1, int(os.getenv("OCR_MAX_JOBS_PER_OWNER", "4")))
_OCR_JOB_SEMAPHORE = threading.BoundedSemaphore(_OCR_MAX_CONCURRENT)


def _get_durable_ocr_queue():
    """Returns a DurableOCRJobQueue bound to the active DatabaseManager instance."""
    from notice2action.storage.db import get_db
    from notice2action.storage.durable_state import DurableOCRJobQueue

    db_inst = get_db()
    queue = getattr(db_inst, "_durable_ocr_queue", None)
    if queue is None:
        queue = DurableOCRJobQueue(db_inst, ttl_seconds=_OCR_JOB_TTL_SECONDS)
        setattr(db_inst, "_durable_ocr_queue", queue)
    return queue


def _serialize_durable_ocr_job(job: Any) -> Dict[str, Any]:
    """Maps DurableOCRJob status/fields to the public /api/ocr/jobs/{job_id} contract."""
    status_map = {
        "completed": "done",
        "retrying": "pending",
    }
    public_status = status_map.get(job.status, job.status)
    return {
        "job_id": job.id,
        "filename": job.filename,
        "status": public_status,
        "created_at": job.created_at,
        "completed_at": job.completed_at,
        "result": job.result,
        "error": job.error_message,
    }


def _prune_ocr_jobs_locked(now: Optional[float] = None) -> None:
    """Removes expired completed jobs without ever evicting active pending/processing jobs."""
    current = now if now is not None else time.time()
    expired_keys = [
        k for k, v in _OCR_JOBS.items()
        if v.get("status") in ("done", "failed")
        and (current - float(v.get("completed_at") or v.get("created_at") or 0)) >= _OCR_JOB_TTL_SECONDS
    ]
    for k in expired_keys:
        _OCR_JOBS.pop(k, None)

    if len(_OCR_JOBS) >= _MAX_OCR_JOBS:
        finished = [k for k, v in _OCR_JOBS.items() if v.get("status") in ("done", "failed")]
        if finished:
            oldest_key = min(finished, key=lambda k: _OCR_JOBS[k].get("completed_at") or _OCR_JOBS[k].get("created_at") or 0)
            _OCR_JOBS.pop(oldest_key, None)


@app.post("/api/ocr/jobs", status_code=202)
async def submit_ocr_job_endpoint(
    file: UploadFile = File(...),
    target_lang: str = Form("auto"),
    enhance_contrast: bool = Form(True),
    engine: Optional[str] = Form(None),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Validates an image upload and queues bounded asynchronous OCR extraction (returns 202 + job_id)."""
    client_ip = current_user.get("client_ip") or "unknown"
    is_guest = bool(current_user.get("is_guest"))
    if is_guest:
        guest_rate_id = current_user.get("id") if current_user.get("has_guest_cookie") else None
        allowed, _ = auth_service.consume_guest_quota(client_ip, guest_id=guest_rate_id)
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Guest OCR quota exceeded. Please sign in or try again shortly.",
            )

    max_bytes = config.max_upload_size_mb * 1024 * 1024
    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty (0 bytes).")
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File size exceeds maximum allowed limit of {config.max_upload_size_mb} MB.",
        )
    try:
        safe_name, file_type = validate_uploaded_file(file.filename or "image.png", content)
        if file_type != "image":
            raise HTTPException(
                status_code=400,
                detail=f"Uploaded file for OCR must be an image format. Detected: {file_type}",
            )
    except HTTPException:
        raise
    except SecurityValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    owner_id = current_user.get("id") or "anonymous"
    clean_target = (target_lang or "auto").strip().lower()
    now = time.time()
    ocr_queue = _get_durable_ocr_queue()
    ocr_queue.cleanup_expired_jobs(now=now)

    with _OCR_JOBS_LOCK:
        _prune_ocr_jobs_locked(now)
        active_for_owner = sum(
            1 for v in _OCR_JOBS.values()
            if v.get("owner_id") == owner_id and v.get("status") in ("pending", "processing")
        )
        if active_for_owner >= _OCR_MAX_JOBS_PER_OWNER:
            raise HTTPException(
                status_code=429,
                detail=f"Too many active OCR jobs ({_OCR_MAX_JOBS_PER_OWNER} max per user). Wait for a job to finish.",
            )
        if len(_OCR_JOBS) >= _MAX_OCR_JOBS:
            raise HTTPException(
                status_code=503,
                detail="OCR job queue is temporarily full. Please retry shortly.",
            )

    durable_job = ocr_queue.enqueue(
        owner_id=owner_id,
        filename=safe_name,
        target_lang=clean_target,
        enhance_contrast=enhance_contrast,
        engine=engine,
        idempotency_key=idempotency_key,
    )
    job_id = durable_job.id

    if durable_job.status in ("completed", "failed"):
        return {
            "job_id": job_id,
            "status": "done" if durable_job.status == "completed" else "failed",
            "poll_url": f"/api/ocr/jobs/{job_id}",
        }

    with _OCR_JOBS_LOCK:
        if job_id in _OCR_JOBS:
            return {
                "job_id": job_id,
                "status": _OCR_JOBS[job_id].get("status", "pending"),
                "poll_url": f"/api/ocr/jobs/{job_id}",
            }
        _OCR_JOBS[job_id] = {
            "job_id": job_id,
            "owner_id": owner_id,
            "filename": safe_name,
            "status": "pending",
            "created_at": durable_job.created_at or now,
            "completed_at": None,
            "result": None,
            "error": None,
        }

    def _run_job() -> None:
        with _OCR_JOB_SEMAPHORE:
            with _OCR_JOBS_LOCK:
                if job_id in _OCR_JOBS:
                    _OCR_JOBS[job_id]["status"] = "processing"
            try:
                from notice2action.storage.db import get_db
                db_inst = get_db()
                conn = db_inst.get_connection()
                now_ts = time.time()
                with conn:
                    conn.execute(
                        "UPDATE ocr_jobs SET status = 'processing', worker_id = ?, updated_at = ?, started_at = ? "
                        "WHERE id = ? AND status IN ('pending', 'retrying')",
                        (f"api-thread-{threading.get_ident()}", now_ts, now_ts, job_id),
                    )
            except Exception as exc:
                logger.debug("Durable OCR job %s processing update warning: %s", job_id, exc)

            try:
                img = Image.open(io.BytesIO(content)).convert("RGB")
                ocr_res = extract_text_from_image(
                    img,
                    target_lang=clean_target,
                    apply_preprocessing=enhance_contrast,
                    engine_name=engine,
                )
                result_payload = {
                    "extracted_text": ocr_res.extracted_text,
                    "confidence_score": ocr_res.confidence_score,
                    "engine_used": ocr_res.engine_used,
                    "detected_language": ocr_res.detected_language,
                    "line_count": ocr_res.line_count,
                    "char_count": ocr_res.char_count,
                    "is_uncertain": ocr_res.is_uncertain,
                    "uncertain_spans": ocr_res.uncertain_spans,
                }
                if ocr_res.error:
                    ocr_queue.fail_job(job_id, "OCR processing failed.", retryable=False)
                else:
                    ocr_queue.complete_job(job_id, result_payload)

                with _OCR_JOBS_LOCK:
                    if job_id in _OCR_JOBS:
                        _OCR_JOBS[job_id]["status"] = "failed" if ocr_res.error else "done"
                        _OCR_JOBS[job_id]["completed_at"] = time.time()
                        _OCR_JOBS[job_id]["error"] = "OCR processing failed." if ocr_res.error else None
                        _OCR_JOBS[job_id]["result"] = result_payload
            except Exception as exc:
                logger.warning("Async OCR job %s failed: %s", job_id, exc)
                try:
                    ocr_queue.fail_job(job_id, "OCR processing failed unexpectedly.", retryable=False)
                except Exception:
                    pass
                with _OCR_JOBS_LOCK:
                    if job_id in _OCR_JOBS:
                        _OCR_JOBS[job_id]["status"] = "failed"
                        _OCR_JOBS[job_id]["completed_at"] = time.time()
                        _OCR_JOBS[job_id]["error"] = "OCR processing failed unexpectedly."

    threading.Thread(target=_run_job, daemon=True).start()
    return {"job_id": job_id, "status": "pending", "poll_url": f"/api/ocr/jobs/{job_id}"}


@app.get("/api/ocr/jobs/{job_id}")
async def get_ocr_job_status_endpoint(
    job_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Returns status and result for an async OCR job (strictly owner-checked)."""
    with _OCR_JOBS_LOCK:
        _prune_ocr_jobs_locked()
        job = _OCR_JOBS.get(job_id)
        if job:
            job_copy = dict(job)
            _assert_owner(job_copy.get("owner_id"), current_user, "OCR job")
            job_copy.pop("owner_id", None)
            return job_copy

    try:
        durable_job = _get_durable_ocr_queue().get_job_for_owner(job_id, current_user.get("id") or "")
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied to this OCR job.")
    if not durable_job:
        raise HTTPException(status_code=404, detail="OCR job not found.")
    return _serialize_durable_ocr_job(durable_job)


# ---------------------------------------------------------
# Human Review System Endpoints
# ---------------------------------------------------------

@app.get("/api/documents/{document_id}/review-items")
async def get_document_review_items_endpoint(
    document_id: str,
    status: Optional[str] = None,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Fetches persistent human review items and metrics for a document."""
    if not get_db().document_exists(document_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    _assert_owner(get_db().get_document_owner(document_id), current_user, "document")
    res = get_db().get_human_review_items(document_id, status=status)
    return res


@app.post("/api/documents/{document_id}/review-items/apply")
async def apply_document_review_corrections_endpoint(
    document_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Applies all corrected review items to canonical document text, keeping raw OCR text intact."""
    if not get_db().document_exists(document_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    _assert_owner(get_db().get_document_owner(document_id), current_user, "document")
    res = get_db().apply_review_corrections(document_id)
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@app.post("/api/documents/{document_id}/review-items/{item_id}")
async def update_document_review_item_endpoint(
    document_id: str,
    item_id: str,
    payload: Dict[str, Any] = Body(...),
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Updates status ('pending', 'corrected', 'verified', 'ignored') and corrected text."""
    if not get_db().document_exists(document_id):
        raise HTTPException(status_code=404, detail="Document not found.")
    _assert_owner(get_db().get_document_owner(document_id), current_user, "document")
    item_status = payload.get("status", "pending")
    corrected_text = payload.get("corrected_text")
    res = get_db().update_human_review_item(item_id, status=item_status, corrected_text=corrected_text)
    if not res:
        raise HTTPException(status_code=404, detail="Review item not found.")
    return res


@app.post("/api/ocr/detect-language")
async def ocr_detect_language_endpoint(
    file: UploadFile = File(...),
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Fast pre-OCR document language detection from uploaded image."""
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    try:
        from notice2action.language_detection import detect_image_language, get_ocr_language_for_detection
        img = Image.open(io.BytesIO(content)).convert("RGB")
        det = detect_image_language(img)
        suggested_ocr = get_ocr_language_for_detection(det)
        return {
            "detected_language": det.detected_language,
            "language_name": det.language_name,
            "native_name": det.native_name,
            "confidence": det.confidence,
            "is_mixed": det.is_mixed,
            "script": det.script,
            "script_distribution": det.script_distribution,
            "suggested_ocr_lang": suggested_ocr,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Language detection failed: {e}")


@app.get("/api/ocr/languages")
def get_ocr_languages_endpoint():
    """
    Returns full coverage and readiness metadata across all 22 Indian Scheduled Languages
    plus English, detailing installed local models, adapter status, and recognition capabilities.
    """
    from notice2action.coverage_registry import get_all_coverage_items, get_coverage_summary
    from notice2action.ocr import get_available_tesseract_languages

    installed_tess = set(get_available_tesseract_languages())
    items = []
    for item in get_all_coverage_items():
        d = item.to_dict()
        model_stem = item.primary_model.replace(".traineddata", "")
        is_installed = (
            model_stem in installed_tess
            or item.code == "en"
            or (item.script == "Devanagari" and "hin" in installed_tess)
        )
        d["model_installed"] = is_installed
        if is_installed and d["status"] == "adapter_ready_model_needed":
            d["status"] = "supported_installed"
        items.append(d)

    summary = get_coverage_summary()
    return {
        "languages": items,
        "summary": summary,
        "available_tesseract_languages": sorted(list(installed_tess)),
    }





# ---------------------------------------------------------

# Evidence Service & Session Store Endpoints

# ---------------------------------------------------------



@app.post("/api/evidence/search")

def search_evidence_endpoint(payload: EvidenceSearchRequest) -> List[EvidenceCitation]:

    """Retrieves line-level grounded citations for a search query."""

    return evidence_service.search_evidence(

        query=payload.query,

        notice_text=payload.notice_text,

        max_results=payload.max_results,

    )





@app.get("/api/evidence/{fingerprint}")

def get_evidence_endpoint(
    fingerprint: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Retrieves stored evidence index for a notice fingerprint."""

    store = evidence_service.get_evidence_store(fingerprint)

    if not store:

        raise HTTPException(status_code=404, detail="Evidence index not found for fingerprint.")

    _assert_owner(getattr(store, "owner_id", None), current_user, "evidence")

    return store





@app.get("/api/session/{session_id}")

def get_session_endpoint(
    session_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Retrieves stored state for an isolated session."""

    session = session_store.get_session(session_id)

    if not session:

        raise HTTPException(status_code=404, detail="Session not found.")

    owner_id = session.metadata.get("owner_id") if getattr(session, "metadata", None) else None

    _assert_owner(owner_id, current_user, "session")

    return session





# ---------------------------------------------------------

# Analysis & Confirmation Endpoints

# ---------------------------------------------------------



@app.post("/api/analyze", response_model=AnalyzeResponse)

async def analyze_endpoint(

    payload: AnalyzeRequest,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Executes the full structured analysis pipeline using the configured LLM asynchronously."""

    # Guest quota consumption: only consumed if text validation passes

    client_ip = current_user.get("client_ip") or "unknown"

    is_guest = bool(current_user.get("is_guest"))

    text = payload.notice_text.strip()

    if not text:

        raise HTTPException(status_code=422, detail="Notice text cannot be empty.")

    _require_external_ai_consent(payload.provider, payload.external_ai_consent)



    if is_guest:

        guest_rate_id = current_user.get("id") if current_user.get("has_guest_cookie") else None

        allowed, remaining = auth_service.consume_guest_quota(client_ip, guest_id=guest_rate_id)

        if not allowed:

            raise HTTPException(

                status_code=429,

                detail="Guest notice analysis quota exceeded (10 notices per 10 minutes). Please sign in or register for unlimited citizen access.",

            )



    global _ACTIVE_ANALYSIS_COUNTER

    with _ACTIVE_COUNTER_LOCK:

        _ACTIVE_ANALYSIS_COUNTER += 1



    start_time = time.time()

    custom_client = get_llm_client(payload.provider) if payload.provider else None

    analyzer = NoticeAnalyzer(client=custom_client)



    try:

        # Index document in EvidenceService

        evidence_service.index_notice(text, owner_id=current_user.get("id"))

        fp = hashlib.sha256(text.encode("utf-8")).hexdigest()

        req_lang = (payload.output_language or payload.target_language or "en").lower().strip()

        src_lang_req = (payload.source_language or "").lower().strip() or None

        cache_key = f"{fp}:{req_lang}:{payload.reading_level}:{payload.provider or config.llm_provider}"



        # Thread-safe LRU cache check

        with _CACHE_LOCK:

            cached = _ANALYSIS_CACHE.get(cache_key)

            if cached:

                structured = cached.model_copy(deep=True)

            else:

                structured = None



        if structured is None:

            task = None

            is_creator = False

            with _IN_FLIGHT_LOCK:

                if cache_key in _IN_FLIGHT_ANALYSES:

                    task = _IN_FLIGHT_ANALYSES[cache_key]

                else:

                    task = asyncio.create_task(asyncio.to_thread(analyzer.analyze_notice, text, target_lang=req_lang, source_lang=src_lang_req))

                    _IN_FLIGHT_ANALYSES[cache_key] = task

                    is_creator = True



            try:

                res = await asyncio.shield(task)

                structured = res.model_copy(deep=True)

                if is_creator:

                    with _CACHE_LOCK:

                        if len(_ANALYSIS_CACHE) >= _MAX_CACHE_ENTRIES:

                            _ANALYSIS_CACHE.pop(next(iter(_ANALYSIS_CACHE)), None)

                        _ANALYSIS_CACHE[cache_key] = structured.model_copy(deep=True)

            finally:

                if is_creator:

                    with _IN_FLIGHT_LOCK:

                        _IN_FLIGHT_ANALYSES.pop(cache_key, None)



        six_core = structured.to_six_core_fields()



        # Summaries & Checklists (deterministic, fast)

        summary_en = generate_deterministic_summary(structured, reading_level=payload.reading_level, target_lang="en")

        checklist_en = generate_action_checklist(structured)



        # Bilingual translations

        summary_hi = generate_deterministic_summary(structured, reading_level=payload.reading_level, target_lang="hi")

        checklist_hi = translate_checklist(checklist_en, target_lang="hi", client=custom_client)



        # Localized target language translations

        if req_lang == "hi":

            localized_summary = summary_hi

            localized_checklist = checklist_hi

        elif req_lang == "en":

            localized_summary = summary_en

            localized_checklist = checklist_en

        else:

            localized_summary = translate_summary(summary_en, target_lang=req_lang, client=custom_client)

            localized_checklist = translate_checklist(checklist_en, target_lang=req_lang, client=custom_client)



        duration = time.time() - start_time



        # Create or update session state

        if payload.session_id:

            _get_owned_session(payload.session_id, current_user)

        s_id = payload.session_id or str(uuid.uuid4())

        session_store.update_session(s_id, {

            "raw_notice_text": text,

            "fingerprint": fp,

            "reading_level": payload.reading_level,

            "target_language": req_lang,

            "structured_notice": structured.model_dump(),

            "summary_en": summary_en.model_dump(),

            "summary_hi": summary_hi.model_dump(),

            "checklist_en": checklist_en.model_dump(),

            "checklist_hi": checklist_hi.model_dump(),

            "localized_summary": localized_summary.model_dump(),

            "localized_checklist": localized_checklist.model_dump(),

            "metadata": {"owner_id": current_user.get("id")},

        })



        # Detect source language if not provided

        det = detect_document_language(text)

        src_lang = (payload.source_language or det.detected_language).lower().strip()

        

        # Save analysis & checklist persistently in SQLite

        db = get_db()

        if payload.document_id:

            _assert_owner(db.get_document_owner(payload.document_id), current_user, "document")

        db_doc = db.save_document(

            raw_text=text,

            filename="notice.txt",

            source_language=src_lang,

            detected_language=det.detected_language,

            language_confidence=det.confidence,

            is_mixed_language=det.is_mixed,

            doc_id=payload.document_id,

            owner_id=current_user.get("id"),

        )

        analysis_rec = db.save_analysis(

            session_id=s_id,

            fingerprint=fp,

            structured_notice=structured.model_dump(),

            six_core_fields=six_core.model_dump(),

            summary=localized_summary.model_dump(),

            action_checklist=localized_checklist.model_dump(),

            document_id=db_doc.id,

            reading_level=payload.reading_level,

            source_language=src_lang,

            output_language=req_lang,

            model_used=payload.provider or config.llm_provider,

            inference_duration=duration,

        )

        try:
            db.upsert_ocr_test_record(
                document_id=db_doc.id,
                analysis_id=analysis_rec.id,
                original_filename=db_doc.filename or "notice.txt",
                detected_language=src_lang,
                model_used=payload.provider or config.llm_provider,
                analysis_duration_s=round(duration, 2),
                status="analyzed",
                testing_batch="ui_manual",
            )
        except Exception as arch_err:
            logger.warning(f"Failed to link analysis to ocr_test_records: {arch_err}")



        # Audit user activity

        if current_user and current_user.get("id"):

            sub_val = structured.main_subject.value if structured.main_subject else "Official Notice"

            db.record_activity(

                user_id=current_user["id"],

                activity_type="notice_analyzed",

                title=f"Analyzed Notice: {sub_val[:60]}",

                description=f"Extracted grounded facts and {len(checklist_en.items)} action items.",

                document_id=db_doc.id,

            )



        return AnalyzeResponse(

            session_id=s_id,

            document_id=db_doc.id,

            source_language=src_lang,

            detected_language=det.detected_language,

            language_confidence=det.confidence,

            is_mixed_language=det.is_mixed,

            structured_notice=structured,

            six_core_fields=six_core,

            summary_en=summary_en,

            summary_hi=summary_hi,

            checklist_en=checklist_en,

            checklist_hi=checklist_hi,

            target_language=req_lang,

            localized_summary=localized_summary,

            localized_checklist=localized_checklist,

            fingerprint=fp,

            duration_seconds=round(duration, 2),

        )

    except (LLMConnectionError, LLMModelError):

        if is_guest:

            guest_rate_id = current_user.get("id") if current_user.get("has_guest_cookie") else None

            auth_service.refund_guest_quota(client_ip, guest_id=guest_rate_id)

        raise

    except (LLMConfigError, LLMAuthError, LLMRateLimitError, LLMTimeoutError):

        raise

    except Exception as e:

        if is_guest:

            guest_rate_id = current_user.get("id") if current_user.get("has_guest_cookie") else None

            auth_service.refund_guest_quota(client_ip, guest_id=guest_rate_id)

        logger.error(f"Analysis pipeline error: {e}", exc_info=True)

        raise HTTPException(

            status_code=500,

            detail=f"Analysis pipeline error: {e}. Active provider: '{config.llm_provider}'",

        )

    finally:

        with _ACTIVE_COUNTER_LOCK:

            _ACTIVE_ANALYSIS_COUNTER = max(0, _ACTIVE_ANALYSIS_COUNTER - 1)





@app.get("/api/status/active-requests")

def get_active_requests_status():

    """Returns the count of in-flight analysis requests."""

    with _ACTIVE_COUNTER_LOCK:

        return {"active_requests": _ACTIVE_ANALYSIS_COUNTER}





@app.post("/api/ollama/unload")

def unload_ollama_endpoint(
    current_user: Dict[str, Any] = Depends(require_operator_in_production),
):

    """Explicitly unloads the Ollama model from VRAM/RAM if no analyses are active."""
    if config.llm_provider != "ollama":
        return {"status": "skipped", "message": f"Active provider '{config.llm_provider}' is cloud-hosted."}

    with _ACTIVE_COUNTER_LOCK:

        if _ACTIVE_ANALYSIS_COUNTER > 0:

            raise HTTPException(status_code=409, detail="Cannot unload model while analysis is in progress.")

    client = get_llm_client("ollama")

    if hasattr(client, "unload_model"):

        success = client.unload_model()

        return {"status": "ok", "unloaded": success}

    return {"status": "skipped", "message": "Client does not support explicit unload"}





@app.post("/api/confirm", response_model=ConfirmFactResponse)

def confirm_fact_endpoint(
    payload: ConfirmFactRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Updates an uncertain fact with user confirmation/correction and refreshes dependent summaries and checklists."""

    field_name = payload.field_name.strip()

    valid_fields = [

        "purpose", "eligibility", "deadline", "fee_or_cost",

        "required_documents", "contact_details", "required_actions", "important_conditions",

        "issuing_authority", "notice_reference_number", "notice_date", "recipient",

        "main_subject", "required_action_and_deadline"

    ]

    if field_name not in valid_fields:

        raise HTTPException(

            status_code=422,

            detail=f"Invalid field_name '{field_name}'. Allowed: {', '.join(valid_fields)}"

        )



    sn = payload.structured_notice

    if hasattr(sn, field_name):

        fact = getattr(sn, field_name)

        fact.user_confirmed = True

        fact.confirmed_value = payload.confirmed_value.strip()

        fact.requires_confirmation = False



    # Refresh dependent summary & checklist

    summary_en = generate_deterministic_summary(sn, reading_level=payload.reading_level)

    checklist_en = generate_action_checklist(sn)

    _require_external_ai_consent(None, payload.external_ai_consent)

    summary_hi = translate_summary(summary_en, target_lang="hi", client=None)

    checklist_hi = translate_checklist(checklist_en, target_lang="hi", client=None)



    req_lang = payload.target_language.lower().strip() if payload.target_language else "en"

    localized_summary = translate_summary(summary_en, target_lang=req_lang, client=None)

    localized_checklist = translate_checklist(checklist_en, target_lang=req_lang, client=None)



    # Update session if provided

    if payload.session_id:

        session = _get_owned_session(payload.session_id, current_user)

        if session:

            session.user_confirmations[field_name] = payload.confirmed_value.strip()

            session.structured_notice = sn.model_dump()

            session_store.update_session(payload.session_id, {

                "user_confirmations": session.user_confirmations,

                "structured_notice": session.structured_notice,

            })



    return ConfirmFactResponse(

        structured_notice=sn,

        six_core_fields=sn.to_six_core_fields(),

        summary_en=summary_en,

        summary_hi=summary_hi,

        checklist_en=checklist_en,

        checklist_hi=checklist_hi,

        target_language=req_lang,

        localized_summary=localized_summary,

        localized_checklist=localized_checklist,

    )





@app.get("/api/languages")

def get_languages_endpoint():

    """Returns the list of 10 supported Indian official languages with metadata."""

    return {"languages": SUPPORTED_LANGUAGES}





@app.post("/api/summary/reading-level", response_model=ReadingLevelResponse)

def reading_level_endpoint(
    payload: ReadingLevelRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Generates plain language summary tailored to the requested reading level."""

    lvl = payload.reading_level.lower().strip()

    if lvl not in ["simple", "standard", "detailed"]:

        lvl = "standard"

    req_lang = (payload.target_language or "en").lower().strip()

    summary_en = generate_deterministic_summary(payload.structured_notice, reading_level=lvl, target_lang="en")

    summary_hi = generate_deterministic_summary(payload.structured_notice, reading_level=lvl, target_lang="hi")

    if req_lang == "hi":

        localized_summary = summary_hi

    elif req_lang == "en":

        localized_summary = summary_en

    else:

        _require_external_ai_consent(None, payload.external_ai_consent)

        localized_summary = translate_summary(summary_en, target_lang=req_lang, client=None)



    # Invalidate/update session store cache for this reading level

    if payload.session_id:

        sess = _get_owned_session(payload.session_id, current_user)

        if sess:

            session_store.update_session(payload.session_id, {

                "reading_level": lvl,

                "summary_en": summary_en.model_dump(),

                "summary_hi": summary_hi.model_dump(),

                "localized_summary": localized_summary.model_dump() if localized_summary else None,

                "target_language": req_lang,

            })



    return ReadingLevelResponse(

        summary_en=summary_en,

        summary_hi=summary_hi,

        reading_level=lvl,

        target_language=req_lang,

        localized_summary=localized_summary,

    )





class TranslateNoticeRequest(BaseModel):
    session_id: Optional[str] = None
    fingerprint: Optional[str] = None
    target_language: str = "en"
    reading_level: str = "standard"
    structured_notice: Optional[StructuredNotice] = None
    summary_en: Optional[PlainLanguageSummary] = None
    checklist_en: Optional[ActionChecklist] = None
    external_ai_consent: bool = Field(
        default=False,
        description="Explicit user consent to send notice content to an external AI provider.",
    )


class TranslateNoticeResponse(BaseModel):
    target_language: str
    target_language_name: str
    summary: PlainLanguageSummary
    checklist: ActionChecklist
    structured_notice: Optional[StructuredNotice] = None
    six_core_fields: Optional[SixCoreFields] = None
    cached: bool = False
    status: str = "success"


@app.post("/api/translate-notice", response_model=TranslateNoticeResponse)
async def translate_notice_endpoint(
    payload: TranslateNoticeRequest,
    request: Request,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """
    Translates an already-analyzed notice into the selected target language.
    Translates summary, checklist, and structured notice while strictly preserving
    original evidence quotes, dates, numbers, and identifiers.
    """
    req_lang = payload.target_language.lower().strip() if payload.target_language else "en"
    if req_lang not in SUPPORTED_LANGUAGES:
        req_lang = "en"

    summary_en = payload.summary_en
    checklist_en = payload.checklist_en
    structured_notice = payload.structured_notice
    fingerprint = payload.fingerprint

    # Resolve from session if not provided in payload (strictly owner-checked)
    if payload.session_id and (not summary_en or not checklist_en):
        session = _get_owned_session(payload.session_id, current_user)
        if session:
            if not summary_en and session.summary_en:
                summary_en = PlainLanguageSummary(**session.summary_en)
            if not checklist_en and session.checklist_en:
                checklist_en = ActionChecklist(**session.checklist_en)
            if not structured_notice and session.structured_notice:
                structured_notice = StructuredNotice(**session.structured_notice)
            if not fingerprint:
                fingerprint = session.fingerprint

    if not summary_en or not checklist_en:
        raise HTTPException(
            status_code=400,
            detail="Missing summary_en or checklist_en in request and no active session found."
        )

    _require_external_ai_consent(None, payload.external_ai_consent)

    llm = None
    try:
        llm = get_llm_client()
    except Exception:
        llm = None

    result = await asyncio.to_thread(
        translate_notice_package,
        summary_en=summary_en,
        checklist_en=checklist_en,
        structured_notice=structured_notice,
        target_lang=req_lang,
        reading_level=payload.reading_level,
        fingerprint=fingerprint,
        client=llm,
    )

    if payload.session_id:
        session = _get_owned_session(payload.session_id, current_user)
        if session:
            session_store.update_session(payload.session_id, {
                "target_language": req_lang,
                "localized_summary": result["summary"].model_dump() if result.get("summary") else None,
                "localized_checklist": result["checklist"].model_dump() if result.get("checklist") else None,
            })

    sn_res = result.get("structured_notice")
    sc_res = sn_res.to_six_core_fields() if sn_res and hasattr(sn_res, "to_six_core_fields") else None
    return TranslateNoticeResponse(
        target_language=result["target_language"],
        target_language_name=result["target_language_name"],
        summary=result["summary"],
        checklist=result["checklist"],
        structured_notice=sn_res,
        six_core_fields=sc_res,
        cached=result.get("cached", False),
        status="success",
    )




@app.post("/api/followup", response_model=FollowUpAnswer)

async def followup_endpoint(

    payload: FollowUpRequest,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Answers follow-up queries grounded strictly within the active notice text asynchronously."""

    client_ip = current_user.get("client_ip") or "unknown"

    is_guest = bool(current_user.get("is_guest"))

    if is_guest:

        guest_rate_id = current_user.get("id") if current_user.get("has_guest_cookie") else None

        allowed, remaining = auth_service.check_guest_rate_limit(client_ip, increment=False, guest_id=guest_rate_id)

        if not allowed:

            raise HTTPException(

                status_code=429,

                detail="Guest follow-up quota exceeded. Please sign in or register for unlimited citizen access.",

            )



    q = payload.question.strip()

    text = payload.notice_text.strip()



    if not q:

        raise HTTPException(status_code=422, detail="Question cannot be empty.")

    if not text:

        raise HTTPException(status_code=422, detail="Notice text cannot be empty.")



    _require_external_ai_consent(None, payload.external_ai_consent)

    assistant = FollowUpAssistant()

    answer = await asyncio.to_thread(assistant.answer_question, q, text, target_lang=payload.target_language)



    # Record in session history if session_id is active

    if payload.session_id:

        session = _get_owned_session(payload.session_id, current_user)

        if session:

            session.qa_history.append({

                "question": q,

                "answer": answer.answer,

                "is_supported": answer.is_supported,

                "evidence_quote": answer.evidence_quote,

                "timestamp": time.time(),

            })

            session_store.update_session(payload.session_id, {"qa_history": session.qa_history})



    return answer





@app.post("/api/export/markdown")

def export_markdown_endpoint(payload: ExportMarkdownRequest):

    """Exports structured notice results as a formatted Markdown report."""

    sn = payload.structured_notice

    sm = payload.summary

    cl = payload.checklist



    report = (

        f"# SuchnaSetu AI — Action Report\n\n"

        f"**Notice Purpose**: {sn.purpose.value}\n"

        f"**Issuing Authority**: {sn.issuing_authority.value}\n"

        f"**Reference Number**: {sn.notice_reference_number.value}\n"

        f"**Notice Date**: {sn.notice_date.value}\n"

        f"**Recipient**: {sn.recipient.value}\n"

        f"**Deadline**: {sn.deadline.value}\n"

        f"**Eligibility**: {sn.eligibility.value}\n\n"

        f"## Plain-Language Summary\n"

        f"- About: {sm.about if sm else ''}\n"

        f"- Eligibility: {sm.eligible if sm else ''}\n"

        f"- Action Steps: {sm.actions if sm else ''}\n"

        f"- Documents: {sm.documents if sm else ''}\n"

        f"- Deadline: {sm.deadline if sm else ''}\n"

        f"- Contact: {sm.help_contact if sm else ''}\n"

        f"- Missing Info: {sm.missing if sm else ''}\n\n"

        f"## Grounded Action Checklist\n"

    )

    if cl and cl.items:

        for it in cl.items:

            mand = "MANDATORY" if it.is_mandatory else "ADVISORY"

            report += f"{it.step_number}. [{mand}] ({it.category}) {it.action}\n"

            if it.grounded_quote:

                report += f"   - Quote: \"{it.grounded_quote}\"\n"



    return Response(

        content=report,

        media_type="text/markdown",

        headers={"Content-Disposition": 'attachment; filename="notice2action_plan.md"'},

    )





@app.post("/api/export/ics")

@app.post("/api/actions/export-calendar")

def export_ics_endpoint(payload: ExportIcsRequest):

    """Exports checklist actions as an RFC 5545 iCalendar (.ics) file."""

    ics_bytes = payload.checklist.to_ics_bytes(title=payload.title)

    return Response(

        content=ics_bytes,

        media_type="text/calendar",

        headers={"Content-Disposition": 'attachment; filename="notice_deadline.ics"'},

    )





@app.post("/api/tts")

def tts_endpoint(payload: TTSRequest):

    """

    Generates MP3 audio for text read-aloud via gTTS ONLY when allow_cloud is True.

    By default (allow_cloud=False), returns 204 No Content to guarantee local air-gapped privacy.

    """

    audio_bytes = generate_audio_bytes(payload.text, lang=payload.lang, allow_cloud_tts=payload.allow_cloud)

    if audio_bytes is None:

        return Response(status_code=204)



    return Response(

        content=audio_bytes,

        media_type="audio/mpeg",

        headers={"Content-Disposition": 'inline; filename="read_aloud.mp3"'},

    )





# ---------------------------------------------------------

# Multi-Notice Revision Ledger Endpoints

# ---------------------------------------------------------



@app.post("/api/relationships/detect", response_model=NoticeRelationship)

async def detect_relationship_endpoint(
    payload: DetectRelationshipRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Detects official relationship (AMENDMENT, EXTENSION, CANCELLATION, etc.) between two notices."""

    src_text = payload.source_text or ""

    tgt_text = payload.target_text or ""

    src_id = payload.source_session_id or "notice_a"

    tgt_id = payload.target_session_id or "notice_b"



    if payload.source_session_id and not src_text:

        sess = _get_owned_session(payload.source_session_id, current_user)

        if sess:

            src_text = sess.raw_notice_text

    if payload.target_session_id and not tgt_text:

        sess = _get_owned_session(payload.target_session_id, current_user)

        if sess:

            tgt_text = sess.raw_notice_text



    if not src_text and not tgt_text:

        raise HTTPException(status_code=422, detail="Notice texts or valid session IDs must be provided.")



    return await asyncio.to_thread(

        relationship_engine.detect_relationship,

        src_id,

        tgt_id,

        src_text,

        tgt_text,

    )





@app.post("/api/revision-ledger/compare", response_model=RevisionLedger)

@app.post("/api/compare/revisions", response_model=RevisionLedger)

async def compare_revision_ledger_endpoint(
    payload: CompareNoticesRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """

    Compares two notice versions field-by-field, producing an auditable revision ledger.

    Accepts either session IDs or raw notice texts.

    """

    src_text = payload.source_text or ""

    tgt_text = payload.target_text or ""

    src_id = payload.source_session_id or "original_notice"

    tgt_id = payload.target_session_id or "revised_notice"

    src_notice = None

    tgt_notice = None



    if payload.source_session_id:

        sess = _get_owned_session(payload.source_session_id, current_user)

        if sess:

            src_text = src_text or sess.raw_notice_text

            if sess.structured_notice:

                try:

                    src_notice = StructuredNotice.model_validate(sess.structured_notice)

                except Exception:

                    pass



    if payload.target_session_id:

        sess = _get_owned_session(payload.target_session_id, current_user)

        if sess:

            tgt_text = tgt_text or sess.raw_notice_text

            if sess.structured_notice:

                try:

                    tgt_notice = StructuredNotice.model_validate(sess.structured_notice)

                except Exception:

                    pass



    if src_notice is None or tgt_notice is None:
        _require_external_ai_consent(None, payload.external_ai_consent)

    analyzer = NoticeAnalyzer()

    if src_notice is None:

        if not src_text.strip():

            raise HTTPException(status_code=422, detail="Original notice text or session ID is required.")

        src_notice = await asyncio.to_thread(analyzer.analyze_notice, src_text.strip())



    if tgt_notice is None:

        if not tgt_text.strip():

            raise HTTPException(status_code=422, detail="Revised notice text or session ID is required.")

        tgt_notice = await asyncio.to_thread(analyzer.analyze_notice, tgt_text.strip())



    req_lang = (payload.output_language or payload.target_language or "en").lower().strip()

    return await asyncio.to_thread(

        revision_engine.build_revision_ledger,

        source_id=src_id,

        target_id=tgt_id,

        source_notice=src_notice,

        target_notice=tgt_notice,

        source_raw_text=src_text,

        target_raw_text=tgt_text,

        target_language=req_lang,

    )





# ---------------------------------------------------------

# Explainable Applicant Eligibility Engine Endpoints

# ---------------------------------------------------------



@app.post("/api/eligibility/extract-criteria", response_model=List[EligibilityCriterion])

async def extract_criteria_endpoint(
    payload: ExtractCriteriaRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Extracts machine-evaluable eligibility criteria from an analyzed notice or raw text."""

    notice = None

    if payload.session_id:

        sess = _get_owned_session(payload.session_id, current_user)

        if sess and sess.structured_notice:

            try:

                notice = StructuredNotice.model_validate(sess.structured_notice)

            except Exception:

                pass



    if notice is None:

        text = payload.notice_text or ""

        if not text.strip():

            raise HTTPException(status_code=422, detail="Session ID or notice text must be provided.")

        fp = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

        cache_key = f"{fp}:{config.llm_provider}"

        with _CACHE_LOCK:

            cached = _ANALYSIS_CACHE.get(cache_key)

            if cached:

                notice = cached.model_copy(deep=True)

        if notice is None:

            _require_external_ai_consent(None, payload.external_ai_consent)

            analyzer = NoticeAnalyzer()

            notice = await asyncio.to_thread(analyzer.analyze_notice, text.strip())



    return eligibility_engine.extract_criteria(notice)





@app.post("/api/eligibility/evaluate", response_model=EligibilityAssessment)

@app.post("/api/eligibility/check", response_model=EligibilityAssessment)

async def evaluate_eligibility_endpoint(
    payload: EvaluateEligibilityRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """

    Evaluates an applicant profile deterministically against notice criteria.

    Returns PASS, FAIL, or UNKNOWN with verbatim citations.

    """

    notice = None

    if payload.session_id:

        sess = _get_owned_session(payload.session_id, current_user)

        if sess and sess.structured_notice:

            try:

                notice = StructuredNotice.model_validate(sess.structured_notice)

            except Exception:

                pass



    if notice is None:

        text = payload.notice_text or ""

        if not text.strip():

            raise HTTPException(status_code=422, detail="Session ID or notice text must be provided.")

        fp = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

        cache_key = f"{fp}:{config.llm_provider}"

        with _CACHE_LOCK:

            cached = _ANALYSIS_CACHE.get(cache_key)

            if cached:

                notice = cached.model_copy(deep=True)

        if notice is None:

            _require_external_ai_consent(None, payload.external_ai_consent)

            analyzer = NoticeAnalyzer()

            notice = await asyncio.to_thread(analyzer.analyze_notice, text.strip())



    criteria = eligibility_engine.extract_criteria(notice)

    req_lang = (payload.output_language or payload.target_language or "en").lower().strip()

    return eligibility_engine.evaluate_profile(

        criteria=criteria,

        profile=payload.applicant_profile,

        session_id=payload.session_id,

        target_language=req_lang,

    )





# ---------------------------------------------------------

# Feature 1: Evidence-First Trust Engine Endpoints

# ---------------------------------------------------------



@app.post("/api/trust/verify-evidence", response_model=VerifyEvidenceResponse)

async def verify_evidence_endpoint(payload: VerifyEvidenceRequest):

    """

    Validates whether an excerpt is legitimately grounded in source notice text.

    Returns verification status (VERIFIED, UNCERTAIN_OCR, or UNVERIFIED) with line attribution.

    """

    return TrustEngine.verify_excerpt(

        source_text=payload.notice_text,

        excerpt=payload.excerpt,

        claim_text=payload.claim_text or "",

        source_doc_title=payload.source_doc_title or "Active Notice",

    )





# ---------------------------------------------------------

# Feature 2: Personal Impact Change Tracker Endpoints

# ---------------------------------------------------------



@app.post("/api/impact/evaluate", response_model=PersonalImpactReport)

async def evaluate_personal_impact_endpoint(payload: EvaluatePersonalImpactRequest):

    """

    Evaluates how notice amendments impact an applicant's specific profile,

    identifying deadline extensions, fee reductions, and qualification shifts.

    """

    return await asyncio.to_thread(

        PersonalImpactEngine.evaluate_impact,

        ledger=payload.revision_ledger,

        source_text=payload.source_text,

        target_text=payload.target_text,

        profile=payload.applicant_profile,

    )





# ---------------------------------------------------------

# Feature 3: Personalized Action Navigator Endpoints

# ---------------------------------------------------------



@app.post("/api/actions/generate", response_model=PersonalizedActionPlan)

async def generate_action_plan_endpoint(
    payload: GenerateActionPlanRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """

    Synthesizes a structured, dependency-aware action roadmap based on notice facts,

    applicant profile, and eligibility assessment.

    """

    notice_text = payload.notice_text or ""

    if payload.session_id:

        sess = _get_owned_session(payload.session_id, current_user)

        if sess and not notice_text:

            notice_text = sess.raw_notice_text



    if not notice_text.strip():

        raise HTTPException(status_code=422, detail="Notice text or valid session ID must be provided.")



    req_lang = (payload.output_language or payload.target_language or "en").lower().strip()

    return await asyncio.to_thread(

        ActionNavigatorService.generate_plan,

        notice_text=notice_text,

        session_id=payload.session_id,

        profile=payload.applicant_profile,

        eligibility=payload.eligibility_assessment,

        revision_ledger=payload.revision_ledger,

        target_language=req_lang,

    )





class UpdateActionItemRequest(BaseModel):

    plan: PersonalizedActionPlan

    action_id: str

    status: str

    user_notes: Optional[str] = None





@app.post("/api/actions/update-status", response_model=PersonalizedActionPlan)

def update_action_status_endpoint(payload: UpdateActionItemRequest):

    """Updates the completion or verification status of an action item in the plan."""

    from notice2action.schemas import ActionItemStatus

    try:

        new_status = ActionItemStatus(payload.status)

    except ValueError:

        raise HTTPException(status_code=422, detail=f"Invalid status: {payload.status}")



    return ActionNavigatorService.update_item_status(

        plan=payload.plan,

        action_id=payload.action_id,

        new_status=new_status,

        user_notes=payload.user_notes,

    )





# ---------------------------------------------------------

# Feature 4: Cross-Notice Intelligence & Workspace Endpoints

# ---------------------------------------------------------



class AddWorkspaceNoticeRequest(BaseModel):

    text: str

    title: Optional[str] = None

    doc_id: Optional[str] = None





@app.get("/api/workspace/notices", response_model=List[NoticeMetadata])
def get_workspace_notices_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Lists all notices registered in the active user workspace."""
    workspace_id = current_user.get("id", "default_workspace")
    return get_workspace(workspace_id).get_notices()


@app.post("/api/workspace/notices", response_model=NoticeMetadata)
def add_workspace_notice_endpoint(
    payload: AddWorkspaceNoticeRequest,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Registers a notice into the active user workspace."""
    if not payload.text.strip():
        raise HTTPException(status_code=422, detail="Notice text cannot be empty.")
    workspace_id = current_user.get("id", "default_workspace")
    return get_workspace(workspace_id).add_notice(text=payload.text, title=payload.title, doc_id=payload.doc_id)


@app.get("/api/workspace/timeline", response_model=WorkspaceTimelineReport)
def get_workspace_timeline_endpoint(
    active_id: Optional[str] = None,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Generates cross-notice timeline, relationships, and conflict report across workspace notices."""
    workspace_id = current_user.get("id", "default_workspace")
    return get_workspace(workspace_id).build_report(active_notice_id=active_id)


@app.post("/api/workspace/clear")
def clear_workspace_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Clears all notices from the active user workspace."""
    workspace_id = current_user.get("id", "default_workspace")
    get_workspace(workspace_id).clear()
    return {"status": "ok", "message": "Workspace cleared."}







# ---------------------------------------------------------

# Feature: Judge-Ready Demo Library & Persistent Storage Routes

# ---------------------------------------------------------



@app.get("/api/demo-library")

def get_demo_library_endpoint(

    category: Optional[str] = None,

    source_lang: Optional[str] = None,

    format_type: Optional[str] = None,

    search: Optional[str] = None,

):

    """Returns the persistent demo library catalog from SQLite demo_registry."""

    return get_db().list_demos(

        category=category,

        source_lang=source_lang,

        format_type=format_type,

        search_query=search,

    )





@app.get("/api/demo-library/{demo_id}/file")
def get_demo_library_file_endpoint(demo_id: str):
    """Serves the original version-controlled Demo Library file inline with path-traversal protection."""
    import mimetypes
    demos = get_db().list_demos()
    matched = next((d for d in demos if d["id"] == demo_id), None)
    if not matched:
        raise HTTPException(status_code=404, detail=f"Demo '{demo_id}' not found in registry.")
    demo_root = (PROJECT_ROOT / "tests" / "fixtures" / "demo_library").resolve()
    file_path = (demo_root / matched["source_file"]).resolve()
    try:
        file_path.relative_to(demo_root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Access outside demo library is forbidden.")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Original demo file not found on disk.")
    mime, _ = mimetypes.guess_type(file_path.name)
    mime = mime or "application/octet-stream"
    safe_dl_name = Path(file_path.name).name
    return Response(
        content=file_path.read_bytes(),
        media_type=mime,
        headers={"Content-Disposition": f'inline; filename="{safe_dl_name}"'},
    )


@app.post("/api/demo-library/{demo_id}/load")

def load_demo_library_item_endpoint(
    demo_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):

    """Loads an actual version-controlled demo file and runs the ingestion pipeline."""

    demos = get_db().list_demos()

    matched = next((d for d in demos if d["id"] == demo_id), None)

    if not matched:

        raise HTTPException(status_code=404, detail=f"Demo '{demo_id}' not found in registry.")



    source_rel = matched["source_file"]

    file_path = PROJECT_ROOT / "tests" / "fixtures" / "demo_library" / source_rel

    if not file_path.is_file():

        raise HTTPException(status_code=404, detail=f"Demo file not found on disk at {file_path}")



    file_bytes = file_path.read_bytes()

    filename = file_path.name

    demo_source_lang = matched.get("source_lang") or "auto"

    res = ingest_uploaded_file(filename, file_bytes, target_lang=demo_source_lang)

    if res.error:

        raise HTTPException(status_code=400, detail=res.error)



    raw_text = res.raw_text or ""

    if res.source_type == "image" and res.image is not None:

        ocr_res = extract_text_from_image(res.image, target_lang=demo_source_lang)

        raw_text = (ocr_res.extracted_text or "").strip()



    fp = hashlib.sha256(raw_text.strip().encode("utf-8")).hexdigest() if raw_text else ""

    if raw_text:

        evidence_service.index_notice(raw_text, owner_id=current_user.get("id"))



    det = detect_document_language(raw_text) if raw_text else None



    # Persist in SQLite

    doc_rec = get_db().save_document(

        raw_text=raw_text,

        filename=filename,

        content_bytes=file_bytes,

        source_language=matched["source_lang"],

        detected_language=det.detected_language if det else matched["source_lang"],

        language_confidence=det.confidence if det else 1.0,

        is_mixed_language=det.is_mixed if det else False,

        owner_id=current_user.get("id"),

    )



    return {

        "demo_id": demo_id,

        "title": matched["title"],

        "category": matched["category"],

        "format": matched["format"],

        "source_language": matched["source_lang"],

        "suggested_output_language": matched["target_lang"],

        "is_synthetic": matched["is_synthetic"],

        "document_id": doc_rec.id,

        "raw_text": raw_text,

        "fingerprint": fp,

        "char_count": len(raw_text),

        "line_count": len(raw_text.splitlines()),

        "ground_truth": matched["manifest_data"].get("ground_truth"),

        "expected_key_actions": matched["manifest_data"].get("expected_key_actions"),

        "edge_case_flags": matched["manifest_data"].get("edge_case_flags"),

        "detected_language": det.to_dict() if det else None,

    }





@app.post("/api/language/detect")

def detect_language_endpoint(payload: Dict[str, Any]):

    """Detects document language across all 10 supported constitutional languages."""

    text = str(payload.get("text", "")).strip()

    if not text:

        raise HTTPException(status_code=422, detail="Text cannot be empty.")

    det = detect_document_language(text)

    return det.to_dict()





@app.get("/api/documents")
def list_saved_documents_endpoint(
    limit: int = 50,
    offset: int = 0,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Lists saved documents scoped to the authenticated citizen to prevent cross-tenant data leakage."""
    user_id = current_user.get("id")
    if current_user.get("is_admin") or current_user.get("role") == "admin":
        docs = get_db().list_documents(limit=limit, offset=offset)
        return [d.to_dict() for d in docs]

    user_notices = get_db().list_saved_notices_for_user(user_id=user_id)
    allowed_doc_ids = {n.get("document_id") for n in user_notices if n.get("document_id")}
    if not allowed_doc_ids:
        return []

    all_docs = get_db().list_documents(limit=5000, offset=0)
    user_docs = [d.to_dict() for d in all_docs if d.id in allowed_doc_ids]
    return user_docs[offset : offset + limit]


@app.get("/api/documents/{document_id}/file")
def get_document_original_file_endpoint(
    document_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Streams the exact original uploaded file for an authorized owner/admin with traversal protection."""
    import mimetypes
    doc = get_db().get_document(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")
    doc_dict = doc.to_dict() if hasattr(doc, "to_dict") else dict(doc)
    owner_row = get_db().get_connection().execute(
        "SELECT owner_id FROM documents WHERE id = ?;", (document_id,)
    ).fetchone()
    true_owner_id = owner_row[0] if owner_row else doc_dict.get("owner_id")
    _assert_owner(true_owner_id, current_user, "document")
    stored_path = doc_dict.get("stored_file_path") or doc_dict.get("file_path")
    if not stored_path:
        raise HTTPException(status_code=404, detail="Original uploaded file path not recorded for this document.")
    uploads_root = get_db().uploads_dir.resolve()
    p = Path(stored_path)
    if not p.is_absolute():
        p = (PROJECT_ROOT / p).resolve()
    else:
        p = p.resolve()
    try:
        p.relative_to(uploads_root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Access outside uploads directory is forbidden.")
    if not p.exists() or not p.is_file():
        get_db().ensure_local_file(p, expected_sha256=doc_dict.get("file_hash"))
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="Original uploaded file not found on disk.")
    orig_name = Path(doc_dict.get("original_filename") or p.name).name
    mime = doc_dict.get("mime_type") or mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
    return Response(
        content=p.read_bytes(),
        media_type=mime,
        headers={"Content-Disposition": f'inline; filename="{orig_name}"'},
    )


@app.get("/api/test-archive")
def list_ocr_test_archive_endpoint(
    language: Optional[str] = None,
    batch: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Lists archived OCR test notices: public curated demos for guests, plus own records for authenticated users."""
    records = get_db().list_ocr_test_records(
        language=language,
        batch=batch,
        limit=min(max(limit, 1), 500),
        offset=max(offset, 0),
        owner_id=current_user.get("id") if not current_user.get("is_guest", True) else None,
        include_all=bool(current_user.get("is_admin", False)),
    )
    return {"total": len(records), "records": records}


def _assert_archive_record_access(rec: Dict[str, Any], current_user: Dict[str, Any]) -> None:
    """Enforces public-curated-demo vs private-upload access on archived test records."""
    if rec.get("testing_batch") == "language_validation":
        return
    if current_user.get("is_admin", False):
        return
    owner_id = rec.get("owner_id")
    if owner_id and owner_id == current_user.get("id"):
        return
    if current_user.get("is_guest", True):
        raise HTTPException(
            status_code=401,
            detail="Authentication required to access private archived notices.",
        )
    raise HTTPException(
        status_code=403,
        detail="You do not have permission to access this archived notice.",
    )


@app.get("/api/test-archive/{record_id}")
def get_ocr_test_archive_detail_endpoint(
    record_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Retrieves a permanently archived OCR test notice along with extracted OCR text and linked AI analysis."""
    rec = get_db().get_ocr_test_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Archived test record not found.")
    _assert_archive_record_access(rec, current_user)
    return rec


@app.get("/api/test-archive/{record_id}/file")
def get_ocr_test_archive_file_endpoint(
    record_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Downloads or previews the preserved original PDF/image for an archived OCR test record."""
    rec = get_db().get_ocr_test_record(record_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Archived test record not found.")
    _assert_archive_record_access(rec, current_user)
    arch_path = rec.get("archive_path") or rec.get("document_file_path")
    if not arch_path:
        raise HTTPException(status_code=404, detail="Original file path not recorded for this test record.")
    p = Path(arch_path)
    if not p.is_absolute():
        p = Path.cwd() / p
    if not p.exists() or not p.is_file():
        get_db().ensure_local_file(p, expected_sha256=rec.get("file_hash"))
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="Archived original file not found on disk.")
    mime = rec.get("mime_type") or "application/octet-stream"
    safe_dl_name = Path(rec.get("original_filename") or p.name).name
    return Response(
        content=p.read_bytes(),
        media_type=mime,
        headers={"Content-Disposition": f'inline; filename="{safe_dl_name}"'},
    )


@app.post("/api/checklist/{item_id}/toggle")
def toggle_checklist_item_endpoint(
    item_id: str,
    payload: Dict[str, Any],
    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),
):
    """Persistently updates the completion state of an action checklist item in SQLite."""
    _assert_owner(get_db().get_checklist_item_owner(item_id), current_user, "checklist item")
    completed = bool(payload.get("completed", payload.get("is_completed", False)))
    user_id = current_user.get("id")
    if user_id and not current_user.get("is_guest"):
        get_db().set_user_checklist_progress(user_id=user_id, item_id=item_id, completed=completed)
    ok = get_db().set_checklist_item_completed(item_id, completed)
    return {
        "item_id": item_id,
        "completed": completed,
        "is_completed": completed,
        "success": ok,
        "updated": ok,
    }





# ---------------------------------------------------------

# Feature: User-Isolated Saved Notices & Weekly Action Planner

# ---------------------------------------------------------



@app.get("/api/user/saved-notices")

async def list_user_saved_notices(

    q: Optional[str] = None,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Retrieves all saved notices belonging strictly to the current user/guest."""

    user_id = current_user["id"]

    return get_db().list_saved_notices_for_user(user_id=user_id, search_query=q)





@app.post("/api/user/saved-notices/{document_id}")

async def save_notice_for_current_user(

    document_id: str,

    payload: Dict[str, Any],

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Saves a notice for the current user/guest with parsed assignment and deadline."""

    user_id = current_user["id"]

    title = payload.get("title") or "Notice"

    authority = payload.get("authority") or ""

    deadline = payload.get("deadline") or ""

    raw_text = payload.get("raw_text") or ""

    assignment_title = payload.get("assignment_title") or title

    submission_date = payload.get("submission_date") or deadline



    parsed_d, is_amb, amb_reason = weekly_planner.parse_deadline_and_ambiguity(deadline or submission_date)



    saved = get_db().save_notice_for_user(

        user_id=user_id,

        document_id=document_id,

        title=title,

        authority=authority,

        deadline=deadline,

        raw_text=raw_text,

        assignment_title=assignment_title,

        submission_date=parsed_d.isoformat() if parsed_d else submission_date,

        is_ambiguous_date=is_amb,

    )

    get_db().record_activity(

        user_id=user_id,

        activity_type="notice_saved",

        title=f"Saved Notice: {title[:60]}",

        description=f"Added to personal tracker with deadline: {deadline or 'Not specified'}.",

        document_id=document_id,

    )

    if is_amb:

        get_db().create_notification(

            user_id=user_id,

            title="Unconfirmed Date in Saved Notice",

            message=f"'{title[:50]}' contains tentative date '{deadline}'. Please verify with official source.",

            type="warning",

            document_id=document_id,

        )

    return {"status": "success", "notice": saved}





@app.delete("/api/user/saved-notices/{document_id}")

async def unsave_notice_for_current_user(

    document_id: str,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Unsaves a notice for the current user/guest."""

    user_id = current_user["id"]

    ok = get_db().unsave_notice_for_user(user_id=user_id, document_id=document_id)

    if ok:

        get_db().record_activity(

            user_id=user_id,

            activity_type="notice_unsaved",

            title="Removed Notice",

            description=f"Removed document {document_id} from personal tracker.",

            document_id=document_id,

        )

    return {"status": "success", "removed": ok}





@app.get("/api/user/weekly-tasks")

async def get_weekly_tasks_endpoint(

    ref_date: Optional[str] = None,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """

    Computes a 7-day chronological action planner for the current user's saved notices.

    Answers: 'What do I need to complete this week?'

    """

    user_id = current_user["id"]

    parsed_ref = None

    if ref_date:

        try:

            parsed_ref = datetime.strptime(ref_date, "%Y-%m-%d").date()

        except Exception:

            pass



    return weekly_planner.get_weekly_plan(user_id=user_id, reference_date=parsed_ref)





@app.post("/api/user/weekly-tasks/query")

async def query_weekly_tasks_endpoint(

    payload: Dict[str, Any],

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Handles natural language task queries like 'What do I need to complete this week?'"""

    user_id = current_user["id"]

    query = payload.get("query", "").strip()

    plan = weekly_planner.get_weekly_plan(user_id=user_id)

    return {

        "query": query,

        "summary": plan["summary"],

        "due_this_week_count": plan["due_this_week_count"],

        "tasks": plan["due_this_week"],

        "ambiguous_tasks": plan["ambiguous_tasks"],

        "week_window": plan["week_window"],

    }





# ---------------------------------------------------------

# Feature: User Notifications & Activity Audit Trail

# ---------------------------------------------------------



@app.get("/api/user/notifications")

async def get_user_notifications_endpoint(

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """

    Retrieves active user notifications.

    Generates contextual notifications from saved notices or account status if none exist.

    """

    user_id = current_user["id"]

    db = get_db()

    notifs = db.list_notifications_for_user(user_id=user_id)



    if not notifs:

        try:

            plan = weekly_planner.get_weekly_plan(user_id=user_id)

            if plan.get("due_this_week_count", 0) > 0:

                first_task = plan["due_this_week"][0]

                db.create_notification(

                    user_id=user_id,

                    title="Upcoming Deadline This Week",

                    message=f"'{first_task['task_title']}' is due {first_task.get('parsed_date', 'soon')}. Check your action plan.",

                    type="deadline",

                    document_id=first_task.get("document_id"),

                )

            elif plan.get("total_saved_notices", 0) > 0:

                db.create_notification(

                    user_id=user_id,

                    title="All Deadlines on Track",

                    message=f"You have {plan['total_saved_notices']} saved notice(s) with no immediate deadlines due this week.",

                    type="info",

                )

            else:

                db.create_notification(

                    user_id=user_id,

                    title="Welcome to SuchnaSetu AI",

                    message="Ingest or upload official notices to automatically extract verified deadlines, eligibility criteria, and personalized checklists.",

                    type="system",

                )

            notifs = db.list_notifications_for_user(user_id=user_id)

        except Exception:

            pass



    unread_count = sum(1 for n in notifs if not n.get("is_read"))

    return {

        "notifications": notifs,

        "unread_count": unread_count,

        "total": len(notifs),

    }





@app.put("/api/user/notifications/{notification_id}/read")

async def mark_notification_read_endpoint(

    notification_id: str,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Marks a single notification as read."""

    user_id = current_user["id"]

    ok = get_db().mark_notification_read(user_id=user_id, notification_id=notification_id)

    return {"status": "success", "updated": ok}





@app.post("/api/user/notifications/mark-all-read")

async def mark_all_notifications_read_endpoint(

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Marks all notifications as read for current user."""

    user_id = current_user["id"]

    count = get_db().mark_all_notifications_read(user_id=user_id)

    return {"status": "success", "marked_read": count}





@app.delete("/api/user/notifications/{notification_id}")

async def dismiss_notification_endpoint(

    notification_id: str,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Dismisses a notification."""

    user_id = current_user["id"]

    ok = get_db().dismiss_notification(user_id=user_id, notification_id=notification_id)

    return {"status": "success", "dismissed": ok}





@app.get("/api/user/activities")

async def get_user_activities_endpoint(

    limit: int = 20,

    current_user: Dict[str, Any] = Depends(get_current_user_or_guest),

):

    """Retrieves chronological activity audit events for the current user."""

    user_id = current_user["id"]

    activities = get_db().list_activities_for_user(user_id=user_id, limit=limit)

    return activities





# ---------------------------------------------------------

# ---------------------------------------------------------
# Feature: Protected User Profile, Preferences & Checklist Progress
# ---------------------------------------------------------

@app.get("/api/user/profile")
async def get_user_profile_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns strictly authenticated user profile. Rejects guests with HTTP 401."""
    return current_user


@app.get("/api/user/preferences")
async def get_user_preferences_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Returns persistent user preferences (language, accessibility, theme) for authenticated user."""
    user_id = current_user["id"]
    prefs = get_db().get_user_preferences(user_id=user_id)
    return {"status": "success", "user_id": user_id, "preferences": prefs}


@app.put("/api/user/preferences")
async def update_user_preferences_endpoint(
    payload: Dict[str, Any],
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Persists user preferences across sessions for authenticated user."""
    user_id = current_user["id"]
    prefs = payload.get("preferences", payload)
    get_db().set_user_preferences(user_id=user_id, preferences=prefs)
    return {"status": "success", "user_id": user_id, "preferences": prefs}


@app.get("/api/user/checklist-progress")
async def get_user_checklist_progress_endpoint(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Retrieves map of completed checklist tasks strictly isolated for current user."""
    user_id = current_user["id"]
    progress = get_db().get_user_checklist_progress(user_id=user_id)
    return {
        "status": "success",
        "user_id": user_id,
        "progress": progress,
        "checklist_progress": progress,
    }


@app.post("/api/user/checklist/{item_id}/toggle")
async def toggle_user_checklist_progress_endpoint(
    item_id: str,
    payload: Dict[str, Any],
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    """Persists checklist item completion state strictly under authenticated user ID."""
    user_id = current_user["id"]
    completed = bool(payload.get("completed", payload.get("is_completed", True)))
    if get_db().checklist_item_exists(item_id):
        _assert_owner(get_db().get_checklist_item_owner(item_id), current_user, "checklist item")
        get_db().set_checklist_item_completed(item_id=item_id, completed=completed)
    get_db().set_user_checklist_progress(user_id=user_id, item_id=item_id, completed=completed)
    return {
        "status": "success",
        "user_id": user_id,
        "item_id": item_id,
        "completed": completed,
        "is_completed": completed,
    }



# Feature: Production Frontend SPA Serving (Single-Port Deployment)

# ---------------------------------------------------------



frontend_dist = PROJECT_ROOT / "frontend" / "dist"

if (frontend_dist / "assets").is_dir():

    app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="frontend-assets")





@app.get("/{full_path:path}", include_in_schema=False)

async def serve_spa_frontend(request: Request, full_path: str):

    """

    Serves the compiled React 19 SPA for client-side routing in production.

    Never intercepts /api/*, /docs, /redoc, or /openapi.json.

    """

    clean_path = full_path.lstrip("/")



    # Security check: Never serve sensitive paths or path traversal attempts

    if ".." in full_path or clean_path.startswith("etc") or clean_path.startswith("windows") or clean_path.startswith("bin"):

        raise HTTPException(status_code=404, detail="Not found")



    if (

        clean_path == "api"

        or clean_path.startswith("api/")

        or clean_path == "docs"

        or clean_path.startswith("docs/")

        or clean_path == "openapi.json"

        or clean_path == "redoc"

        or clean_path.startswith("redoc/")

    ):

        raise HTTPException(status_code=404, detail="API route not found")



    try:
        resolved_dist = frontend_dist.resolve()
        target_file = (frontend_dist / clean_path).resolve()
        if not str(target_file).startswith(str(resolved_dist)):
            raise HTTPException(status_code=404, detail="Not found")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=404, detail="Not found")

    if target_file.is_file() and not clean_path.endswith(".html"):
        return FileResponse(str(target_file))



    # Supported SPA application views

    valid_spa_routes = {

        "", "dashboard", "ingestion", "facts", "summary", "revision",

        "eligibility", "qa", "navigator", "timeline", "history", "settings", "demo", "login", "signup", "verify-email", "verify_email", "forgot-password", "forgot_password", "reset-password", "reset_password"

    }

    first_segment = clean_path.split("/")[0].lower()

    if clean_path == "" or first_segment in valid_spa_routes:

        index_html = frontend_dist / "index.html"

        if index_html.is_file():

            return FileResponse(str(index_html))



    raise HTTPException(status_code=404, detail="Page not found")



