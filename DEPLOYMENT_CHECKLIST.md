# SuchnaSetu AI — Final Deployment Preparation Checklist

**Date:** 2026-12-14  
**Readiness Status:** **NOT YET PRODUCTION-VERIFIED** (Docker CLI/Desktop absent locally; production `.env` secrets not yet provisioned)

---

## 1. Pre-Deployment Verification Summary
| Check | Status | Evidence |
| :--- | :--- | :--- |
| `docker-compose.yml` & `render.yaml` YAML syntax | **VERIFIED** | `COMPOSE_YAML_OK`, `RENDER_YAML_OK` |
| `.dockerignore` excludes secrets, DBs, backups, logs | **VERIFIED** | Excludes `.env*`, `data/*.db*`, `data/backups`, `data/ocr_test_archive`, `.sessions`, `logs`, `scratch` |
| SQLite online backup & restore round-trip | **VERIFIED** | `RESTORE_INTEGRITY=ok`, `SRC_DOCS=2834`, `RESTORED_DOCS=2834`, `MATCH=True` |
| Production DB hardcoded credential guard (`_ensure_default_citizen`) | **VERIFIED** | Disabled in `APP_ENV=production`; `test_security_closure.py` `11/11` passed |
| Live Ollama / `gemma4:latest` inference | **VERIFIED** | `test_live_gemma4.py` `5/5`, `test_synthetic_demo_suite.py` `5/5`, `3.00 GiB` VRAM |
| Frontend lint & production build | **VERIFIED** | `oxlint` `0/0` (`183ms`), `tsc -b && vite build` `1,982` modules (`1.09s`) |
| `BUG-011` (RapidOCR all-caps word splitting) | **NON-BLOCKING** | Tesseract v5.4.0 (17 packs) is primary (`0.00%` CER/WER on English); RapidOCR fallback WER reduced `100.00% → 23.08%` |
| Docker Desktop / CLI local availability | **BLOCKED** | `DOCKER_CLI: NOT_FOUND`, `DOCKER_DESKTOP_EXE: False` |
| Production `.env` provisioning | **NOT STARTED** | Current local env has `APP_ENV=development`, `AUTH_SECRET_KEY_STATUS=MISSING_OR_DEFAULT`, `ADMIN_EMAILS_COUNT=0` |

---

## 2. Production Environment Provisioning (Run on Target Host)
1. Copy `.env.production.example` → `.env` (never commit `.env`):
   ```powershell
   Copy-Item .env.production.example .env
   ```
2. Generate a strong `AUTH_SECRET_KEY` (>= 32 chars):
   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
3. Set required values in `.env`:
   - `APP_ENV=production`
   - `AUTH_SECRET_KEY=<generated-value>`
   - `AUTH_COOKIE_SECURE=true` (when served behind HTTPS)
   - `CORS_ALLOWED_ORIGINS=https://<your-exact-domain>`
   - `CORS_ALLOW_PAGES_DEV=false`
   - `ADMIN_EMAILS=<operator-email>`

---

## 3. Container Smoke Test Commands (Run on Docker-Enabled Host / CI)
```bash
# 1. Validate resolved compose config (ensures required AUTH_SECRET_KEY is set)
docker compose config

# 2. Build production image (Node 22 frontend stage + Python 3.11 runtime)
docker compose build

# 3. Start services (Ollama bound to 127.0.0.1:11434 only)
docker compose up -d

# 4. Pull configured model inside ollama volume (first run only)
docker compose exec ollama ollama pull gemma4:latest

# 5. Smoke tests
curl -fsS http://127.0.0.1:8000/healthz
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:8000/api/providers
curl -i -X POST http://127.0.0.1:8000/api/providers/select -H "Content-Type: application/json" -d '{"provider":"ollama"}'  # Expect 401 unauthenticated in production
curl -i -X OPTIONS http://127.0.0.1:8000/api/health -H "Origin: https://evil.pages.dev" -H "Access-Control-Request-Method: GET"  # Must NOT echo Access-Control-Allow-Origin
```

---

## 4. Backup, Restore & Rollback
- **Pre-deploy backup:** `python scripts/backup_db.py --source /app/data/suchnasetu.db --dest-dir /app/data/backups`
- **Verify backup:** `PRAGMA integrity_check;` must return `ok`.
- **Rollback:** Roll back to previous container image tag/digest while keeping `suchnasetu_data` volume (`/app/data/suchnasetu.db`, `/app/data/uploads`, `/app/data/sessions`) intact.
