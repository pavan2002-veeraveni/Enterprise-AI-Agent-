# Implementation Guide

## 1. Repository Structure

```text
enterprise-agentic-ai/
├── .github/workflows/ci-cd.yml   # GitHub Actions CI/CD pipeline
├── .env.example                  # Environment variable template
├── .gitignore
├── docker-compose.yml            # Local multi-container stack
├── docker-compose.prod.yml       # Hardened production override
├── README.md                     # Quick-start & engineering reflection
├── backend/
│   ├── Dockerfile                # Multi-stage Python 3.13 slim image (non-root)
│   ├── .dockerignore
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py               # FastAPI routes, CORS, Pydantic schemas, RBAC wiring
│   │   ├── auth.py               # PyJWT HS256 token creation/verification & demo personas
│   │   ├── rbac.py               # Centralized 5-role / 16-permission RBAC engine
│   │   ├── authz.py              # Principal dataclass, check_access(), guarded(), visible_tools()
│   │   ├── tools.py              # Tool registry & ordered execute_tool() wrapper
│   │   ├── agent.py              # Scoped prompt builder & governed Reason->Act->Observe runner
│   │   ├── tenancy.py            # SQLite init, allowlisted query builder, refund/tag mutations
│   │   ├── budget.py             # Thread-safe pre-flight cost checks & atomic spend.json
│   │   ├── flags.py              # Persistent rollout flags, SHA-256 bucketing, kill switch, rollback
│   │   ├── residency.py          # US/EU tenant region pinning & endpoint router
│   │   └── audit_chain.py        # Locked SHA-256 hash chain + .head.json anchor verifier
│   ├── data/                     # Runtime state (mounted volume in Docker)
│   │   ├── enterprise.db
│   │   ├── audit_chain.jsonl
│   │   ├── audit_chain.head.json
│   │   ├── spend.json
│   │   └── flags.json
│   └── tests/
│       ├── conftest.py           # autouse tmp_path isolation fixture
│       ├── test_api.py           # FastAPI integration, JWT, RBAC & negative-cost tests
│       ├── test_audit_chain.py   # Chain integrity, reserved keys, truncation & deletion tests
│       ├── test_authz.py         # Scope checks, precedence, undeclared tools, spoofing tests
│       ├── test_budget.py        # 80% warn, hard stop, invalid amount tests
│       ├── test_flags.py         # 10% deterministic rollout, kill switch, persistence, bounds
│       ├── test_rbac.py          # Role inheritance, operator SoD, auditor access, matrix API
│       ├── test_residency.py     # EU/US routing, invalid region, tenant-region mismatch
│       └── test_tenancy.py       # Cross-tenant read/write, SQLi, $500 cap, double refund
├── frontend/
│   ├── Dockerfile                # Multi-stage Node 22 build -> Nginx 1.27 Alpine
│   ├── .dockerignore
│   ├── nginx.conf                # Security headers, SPA fallback, /api/ proxy
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json             # Strict TS config with isolated typeRoots
│   ├── vite.config.ts            # Dev proxy -> http://127.0.0.1:8000
│   └── src/
│       ├── main.tsx
│       ├── vite-env.d.ts
│       ├── index.css
│       ├── api/client.ts         # Fetch helper using VITE_API_BASE / Vite proxy
│       └── App.tsx               # Governance Console UI
├── docs/                         # Engineering documentation (this folder)
└── traces/                       # Verified JSON execution traces
    ├── trace_normal_run.json
    ├── trace_authz_denied.json
    ├── trace_injection_blocked.json
    └── trace_undeclared_tool_denied.json
```

## 2. Backend Module Walkthrough

### `auth.py` — Authentication
- Loads `ENTERPRISE_ENV` (default `dev`), `ENTERPRISE_DEMO_MODE` (default `true` in dev, `false` in prod), and `ENTERPRISE_JWT_SECRET`.
- **Fail-fast:** Raises `RuntimeError` at import time if `ENTERPRISE_ENV=prod` and `ENTERPRISE_JWT_SECRET` is empty.
- Issues and verifies HS256 JWTs using `PyJWT` (`require: ["sub", "tenant_id", "exp", "iat"]`), explicitly validates header `alg == "HS256"`, and type-checks `sub`, `tenant_id`, `region`, `roles`, and `scopes`.
- Provides 6 demo personas spanning all 5 RBAC roles across `tenant_a` (`US`) and `tenant_b` (`EU`).

### `rbac.py` — Control-Plane RBAC Engine
- Single source of truth defining `TOOL_PERMISSIONS` (4), `CONTROL_PLANE_PERMISSIONS` (12), and `ROLE_DEFINITIONS` (5 roles with inheritance).
- `resolve_role_permissions()` recursively resolves inheritance with cycle protection and returns an empty set for unknown roles (deny-by-default).
- `require_permission()` and `require_tenant_access()` raise `RBACDenied` and write `rbac_denied` / `cross_tenant_denied` audit records.
- `get_matrix()` powers `GET /api/rbac/matrix` so the UI dynamically enables/disables controls based on effective permissions.

