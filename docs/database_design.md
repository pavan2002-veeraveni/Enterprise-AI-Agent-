# Database & Storage Design

## 1. Storage Overview

The platform uses a hybrid local persistence model under `backend/data/` (mounted as Docker volume `enterprise_data` at `/app/backend/data`):

| Artifact | Engine / Format | Purpose | Concurrency Control |
| :--- | :--- | :--- | :--- |
| `enterprise.db` | SQLite 3 | Multi-tenant operational data (`tickets`, `documents`, `invoices`). | SQLite connection per call (`check_same_thread=False`). |
| `audit_chain.jsonl` | Append-only JSONL | SHA-256 hash-chained tamper-evident audit log. | `threading.RLock` around read-tail + append. |
| `audit_chain.head.json` | Atomic JSON | External head anchor (`count`, `last_hash`) to detect truncation/deletion. | Written via `.tmp` + `Path.replace()`. |
| `spend.json` | Atomic JSON | Daily per-tenant USD spend counters (`tenant_id:YYYY-MM-DD`). | `threading.RLock` + `.tmp` atomic replace. |
| `flags.json` | Atomic JSON | Persistent rollout flags, write gate, kill-switch & rollback state. | `threading.RLock` + `.tmp` atomic replace. |

## 2. Relational Schema (`enterprise.db`)

```mermaid
erDiagram
    TENANTS ||--o{ TICKETS : owns
    TENANTS ||--o{ DOCUMENTS : owns
    TENANTS ||--o{ INVOICES : owns

    TICKETS {
        TEXT id PK "e.g. T-1001"
        TEXT tenant_id "NOT NULL (tenant_a / tenant_b)"
        TEXT subject "NOT NULL"
        TEXT status "NOT NULL (open / in_progress)"
        TEXT tags "CSV tags, DEFAULT ''"
    }

    DOCUMENTS {
        TEXT id PK "e.g. DOC-A1"
        TEXT tenant_id "NOT NULL"
        TEXT title "NOT NULL"
        TEXT content "NOT NULL (policy text)"
    }

    INVOICES {
        TEXT id PK "e.g. INV-A1"
        TEXT tenant_id "NOT NULL"
        REAL amount_usd "NOT NULL"
        TEXT status "NOT NULL (paid / refunded)"
    }
```

> **Note:** `TENANTS` is modeled logically via the `tenant_id` discriminator column and pinned in `residency.TENANT_REGIONS` (`tenant_a → US`, `tenant_b → EU`).

### Seed Data

| Table | Row ID | Tenant | Key Fields |
| :--- | :--- | :--- | :--- |
| `tickets` | `T-1001` | `tenant_a` | `"VPN login timeout"`, `status="open"`, `tags="network"` |
| `tickets` | `T-1002` | `tenant_a` | `"Invoice #INV-A1 duplicate charge"`, `status="open"`, `tags="billing"` |
| `tickets` | `T-2001` | `tenant_b` | `"EU GDPR export inquiry"`, `status="open"`, `tags="compliance"` |
| `tickets` | `T-2002` | `tenant_b` | `"Frankfurt cluster latency"`, `status="in_progress"`, `tags="infra"` |
| `documents` | `DOC-A1` | `tenant_a` | `"US Refund Policy"` — Refunds up to \$500 allowed with `billing:write`. |
| `documents` | `DOC-B1` | `tenant_b` | `"EU Data Residency SOP"` — All EU tenant data must remain in `eu-central`. |
| `invoices` | `INV-A1` | `tenant_a` | `amount_usd=120.00`, `status="paid"` |
| `invoices` | `INV-A2` | `tenant_a` | `amount_usd=450.00`, `status="paid"` |
| `invoices` | `INV-B1` | `tenant_b` | `amount_usd=310.00`, `status="paid"` |

## 3. Tenant Isolation & Query Safety

Every read and write passes through `backend/app/tenancy.py`:

