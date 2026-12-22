# SuchnaSetu AI — Phase B PostgreSQL Migration Plan

**Status:** PLAN ONLY (**NO migration executed**; existing SQLite database untouched)  
**Source Backup Reference:** `data/backups/suchnasetu_20261214_111348.db` (`24,969,216` bytes, `PRAGMA integrity_check = ok`)  
**Note:** Phase A (`SQLite + R2StorageSync`) is **single-instance staging durability ONLY** — NOT a multi-user production database architecture.

---

## 1. Source SQLite Inventory (`20` Tables, `13,803` Rows)

| Table | Rows | Postgres Priority | Notes |
| :--- | ---: | :--- | :--- |
| `checklist_items` | `6,252` | High | FK → `analyses(id)`, `documents(id)` |
| `documents` | `2,834` | High | Contains `owner_id` (`NULL` rows preserved as denied-by-default) |
| `analyses` | `1,427` | High | JSON columns → `JSONB` |
| `user_activities` | `829` | Medium | FK / index on `(user_id, created_at DESC)` |
| `human_review_items` | `489` | High | FK → `documents(id)`, index `(document_id, page_number, item_index)` |
| `ocr_test_records` | `394` | Medium | `owner_id` + `testing_batch` scoped |
| `user_notifications` | `208` | Medium | Index `(user_id, is_read, created_at DESC)` |
| `users` | `123` | High | Unique case-insensitive index on `LOWER(email)` |
| `saved_notices` | `122` | High | Unique `(user_id, document_id)` |
| `user_checklist_progress` | `55` | High | Composite key `(user_id, item_id)` |
| `demo_registry` | `32` | Low | Seeded from version-controlled catalog |
| `sessions` | `16` | High | Token stored as HMAC digest only |
| `schema_migrations` | `7` | High | Migration version tracking |
| `rate_limits` | `3` | Medium | Window counters (atomic upsert) |
| `user_preferences` | `3` | Medium | Keyed by `user_id` |
| `app_settings`, `auth_tokens`, `qa_interactions`, `revision_comparisons`, `user_confirmations` | `0` each | Low | Empty schema created identically |

---

## 2. Migration Strategy (Zero Data Loss)
1. **Dual-Backend Adapter:** Keep SQLite default for local dev/offline tests; activate PostgreSQL when `DATABASE_URL` starts with `postgresql://` (using `psycopg[binary]` + `psycopg_pool`).
2. **Schema DDL Translation:**
   - `TEXT` JSON columns → `JSONB`
   - `INTEGER` booleans (`0/1`) → `BOOLEAN`
   - `REAL` Unix timestamps → `DOUBLE PRECISION` (or `TIMESTAMPTZ` in v2)
   - `INSERT OR REPLACE` / `ON CONFLICT` → native PostgreSQL `INSERT ... ON CONFLICT ... DO UPDATE`
3. **Idempotent Export/Import Script (`scripts/migrate_sqlite_to_postgres.py`):**
   - Take fresh backup via `scripts/backup_db.py`.
   - Load tables in FK dependency order inside explicit transactions.
   - Preserve `documents.owner_id = NULL` and `ocr_test_records.owner_id = NULL` verbatim (never auto-assign ambiguous rows).
4. **Verification Gate:** Compare per-table row counts, SHA-256 checksums of `documents.raw_text` & `users.email`, and run full `test_security_closure.py` + `test_auth.py` + `test_storage_db.py` against staging Postgres before cutover.
5. **Rollback:** Keep SQLite backup + previous container image digest; revert `DATABASE_URL` to roll back without data loss.
