"""
Configuration and Preflight Diagnostics for SuchnaSetu AI.
"""

from __future__ import annotations

import os
import shutil
import sys
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Dict, Any

from dotenv import load_dotenv
import requests

# Load .env if present
load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def _find_tesseract_cmd() -> Optional[str]:
    """Auto-detect Tesseract binary on Windows and standard paths."""
    env_cmd = os.getenv("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd

    candidates = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        str(Path.home() / r"AppData\Local\Programs\Tesseract-OCR\tesseract.exe"),
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c

    system_which = shutil.which("tesseract")
    if system_which:
        return system_which
    return None


def _find_tessdata_dir() -> Optional[str]:
    """Auto-detects project or system tessdata directory with Hindi/English language packs."""
    env_dir = os.getenv("TESSDATA_PREFIX")
    if env_dir and Path(env_dir).is_dir():
        return env_dir

    candidates = [
        PROJECT_ROOT / "assets" / "tessdata",
        Path(r"C:\Program Files\Tesseract-OCR\tessdata"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tessdata"),
        Path("/usr/share/tesseract-ocr/5/tessdata"),
        Path("/usr/share/tesseract-ocr/4.00/tessdata"),
        Path("/usr/share/tesseract-ocr/tessdata"),
        Path("/usr/share/tessdata"),
    ]
    for c in candidates:
        if (c / "hin.traineddata").is_file() or (c / "eng.traineddata").is_file():
            return str(c)
    return None


@dataclass
class AppConfig:
    # LLM Provider selection: "ollama", "huggingface", "openrouter", "gemini"
    llm_provider: str = field(
        default_factory=lambda: (os.getenv("AI_PROVIDER") or os.getenv("LLM_PROVIDER") or "ollama").lower().strip()
    )
    llm_api_key: Optional[str] = field(default_factory=lambda: os.getenv("LLM_API_KEY"))

    # Local Ollama
    ollama_base_url: str = field(default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "gemma4:latest"))
    ollama_timeout_seconds: int = field(default_factory=lambda: int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "180")))
    ollama_keep_alive: str = field(default_factory=lambda: os.getenv("OLLAMA_KEEP_ALIVE", "5m"))

    # Cloud Provider 1: Hugging Face Inference Providers API (Hosted Gemma 4)
    hf_token: Optional[str] = field(
        default_factory=lambda: os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_API_KEY") or os.getenv("LLM_API_KEY")
    )
    huggingface_api_key: Optional[str] = field(
        default_factory=lambda: os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_API_KEY") or os.getenv("LLM_API_KEY")
    )
    huggingface_model: str = field(
        default_factory=lambda: os.getenv("HF_MODEL_ID") or os.getenv("HUGGINGFACE_MODEL") or "google/gemma-4-26B-A4B"
    )
    hf_provider: str = field(default_factory=lambda: os.getenv("HF_PROVIDER", "auto").strip())

    # Cloud Provider 2: OpenRouter
    openrouter_api_key: Optional[str] = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY"))
    openrouter_model: str = field(default_factory=lambda: os.getenv("OPENROUTER_MODEL", "google/gemma-4-26b-a4b-it:free"))

    # Cloud Provider 3: Google Gemini
    gemini_api_key: Optional[str] = os.getenv("GEMINI_API_KEY")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

    # OCR Engine
    ocr_engine: str = os.getenv("OCR_ENGINE", "tesseract").lower()
    tesseract_cmd: Optional[str] = _find_tesseract_cmd()
    tessdata_dir: Optional[str] = _find_tessdata_dir()

    # Session Storage
    session_storage_dir: Path = PROJECT_ROOT / os.getenv("SESSION_STORAGE_DIR", ".sessions")
    session_ttl_hours: int = int(os.getenv("SESSION_TTL_HOURS", "24"))

    # Remote Durable Storage Sync (Zero-cost Cloudflare R2 / S3 compatible)
    r2_bucket_name: Optional[str] = field(default_factory=lambda: os.getenv("R2_BUCKET_NAME") or os.getenv("S3_BUCKET_NAME"))
    r2_account_id: Optional[str] = field(default_factory=lambda: os.getenv("R2_ACCOUNT_ID"))
    r2_endpoint_url: Optional[str] = field(
        default_factory=lambda: os.getenv("R2_ENDPOINT_URL")
        or (f"https://{os.getenv('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com" if os.getenv("R2_ACCOUNT_ID") else os.getenv("S3_ENDPOINT_URL"))
    )
    r2_access_key_id: Optional[str] = field(default_factory=lambda: os.getenv("R2_ACCESS_KEY_ID") or os.getenv("AWS_ACCESS_KEY_ID"))
    r2_secret_access_key: Optional[str] = field(default_factory=lambda: os.getenv("R2_SECRET_ACCESS_KEY") or os.getenv("AWS_SECRET_ACCESS_KEY"))

    # Ingestion & Limits
    max_upload_size_mb: int = int(os.getenv("MAX_UPLOAD_SIZE_MB", "10"))
    max_image_dimension: int = int(os.getenv("MAX_IMAGE_DIMENSION", "4096"))
    max_pdf_pages: int = int(os.getenv("MAX_PDF_PAGES", "30"))
    pdf_raster_dpi: int = int(os.getenv("PDF_RASTER_DPI", "300"))
    allowed_extensions: List[str] = field(
        default_factory=lambda: [e.strip().lower() for e in os.getenv("ALLOWED_EXTENSIONS", "png,jpg,jpeg,webp,tif,tiff,txt,pdf,docx").split(",") if e.strip()]
    )
    synthetic_fixtures_dir: Path = PROJECT_ROOT / "tests" / "fixtures"
    demo_library_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "demo_library"

    # Environment & Deployment Mode ("development", "production", "test")
    app_env: str = os.getenv("APP_ENV", "development").lower()
    port: int = field(default_factory=lambda: int(os.getenv("PORT", os.getenv("BACKEND_PORT", "8000"))))
    backend_host: str = os.getenv("BACKEND_HOST", os.getenv("HOST", "127.0.0.1"))

    # Authentication & Security Keys
    auth_secret_key: str = os.getenv("AUTH_SECRET_KEY", "suchnasetu-dev-insecure-secret-key-change-in-production")
    auth_cookie_secure: bool = field(default_factory=lambda: os.getenv("AUTH_COOKIE_SECURE", "false").lower() in ("true", "1", "yes"))
    auth_cookie_samesite: str = field(default_factory=lambda: os.getenv("AUTH_COOKIE_SAMESITE", "lax").lower().strip())
    enable_api_docs: bool = field(
        default_factory=lambda: os.getenv(
            "ENABLE_API_DOCS",
            "true" if os.getenv("APP_ENV", "development").lower() != "production" else "false"
        ).lower() in ("true", "1", "yes")
    )
    trusted_proxies: List[str] = field(
        default_factory=lambda: [
            p.strip()
            for p in os.getenv("TRUSTED_PROXIES", "127.0.0.1,::1,localhost,testclient").split(",")
            if p.strip()
        ]
    )
    cors_origin_regex: Optional[str] = field(default_factory=lambda: os.getenv("CORS_ORIGIN_REGEX"))
    cors_allow_pages_dev: bool = field(
        default_factory=lambda: os.getenv(
            "CORS_ALLOW_PAGES_DEV",
            "false" if os.getenv("APP_ENV", "development").lower() == "production" else "true",
        ).lower() in ("true", "1", "yes")
    )
    admin_emails: List[str] = field(
        default_factory=lambda: [
            e.strip().lower()
            for e in os.getenv("ADMIN_EMAILS", "").split(",")
            if e.strip()
        ]
    )

    def validate_production_security(self) -> None:
        """Fail closed in production if AUTH_SECRET_KEY is missing or uses the insecure dev fallback."""
        if (self.app_env or "").lower() == "production":
            insecure_default = "suchnasetu-dev-insecure-secret-key-change-in-production"
            key = (self.auth_secret_key or "").strip()
            if not key or key == insecure_default or len(key) < 16:
                raise RuntimeError(
                    "SECURITY ERROR: AUTH_SECRET_KEY must be set to a strong (>=16 char) secret in APP_ENV=production."
                )
    cors_allowed_origins: List[str] = field(
        default_factory=lambda: [
            o.strip()
            for o in os.getenv(
                "CORS_ALLOWED_ORIGINS",
                "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000",
            ).split(",")
            if o.strip()
        ]
    )

    def get_cors_origins(self) -> List[str]:
        """Resolves authorized origins for CORS and CSRF protection."""
        if self.app_env.lower() == "production":
            from notice2action.auth.production_config import get_strict_production_cors_origins
            return get_strict_production_cors_origins(
                self.cors_allowed_origins,
                public_app_url=self.auth_public_app_url,
                app_env=self.app_env,
            )
        origins = list(self.cors_allowed_origins)
        app_url = self.auth_public_app_url.rstrip("/")
        if app_url and app_url not in origins:
            origins.append(app_url)
        for base in [
            f"http://127.0.0.1:{self.port}",
            "http://127.0.0.1:8000",
            f"http://localhost:{self.port}",
            "http://localhost:8000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://testserver",
            "https://testserver",
        ]:
            if base not in origins:
                origins.append(base)
        # In non-production environments, dynamically register active local LAN interfaces
        if self.app_env.lower() != "production":
            try:
                import socket
                hostname = socket.gethostname()
                for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                    ip = info[4][0]
                    if not ip.startswith("127."):
                        for port in [5173, 8000, 3000]:
                            u = f"http://{ip}:{port}"
                            if u not in origins:
                                origins.append(u)
            except Exception:
                pass

        return origins

    # Email & Authentication Delivery Configuration
    auth_email_backend: str = os.getenv("AUTH_EMAIL_BACKEND", "console").lower()
    smtp_host: str = os.getenv("SMTP_HOST", "localhost")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_username: Optional[str] = os.getenv("SMTP_USERNAME") or os.getenv("SMTP_USER")
    smtp_password: Optional[str] = os.getenv("SMTP_PASSWORD") or os.getenv("SMTP_PASS")
    smtp_use_tls: bool = os.getenv("SMTP_USE_TLS", "true").lower() in ("true", "1", "yes")
    smtp_from_email: str = os.getenv("SMTP_FROM_EMAIL", "SuchnaSetu AI <notifications@example.com>")
    auth_public_app_url: str = os.getenv("AUTH_PUBLIC_APP_URL", "http://localhost:5173")
    auth_verify_expire_hours: int = int(os.getenv("AUTH_VERIFY_EXPIRE_HOURS", "24"))
    auth_token_expire_minutes: int = int(os.getenv("AUTH_TOKEN_EXPIRE_MINUTES", "15"))
    guest_rate_limit_per_window: int = int(os.getenv("GUEST_RATE_LIMIT_PER_WINDOW", "10"))
    ocr_rate_limit_guest_per_min: int = int(os.getenv("OCR_RATE_LIMIT_GUEST_PER_MIN", "30"))
    ocr_rate_limit_auth_per_min: int = int(os.getenv("OCR_RATE_LIMIT_AUTH_PER_MIN", "60"))
    dev_unlimited_guest_quota: bool = os.getenv(
        "DEV_UNLIMITED_GUEST_QUOTA",
        "true" if os.getenv("APP_ENV", "development").lower() != "production" else "false"
    ).lower() in ("true", "1", "yes")

    def validate_smtp_config(self) -> tuple[bool, Optional[str]]:
        """Validates SMTP configuration settings when SMTP email backend is enabled."""
        if self.auth_email_backend != "smtp":
            return True, None
        if not self.smtp_host or not self.smtp_host.strip():
            return False, "SMTP_HOST is required when AUTH_EMAIL_BACKEND is 'smtp'."
        if not (1 <= self.smtp_port <= 65535):
            return False, f"Invalid SMTP_PORT: {self.smtp_port}. Port must be between 1 and 65535."
        return True, None


