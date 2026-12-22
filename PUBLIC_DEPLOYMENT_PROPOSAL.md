# SuchnaSetu AI — Public Deployment Proposal (`SS-PUBLIC-DEPLOYMENT-01`)

**Date:** 2026-12-14  
**Mode:** Proposal Only (**NO migration executed, NO services deployed, NO paid infrastructure added, local Ollama NOT exposed**)

---

## 1. Existing Assets Reused
- **`render.yaml`:** Blueprint already defines `sochnasetu-api` (FastAPI Docker web service, port `7860`, `/healthz`, `AUTH_SECRET_KEY` auto-generated, `CORS_ALLOW_PAGES_DEV: "false"`) and `sochnasetu-frontend` (React 19 + Vite static site, `VITE_API_BASE_URL` wired to backend host).
- **`Dockerfile`:** Multi-stage `node:22-alpine` → `python:3.11-slim`, installs Tesseract + 16 Indic packs + `osd` + Poppler, runs as non-root `suchnasetu`.
- **`src/notice2action/storage/storage_sync.py`:** Already implements lightweight pure-Python AWS SigV4 **`R2StorageSync`** (zero `boto3` dependency) for Cloudflare R2/S3 snapshots and upload persistence.
- **`src/notice2action/llm/openrouter_client.py` & `huggingface_client.py`:** Already implemented for external inference without exposing local Ollama.

---

## 2. Proposal Across All 9 Areas

### 1. Render Frontend & FastAPI Backend Services
- **Frontend (`sochnasetu-frontend`):** Static Site on Render (`rootDir: frontend`, `buildCommand: npm ci && npm run build`, SPA rewrite `/* → /index.html`). Set `VITE_API_BASE_URL=https://<api-host>` (note: `render.yaml:73` currently maps `property: host` without `https://`; verify/prepend scheme during implementation).
- **Backend (`sochnasetu-api`):** Docker Web Service (`healthCheckPath: /healthz`, `APP_ENV=production`, `PORT=7860`). **Fix required:** Change `render.yaml:26` `LLM_PROVIDER` from `ollama` to `openrouter` (or configured public provider) since local Ollama is unreachable from Render.

### 2. PostgreSQL Migration (From SQLite w/ Zero Data Loss)
- **Current SQLite Inventory (`data/suchnasetu.db`, `24.97 MB`, `20` tables, `13,803` rows):**
  - Core: `checklist_items` (`6,252`), `documents` (`2,834`), `analyses` (`1,427`), `user_activities` (`829`), `human_review_items` (`489`), `ocr_test_records` (`394`), `user_notifications` (`208`), `users` (`123`), `saved_notices` (`122`), `user_checklist_progress` (`55`), `demo_registry` (`32`), `sessions` (`16`), `schema_migrations` (`7`), `rate_limits` (`3`), `user_preferences` (`3`), and 5 empty tables (`app_settings`, `auth_tokens`, `qa_interactions`, `revision_comparisons`, `user_confirmations`).
- **Recommendation (2-Phase):**
  - **Phase A (Fastest / Zero-Cost MVP):** Reuse existing `R2StorageSync` for atomic SQLite snapshot backup/restore on Render Free Tier (single writer, zero refactor).
  - **Phase B (True Multi-Instance Production):** Add a repository/DB adapter supporting `DATABASE_URL` (`postgresql://...` via `psycopg[binary]` + connection pool) alongside SQLite for local dev, migrate all 20 tables via idempotent export/import script with row-count + checksum verification against `data/backups/suchnasetu_20261214_111348.db`, and keep legacy `owner_id IS NULL` rows strictly `NULL` (denied by default).

### 3. S3-Compatible Persistent Document Storage
- **Reuse:** `R2StorageSync` (`storage_sync.py`) with **Cloudflare R2** (`10 GB` free tier, `$0` egress) or any S3-compatible bucket (`R2_BUCKET_NAME`, `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`).
- **Keys:** Store originals under `uploads/{owner_id_or_legacy}/{doc_id}_{safe_name}` and serve downloads strictly through authenticated/owner-checked FastAPI proxy endpoints (no public bucket listing).