1. **Table Allowlist:** `SAFE_TABLES = frozenset({"tickets", "documents", "invoices"})`. System tables like `sqlite_master` are rejected with `ValueError`.
2. **Column Allowlist:** `TABLE_COLUMNS` restricts filterable columns per table and explicitly **excludes `tenant_id`** so callers cannot override it.
3. **Predicate Grammar:** `_validate_where()` allows only `"1=1"` or `AND`-joined expressions matching:
   ```regex
   ^\s*([a-z_]+)\s*(=|!=|<|<=|>|>=|like)\s*\?\s*$
   ```
   `OR`, `UNION`, semicolons, SQL comments (`--`, `/* */`), subqueries, tautologies (`1=1 OR 2=2`), and literal values are unconditionally rejected.
4. **Parameter Count Check:** `len(params)` must equal the exact number of `?` placeholders.
5. **Mandatory Scoped SQL:**
   ```sql
   SELECT * FROM {table} WHERE tenant_id = ? AND ({safe_where})
   UPDATE tickets SET tags = ? WHERE tenant_id = ? AND id = ?
   UPDATE invoices SET status = 'refunded' WHERE tenant_id = ? AND id = ?
   ```
6. **Domain Policy Constraints:**
   - `update_ticket_tag()` validates tag format `^[A-Za-z0-9_-]{1,50}$` and deduplicates tags.
   - `refund_invoice()` rejects invoices already marked `'refunded'` and enforces `amount_usd <= 500.0` (`MAX_REFUND_USD`).

## 4. Tamper-Evident Audit Log Schema (`audit_chain.jsonl`)

Each newline-delimited JSON record is canonicalized (`sort_keys=True, separators=(",", ":")`) **without** `"hash"`, hashed with SHA-256, and chained to the prior record:

```json
{
  "event": "authz_denied",
  "prev": "e52594bf5b1dc488f30dfb7319d845f11dca6f96f3870d8309b80df1fc1b13d2",
  "reason": "bob@tenant_a lacks billing:write for issue_refund",
  "required_scope": "billing:write",
  "tenant_id": "tenant_a",
  "tool": "issue_refund",
  "ts": "2026-12-25T11:51:14.749403+00:00",
  "user_id": "bob@tenant_a",
  "hash": "7c9a...f21d"
}
```

Head anchor (`audit_chain.head.json`):

```json
{
  "count": 9,
  "last_hash": "a1b2...c3d4"
}
```

### Verification Guarantees
- **Reserved-key protection:** `record()` raises `ValueError` if an event dict contains `ts`, `prev`, or `hash`.
- **Inline modification:** Detected by canonical SHA-256 mismatch (`(False, line_no)`).
- **Line deletion / reordering:** Detected by `prev` pointer mismatch (`(False, line_no)`).
- **Trailing line truncation:** Detected via `anchor.count` and `anchor.last_hash` (`(False, len(lines) + 1)`).
- **Whole-file deletion / emptying:** Detected when `anchor.count > 0` (`(False, 1)`).

## 5. Cost & Flag State Files

### `spend.json`
```json
{
  "tenant_a:2026-12-25": 0.15,
  "tenant_b:2026-12-25": 0.05
}
```
Daily caps configured in `budget.BUDGETS` (`tenant_a: $5.00`, `tenant_b: $1.00`, `DEFAULT_CAP: $0.50`).

### `flags.json`
```json
{
  "agent_can_write": false,
  "agent_enabled": true,
  "rollout_pct": 100,
  "version": "v1.2.0"
}
```
Written atomically on every update, kill switch, and rollback. If corrupted on disk, `_load_flags()` fails closed to `PREVIOUS_STABLE_FLAGS` (`agent_enabled: false, rollout_pct: 0`).

## 6. Recommended Production Migration (PostgreSQL + Regional Isolation)

When deploying multi-replica production instances:
1. Introduce a `tenants (id PK, region, daily_budget_usd)` table and foreign keys on `tickets`, `documents`, and `invoices`.
2. Enable **PostgreSQL Row-Level Security (RLS)** on all tenant tables using `SET LOCAL app.current_tenant = '<tenant_id>'`.
3. Provision physically separate regional databases (`us-east` and `eu-central`) to satisfy strict GDPR/data-residency isolation at rest as well as in transit.
4. Move `spend` to Redis or a transactional `tenant_daily_spend (tenant_id, day, used_usd)` table with `SELECT ... FOR UPDATE`.
5. Replicate `audit_chain` events to immutable WORM storage (e.g., AWS S3 Object Lock / Azure Immutable Blob) with external root-hash signing.