config = AppConfig()

# Configure environment for Tesseract if local tessdata directory detected
if config.tessdata_dir and "TESSDATA_PREFIX" not in os.environ:
    os.environ["TESSDATA_PREFIX"] = config.tessdata_dir


@dataclass
class DiagnosticItem:
    name: str
    status: str  # "ok", "warning", "error"
    details: str
    remedy: Optional[str] = None


@dataclass
class PreflightReport:
    items: List[DiagnosticItem] = field(default_factory=list)
    overall_status: str = "ok"

    def is_ready_for_inference(self) -> bool:
        return all(i.status != "error" for i in self.items)


def run_preflight_diagnostics(cfg: Optional[AppConfig] = None) -> PreflightReport:
    """
    Runs comprehensive diagnostic checks on:
    - Python environment
    - Tesseract OCR engine and language support
    - Configured LLM provider (Ollama, OpenRouter, Gemini, or Hugging Face)
    - Session storage directory
    """
    if cfg is None:
        cfg = config

    report = PreflightReport()

    # 1. Python Check
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 11):
        report.items.append(
            DiagnosticItem("Python Runtime", "ok", f"Python {py_ver} ({sys.executable})")
        )
    else:
        report.items.append(
            DiagnosticItem(
                "Python Runtime",
                "warning",
                f"Python {py_ver} detected. Recommended >= 3.11",
                "Install Python 3.11 or higher.",
            )
        )

    # 2. OCR Engine Check
    if cfg.ocr_engine == "rapidocr":
        try:
            import rapidocr_onnxruntime  # type: ignore # noqa: F401
            report.items.append(
                DiagnosticItem("RapidOCR Engine", "ok", "RapidOCR with ONNX Runtime is installed.")
            )
        except ImportError:
            report.items.append(
                DiagnosticItem(
                    "RapidOCR Engine",
                    "warning",
                    "RapidOCR requested but rapidocr_onnxruntime is not installed. Falling back to Tesseract.",
                    "Install with: pip install rapidocr-onnxruntime",
                )
            )

    if cfg.tesseract_cmd and Path(cfg.tesseract_cmd).is_file():
        try:
            ver_res = subprocess.run(
                [cfg.tesseract_cmd, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            first_line = ver_res.stdout.splitlines()[0] if ver_res.stdout else "Installed"

            # Check installed languages
            langs_res = subprocess.run(
                [cfg.tesseract_cmd, "--list-langs"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            langs = [line.strip() for line in langs_res.stdout.splitlines()[1:] if line.strip()]
            report.items.append(
                DiagnosticItem(
                    "Tesseract OCR",
                    "ok",
                    f"{first_line} at {cfg.tesseract_cmd}. Languages: {', '.join(langs)}",
                )
            )
        except Exception as e:
            report.items.append(
                DiagnosticItem(
                    "Tesseract OCR",
                    "warning",
                    f"Binary found at {cfg.tesseract_cmd} but check failed: {e}",
                    "Verify Tesseract permissions.",
                )
            )
    else:
        report.items.append(
            DiagnosticItem(
                "Tesseract OCR",
                "warning",
                "Tesseract binary not found in standard paths.",
                "Install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki or specify TESSERACT_CMD in .env.",
            )
        )

    # 3. Document Processing (PDF Support)
    try:
        import pypdf
        report.items.append(
            DiagnosticItem(
                "PDF Engine (pypdf)",
                "ok",
                f"Digital & scanned PDF extraction active (pypdf v{pypdf.__version__}).",
            )
        )
    except Exception as e:
        report.items.append(
            DiagnosticItem(
                "PDF Engine (pypdf)",
                "warning",
                f"pypdf library not available: {e}",
                "Run pip install pypdf",
            )
        )

    # 3b. SQLite Database Diagnostics
    try:
        from notice2action.storage.db import get_db
        db_inst = get_db()
        conn = db_inst.get_connection()
        with conn:
            cur = conn.execute("SELECT 1 AS ping;")
            res = cur.fetchone()
            if res and res["ping"] == 1:
                report.items.append(
                    DiagnosticItem("SQLite Database", "ok", f"Database connected & responsive at {db_inst.db_path}")
                )
            else:
                report.items.append(
                    DiagnosticItem("SQLite Database", "error", f"Database ping query failed at {db_inst.db_path}", "Check SQLite file permissions.")
                )
    except Exception as e:
        report.items.append(
            DiagnosticItem("SQLite Database", "error", f"SQLite connection failed: {e}", "Verify database path and write permissions.")
        )

    # 4. LLM Provider Diagnostics
    provider = cfg.llm_provider
    report.items.append(
        DiagnosticItem("Configured LLM Provider", "ok", f"Active provider: '{provider}'")
    )

    if provider == "ollama":
        # Ollama Server Connectivity
        ollama_ok = False
        models_found: List[str] = []
        try:
            resp = requests.get(f"{cfg.ollama_base_url}/api/tags", timeout=10)
            if resp.status_code == 200:
                ollama_ok = True
                data = resp.json()
                models_found = [m.get("name", "") for m in data.get("models", [])]
                report.items.append(
                    DiagnosticItem(
                        "Ollama Server",
                        "ok",
                        f"Connected to {cfg.ollama_base_url}. Found {len(models_found)} model(s).",
                    )
                )
            else:
                report.items.append(
                    DiagnosticItem(
                        "Ollama Server",
                        "error",
                        f"Server responded with HTTP {resp.status_code}",
                        "Check Ollama server logs.",
                    )
                )
        except Exception as e:
            report.items.append(
                DiagnosticItem(
                    "Ollama Server",
                    "error",
                    f"Cannot connect to {cfg.ollama_base_url} ({e})",
                    "Start Ollama with 'ollama serve' in PowerShell.",
                )
            )

        # Target Model (Gemma 4) Check
        if ollama_ok:
            target_model = cfg.ollama_model
            model_present = any(
                target_model == m or target_model == m.split(":")[0] or m.startswith(target_model)
                for m in models_found
            )
            if model_present:
                report.items.append(
                    DiagnosticItem(
                        f"LLM Model ({target_model})",
                        "ok",
                        f"Model '{target_model}' is downloaded and ready in Ollama.",
                    )
                )
            else:
                report.items.append(
                    DiagnosticItem(
                        f"LLM Model ({target_model})",
                        "error",
                        f"Model '{target_model}' was not found in Ollama tags: {models_found}",
                        f"Run 'ollama run {target_model}' or configure OLLAMA_MODEL in .env.",
                    )
                )
        else:
            report.items.append(
                DiagnosticItem(
                    f"LLM Model ({cfg.ollama_model})",
                    "warning",
                    "Skipped model check because Ollama server is unreachable.",
                    "Ensure Ollama server is running first.",
                )
            )

    elif provider == "openrouter":
        api_key = cfg.openrouter_api_key or cfg.llm_api_key
        if api_key and api_key.strip():
            report.items.append(
                DiagnosticItem(
                    "OpenRouter API Key",
                    "ok",
                    f"Configured (model: {cfg.openrouter_model})",
                )
            )
        else:
            report.items.append(
                DiagnosticItem(
                    "OpenRouter API Key",
                    "warning",
                    "Missing OPENROUTER_API_KEY in .env.",
                    "Add OPENROUTER_API_KEY=<your_key> to .env to enable cloud inference via OpenRouter.",
                )
            )

    elif provider == "gemini":
        api_key = cfg.gemini_api_key or cfg.llm_api_key
        if api_key and api_key.strip():
            report.items.append(
                DiagnosticItem(
                    "Google Gemini API Key",
                    "ok",
                    f"Configured (model: {cfg.gemini_model})",
                )
            )
        else:
            report.items.append(
                DiagnosticItem(
                    "Google Gemini API Key",
                    "warning",
                    "Missing GEMINI_API_KEY in .env.",
                    "Add GEMINI_API_KEY=<your_key> to .env to enable Google Gemini inference.",
                )
            )

    elif provider == "huggingface":
        api_key = getattr(cfg, "hf_token", None) or cfg.huggingface_api_key or cfg.llm_api_key
        if api_key and api_key.strip():
            provider_str = getattr(cfg, "hf_provider", "auto")
            report.items.append(
                DiagnosticItem(
                    "Hugging Face Access Token",
                    "ok",
                    f"Configured (model: {cfg.huggingface_model}, provider: {provider_str})",
                )
            )
        else:
            report.items.append(
                DiagnosticItem(
                    "Hugging Face Access Token",
                    "warning",
                    "Missing HF_TOKEN in environment or .env.",
                    "Set HF_TOKEN in your environment or .env file to enable Hugging Face hosted inference.",
                )
            )

    # 5. Email Service Diagnostics
    if cfg.auth_email_backend == "smtp":
        is_valid, err_msg = cfg.validate_smtp_config()
        if is_valid:
            report.items.append(
                DiagnosticItem(
                    "Email Service (SMTP)",
                    "ok",
                    f"SMTP configured ({cfg.smtp_host}:{cfg.smtp_port}, TLS={'yes' if cfg.smtp_use_tls else 'no'})",
                )
            )
        else:
            report.items.append(
                DiagnosticItem(
                    "Email Service (SMTP)",
                    "warning",
                    f"SMTP configuration incomplete: {err_msg}",
                    "Set valid SMTP_HOST and SMTP_PORT in .env or set AUTH_EMAIL_BACKEND=console",
                )
            )
    else:
        report.items.append(
            DiagnosticItem(
                "Email Service",
                "ok",
                f"Active backend: '{cfg.auth_email_backend}' (safe local console logger - zero network transmission)",
            )
        )

    # 6. Security Diagnostics
    if cfg.app_env == "production":
        if cfg.auth_secret_key.startswith("suchnasetu-dev"):
            report.items.append(
                DiagnosticItem(
                    "Security: AUTH_SECRET_KEY",
                    "error",
                    "Production environment is using default insecure AUTH_SECRET_KEY.",
                    "Set a cryptographically strong AUTH_SECRET_KEY (min 32 chars) in .env before deploying.",
                )
            )
        else:
            report.items.append(
                DiagnosticItem("Security: AUTH_SECRET_KEY", "ok", "Configured production secret key.")
            )
    else:
        if cfg.auth_secret_key.startswith("suchnasetu-dev"):
            report.items.append(
                DiagnosticItem(
                    "Security: AUTH_SECRET_KEY",
                    "ok",
                    "Using local development secret key.",
                )
            )

    # Calculate overall status
    if any(i.status == "error" for i in report.items):
        report.overall_status = "error"
    elif any(i.status == "warning" for i in report.items):
        report.overall_status = "warning"
    else:
        report.overall_status = "ok"

    return report