### 4. Background OCR / Document Processing
- **Current:** OCR executes via `asyncio.to_thread(...)` inside the web worker (`server.py`), which works for low traffic on a single container but can hit Render's HTTP timeout or OOM (`512 MB` free tier RAM) on large multi-page PDFs with RapidOCR.
- **Proposed Upgrade:** Add a lightweight job table (`ocr_jobs`: `pending | processing | done | failed`) + FastAPI background worker / separate Render Worker service returning `202 Accepted` with polling endpoint `GET /api/ocr/jobs/{job_id}` (owner-checked). Cap `pdf_raster_dpi` and page count for `512 MB` RAM instances.

### 5. Separate Public AI Inference Architecture (Gemma 4)
- **Never expose local `127.0.0.1:11434` Ollama to the public internet.**
- **Recommended Public Option:** Reuse existing `openrouter_client.py` (`LLM_PROVIDER=openrouter`, `OPENROUTER_MODEL=google/gemma-4-26b-a4b-it:free` already in `render.yaml`) or `huggingface_client.py`. Keep local Ollama strictly for private local/LAN/Docker deployments.
- **Future Dedicated GPU Option:** Self-hosted Ollama/vLLM behind private VPC / authenticated gateway (only if usage justifies GPU cost).

### 6. Authentication, Authorization, Rate Limiting & Upload Security
- **Already Implemented:** Argon2id password hashing, HMAC-signed `HttpOnly` `suchnasetu_guest_id` cookies, NAT-safe per-`guest_id` + cookie-less IP fallback rate limiting, deny-by-default `_assert_owner` & `_get_owned_session`, `require_operator_in_production` (`ADMIN_EMAILS`), strict production CORS/CSRF, production `_ensure_default_citizen()` disabled, file magic-byte/size validation.
- **Public Deployment Additions:** Set `AUTH_COOKIE_SECURE=true` and `AUTH_COOKIE_SAMESITE=none` (for split Render frontend/backend origins with HTTPS), add per-user upload quota, and enable `ENABLE_API_DOCS=false` in production.

### 7. Production Secrets & Environment Configuration
- Provision via Render Dashboard (never committed): `AUTH_SECRET_KEY` (`generateValue: true`), `CORS_ALLOWED_ORIGINS` (exact `https://` frontend URL only), `ADMIN_EMAILS`, `OPENROUTER_API_KEY`, `R2_*` credentials, and `DATABASE_URL` (Phase B).

### 8. Monitoring, Backups & Recovery
- **Health Checks:** Liveness `/healthz` (`< 50 ms`, no external deps); Readiness `/api/health`.
- **Logging:** Structured JSON request-ID logs (no PII/notice text/passwords). Add uptime monitor ping on `/healthz`.
- **Backups:** Scheduled daily `scripts/backup_db.py` (Phase A → R2) or managed Postgres PITR/daily snapshots (Phase B). Keep rollback image tag/digest and never wipe persistent volumes during rollback.

### 9. Deployment Cost & Infrastructure Estimates

| Tier | Services | Monthly Cost Estimate | Limits / Trade-offs |
| :--- | :--- | :--- | :--- |
| **MVP / Free Tier** | Render Static Site + Free Docker Web Service (`512 MB` RAM) + Cloudflare R2 (`10 GB`) + OpenRouter free Gemma 4 | **`$0/mo`** | Cold starts (~30–60s), tight RAM for RapidOCR, OpenRouter free rate limits |
| **Starter Production** | Render Static Site + Starter Web (`512 MB`–`2 GB`, always-on) + Starter Postgres (`1 GB`) + R2 | **`~$14–$32/mo`** | No cold starts, ACID Postgres, daily backups; still uses external LLM API |
| **Dedicated GPU AI** | Above + rented GPU inference host (e.g., 16–24 GB VRAM) | **`~$100+/mo`** | Full privacy/zero third-party LLM; highest cost |

*(Costs are rough estimates and vary by region/provider pricing at purchase time.)*

---

## 3. Proposed Implementation Order (Awaiting Approval)
1. Fix `render.yaml` (`LLM_PROVIDER: openrouter`, ensure `VITE_API_BASE_URL` includes `https://`, add `ADMIN_EMAILS` & `SESSION_STORAGE_DIR`).
2. Wire `R2StorageSync` for upload persistence + cold-start SQLite restore (Phase A, zero new cost).
3. Add async `ocr_jobs` polling for large multi-page PDFs.
4. Build PostgreSQL adapter + idempotent SQLite → Postgres migration script (Phase B, only after Postgres approval).
5. Run container build + staging smoke tests from `DEPLOYMENT_CHECKLIST.md` before any public cutover.
