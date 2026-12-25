# Enterprise Agentic AI Platform (Topic 12 Assessment)

A full-stack Enterprise Agentic AI system with a **FastAPI backend**, **React + Vite + Tailwind CSS frontend**, and **SQLite database** enforcing identity-scoped tool authorization, data-layer tenant isolation, tamper-evident hash-chained auditing (with head anchor verification), pre-flight cost governance, deterministic persistent rollout flags with sub-second kill switch, and EU/US data-residency routing.

## Setup & Run

### 1. Backend (FastAPI + SQLite)
```bash
cd backend
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### 2. Run Automated Tests (Isolated via `conftest.py`)
```bash
# macOS / Linux
cd backend
PYTHONPATH=. pytest -v

# Windows PowerShell
cd backend
$env:PYTHONPATH="."; pytest -v
```
Tests run against `tmp_path` fixtures so `backend/data/` is never mutated by pytest.

### 3. Frontend (React + Vite + Tailwind)
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173` (or the port printed by Vite if `5173` is already in use) to access the Governance Console.

To verify the TypeScript check and production build:
```bash
cd frontend
npm run build
```

## Docker Compose (Recommended)
```bash
docker compose up -d --build --wait
```
Open `http://localhost:8080` (Governance Console) or `http://localhost:8000/docs` (FastAPI OpenAPI). For hardened production deployment, CI/CD, architecture, database design, and RBAC details, see [`docs/README.md`](docs/README.md).

## CI/CD Pipeline
GitHub Actions workflow: [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml) — runs `backend-ci` (`pytest`), `frontend-ci` (`tsc && vite build`), `security-gate` (prod secret fail-fast, demo disabled, audit chain verify, `npm audit`), `docker-ci` (Compose build + live smoke test), `publish-images` (GHCR), and approval-gated `deploy-production`.

## Security & Control Plane Highlights
- **Authentication:** `PyJWT` (`HS256`, required claims `sub`, `tenant_id`, `exp`, `iat`). `ENTERPRISE_JWT_SECRET` is required when `ENTERPRISE_ENV=prod`.
- **Demo Mode:** Persona token minting and tamper/reset endpoints require `ENTERPRISE_DEMO_MODE=true` (disabled by default in `prod`).
- **Control-Plane RBAC:** All `/api/flags*`, `/api/audit*`, and `/api/budget*` routes require a valid Bearer JWT. Mutating controls require `billing_admin`, and budget/audit data is tenant-scoped.
- **AuthZ Precedence:** `execute_tool()` enforces declared-tool and scope checks *before* `agent_can_write`, ensuring unauthorized write attempts always audit `authz_denied`.
- **Tenant Isolation:** `tenancy.query()` enforces table and column allowlists, rejects raw SQL injection and `tenant_id` overrides, and binds `tenant_id` exclusively from the authenticated `Principal`.
- **Audit Integrity:** Reserved keys (`ts`, `prev`, `hash`) cannot be spoofed; writes are serialized under a lock and anchored in `audit_chain.head.json` to detect trailing truncation and file deletion.
- **Refund Policy:** `tenancy.refund_invoice()` enforces the `$500` maximum refund policy (`DOC-A1`) and blocks double refunds.
- **Residency Enforcement:** `residency.resolve_endpoint()` pins `tenant_a` to `US` (`us-east`) and `tenant_b` to `EU` (`eu-central`), rejecting and auditing any mismatch.

## Verifying Each Assessment Task
- **Task 1 (AuthZ):** `pytest -v tests/test_authz.py` — see `docs/permission_matrix.md`, `traces/trace_authz_denied.json`, and `traces/trace_undeclared_tool_denied.json`.
- **Task 2 (Tenant Isolation):** `pytest -v tests/test_tenancy.py` — see `traces/trace_injection_blocked.json`.
- **Task 3 (Audit Trail):** `pytest -v tests/test_audit_chain.py` — or click **Verify Chain** / **Simulate Tamper** in the UI (as `admin@tenant_a`).
- **Task 4 (Cost & Rollout):** `pytest -v tests/test_budget.py tests/test_flags.py` — see `docs/threat_model.md`.
- **Stretch (Data Residency):** `pytest -v tests/test_residency.py`.
- **API & RBAC Integration:** `pytest -v tests/test_api.py`.

## Engineering Reflection (300 Words)

Building an enterprise-ready agentic system reinforced one foundational rule: **prompts are advisory, never security boundaries**. Early prototypes often instruct an LLM to "only show data for tenant A" or "never issue refunds without permission," but prompt injection trivially bypasses natural-language guardrails. Moving every control into deterministic Python and SQLite code transformed the agent from a demo into a verifiable system.

For **identity-scoped tool access**, applying defense in depth proved essential. Filtering tools via `visible_tools()` prevents the model from hallucinating or attempting unauthorized calls, while checking scope inside `check_access()` / `guarded()` *before* feature-flag checks ensures that even if an attacker crafts a direct invocation or injects a tool call, the runtime denies execution by default and audits `authz_denied`.

For **tenant isolation**, binding `tenant_id` strictly from the authenticated `Principal` inside `guarded()` and enforcing an allowlisted parameterized `WHERE tenant_id = ?` inside `tenancy.py` eliminates an entire class of cross-tenant data leaks. Rejecting arbitrary SQL fragments and `tenant_id` predicates at the data layer guarantees that no caller or model output can widen a query.

Implementing the **tamper-evident audit chain** highlighted two subtle pitfalls: hashing a dictionary that already contains its own hash field breaks verification, and lacking an external head anchor lets whole-file deletion or tail truncation pass undetected. Canonicalizing the JSON payload *without* `"hash"`, rejecting reserved keys, and persisting a head anchor allows `verify_chain()` to pinpoint edits, truncations, and deletions accurately.

Finally, **pre-flight budget checks** (rejecting negative/non-finite costs), **persistent deterministic SHA-256 rollout bucketing**, and **tenant-pinned regional endpoint routing** ensure operational safety across restarts and prevent runaway bills or cross-region leakage.