### `authz.py` & `tools.py` — Identity-Scoped Tool Execution
- `visible_tools()` filters `RAW_TOOL_REGISTRY` against `principal.scopes` so the system prompt never advertises unauthorized tools.
- `execute_tool()` enforces strict ordering:
  1. Undeclared tool → audited via `guarded()` (`authz_denied`) and denied.
  2. Declared tool missing required JWT scope → `check_access()` logs `authz_denied` and denies.
  3. Authorized write tool (`add_tag`, `issue_refund`) while `agent_can_write == False` → logs `write_flag_blocked` and denies.
  4. Authorized call → `guarded()` strips any caller-supplied `tenant_id`, logs `authz_allowed`, and injects `tenant_id=principal.tenant_id`.

### `tenancy.py` — Tenant-Isolated Data Layer
- Enforces `SAFE_TABLES = {"tickets", "documents", "invoices"}` and per-table `TABLE_COLUMNS`.
- `_validate_where()` accepts **only** `"1=1"` or `AND`-joined `<allowlisted_col> <op> ?` clauses, strictly rejecting `tenant_id`, `OR`, `UNION`, comments, semicolons, literals, and parameter count mismatches.
- `refund_invoice()` enforces `MAX_REFUND_USD = 500.0` (matching policy document `DOC-A1`) and blocks double refunds.
- `update_ticket_tag()` validates tag syntax (`^[A-Za-z0-9_-]{1,50}$`).

### `budget.py`, `flags.py`, `residency.py` & `audit_chain.py`
- **`budget.py`:** Validates amounts are finite, strictly positive numbers (not `bool`), synchronizes updates with `threading.RLock`, atomically replaces `spend.json` via `.tmp`, audits `budget_warning_80pct` at ≥80%, and raises `BudgetExceeded` (`budget_hard_stop`) before exceeding the cap.
- **`flags.py`:** Persists state to `flags.json` atomically so `kill_switch()` and `rollback()` survive restarts. Uses SHA-256 deterministic bucketing (`int(sha256(user_id), 16) % 100`) and fails closed to `PREVIOUS_STABLE_FLAGS` if `flags.json` is corrupted.
- **`residency.py`:** Pins `tenant_a → US` and `tenant_b → EU`, rejects unknown regions or tenant-region mismatches, and audits both `residency_routed` and `residency_violation`.
- **`audit_chain.py`:** Rejects reserved keys (`hash`, `prev`, `ts`), computes SHA-256 over canonical JSON without `"hash"`, serializes appends under `RLock`, and maintains `audit_chain.head.json` to detect trailing truncation and whole-file deletion.

## 3. Frontend Implementation

- **`src/api/client.ts`:** Uses `import.meta.env.VITE_API_BASE ?? ""`, defaulting to same-origin `/api/*` so Vite's dev proxy (`http://127.0.0.1:8000`) and Nginx's production reverse proxy work seamlessly without hardcoded ports.
- **`src/App.tsx`:**
  - Switches among all 6 demo personas (`viewer`, `support_agent`, `platform_operator`, `security_auditor`, `billing_admin`).
  - Passes Bearer JWT on every API call and handles errors via status banners.
  - Exposes interactive buttons for ticket lookup, write-flag test (`add_tag`), AuthZ denial (`issue_refund`), data export (`export_data`), undeclared tool (`drop_database`), prompt injection, and budget charging.
  - Displays the scoped system prompt, regional endpoint badge, full Reason → Act → Observe trace, budget bar, rollout controls, live audit chain viewer with **Verify Chain** and line-selectable tamper demo, and an expandable **RBAC Matrix** table.
- **`tsconfig.json`:** Sets `"typeRoots": ["./node_modules/@types"]` to prevent parent directories' stray `@types` packages from breaking `tsc`.

## 4. Environment Configuration

| Variable | Default | Required in `prod` | Description |
| :--- | :--- | :---: | :--- |
| `ENTERPRISE_ENV` | `dev` | Yes (`prod`) | Controls fail-fast secret check and default demo mode. |
| `ENTERPRISE_DEMO_MODE` | `true` (dev) / `false` (prod) | No (`false`) | Gates `/api/auth/personas`, `/api/auth/token`, `/api/audit/simulate-tamper`, and `/api/audit/reset`. |
| `ENTERPRISE_JWT_SECRET` | Ephemeral dev string | **Yes** | HS256 signing/verification secret. |
| `CORS_ORIGINS` | Localhost `5173/5174/5175` | **Yes** | Comma-separated allowed browser origins. |
| `VITE_API_BASE` | `""` | No | Build-time frontend API prefix; leave empty to use proxy. |

## 5. Local Development Commands

```powershell
# Backend (Windows PowerShell)
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Run tests (isolated via conftest.py)
$env:PYTHONPATH="."; pytest -v

# Frontend
cd frontend
npm ci
npm run dev
```

For production-like containerized execution, see [cicd_and_deployment.md](cicd_and_deployment.md).
