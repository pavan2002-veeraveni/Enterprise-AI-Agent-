# System Design & Architecture

## 1. Architectural Principles

1. **Prompts Are Advisory, Never Security Boundaries:** Every safety guarantee (authorization, tenant scoping, budget limits, rollout gating, residency pinning) is enforced in deterministic Python and SQLite code.
2. **Deny-by-Default Everywhere:** Unknown tools, unknown roles, unknown permissions, mismatched tenant regions, and unallowlisted SQL tables/columns are rejected and audited.
3. **Defense in Depth:** Tool visibility filtering hides unauthorized tools from the prompt, `check_access()` / `guarded()` blocks unauthorized invocations before feature-flag checks, and `tenancy.query()` enforces `WHERE tenant_id = ?` at the database layer.
4. **Tamper-Evident Observability:** Every allow, deny, violation, flag mutation, and budget stop is recorded in a SHA-256 hash-chained audit log anchored by an external head checkpoint.
5. **Fail-Safe Operations:** Production mode fails fast without `ENTERPRISE_JWT_SECRET`, disables demo routes, persists kill-switch/rollback flags to disk, and defaults to fail-closed if flag state is corrupted.

## 2. High-Level System Architecture

```mermaid
flowchart LR
    User["Browser / API Client"] --> Nginx["Frontend (React + Vite / Nginx :8080)"]
    Nginx -- "/api/* reverse proxy" --> API["FastAPI Control Plane (:8000)"]

    subgraph Governance["Deterministic Governance Pipeline"]
        Auth["auth.py (PyJWT HS256)"]
        RBAC["rbac.py (5 Roles / 16 Perms)"]
        Flags["flags.py (Rollout + Kill Switch)"]
        Residency["residency.py (US / EU Pinning)"]
        Budget["budget.py (Pre-flight USD Cap)"]
        Agent["agent.py (Reason -> Act -> Observe)"]
        AuthZ["authz.py + tools.py (Scope Guard)"]
    end

    API --> Auth --> RBAC
    RBAC --> Agent
    Agent --> Flags --> Residency --> Budget --> AuthZ

    subgraph Storage["Persistent Storage (/app/backend/data)"]
        DB[("enterprise.db (SQLite)")]
        Audit[("audit_chain.jsonl + .head.json")]
        Spend[("spend.json")]
        FlagsFile[("flags.json")]
    end

    AuthZ --> DB
    Budget --> Spend
    Flags --> FlagsFile
    RBAC --> Audit
    AuthZ --> Audit
    Residency --> Audit
    Budget --> Audit
    Flags --> Audit
```

## 3. Agent Turn Execution Flow

Every call to `POST /api/agent/chat` traverses a strict ordered pipeline before returning a response:

```mermaid
sequenceDiagram
    participant C as Client (JWT)
    participant API as FastAPI main.py
    participant F as flags.py
    participant R as residency.py
    participant B as budget.py
    participant A as agent.py
    participant T as tools.py / authz.py
    participant DB as tenancy.py (SQLite)
    participant L as audit_chain.py

    C->>API: POST /api/agent/chat (Bearer JWT)
    API->>API: Decode & verify HS256 JWT (PyJWT)
    API->>A: run_agent(principal, message, estimated_cost_usd)
    A->>F: enabled_for(user_id) via SHA-256 bucket
    alt Disabled or outside rollout_pct
        F->>L: record("rollout_blocked")
        A-->>C: status="blocked"
    end
    A->>R: resolve_endpoint(tenant_id, region)
    alt Unsupported or mismatched region
        R->>L: record("residency_violation")
        A-->>C: status="residency_violation"
    end
    R->>L: record("residency_routed")
    A->>B: charge(tenant_id, estimated_cost_usd)
    alt Exceeds daily USD cap
        B->>L: record("budget_hard_stop")
        A-->>C: status="budget_exceeded"
    end
    A->>A: Build scoped system prompt (visible_tools)
    A->>A: Check cross-tenant prompt injection
    A->>T: execute_tool(name, principal, **args)
    T->>T: check_access() BEFORE write flag check
    alt Undeclared tool or missing scope
        T->>L: record("authz_denied")
        A-->>C: status="denied"
    else Write tool while agent_can_write=false
        T->>L: record("write_flag_blocked")
        A-->>C: status="denied"
    else Authorized
        T->>L: record("authz_allowed")
        T->>DB: query / update (WHERE tenant_id = ?)
        DB-->>T: tenant-scoped rows
        T-->>A: observation
        A->>L: record("agent_completed")
        A-->>C: status="ok" + answer + trace
    end
```

## 4. Defense-in-Depth Control Layers

| Layer | Component | Responsibility |
| :--- | :--- | :--- |
| **1. Edge / Transport** | `frontend/nginx.conf`, CORS middleware | Security headers (`CSP`, `X-Frame-Options`, `nosniff`), `/api/` proxy, explicit origin allowlist. |
| **2. Authentication** | `backend/app/auth.py` | Verifies `HS256` signature, required claims (`sub`, `tenant_id`, `exp`, `iat`), and claim types via `PyJWT`. |
| **3. Control-Plane RBAC** | `backend/app/rbac.py` | Enforces 12 control-plane permissions and tenant boundaries across every governance endpoint. |
| **4. Rollout / Incident Stop** | `backend/app/flags.py` | Deterministic SHA-256 user bucketing (`0–99`), write gate (`agent_can_write`), persistent `< 1 ms` kill switch & rollback. |
| **5. Data Residency** | `backend/app/residency.py` | Pins `tenant_a → US (us-east)` and `tenant_b → EU (eu-central)`; rejects cross-region routing. |
| **6. Cost Governance** | `backend/app/budget.py` | Rejects non-positive/non-finite costs, warns at 80%, hard-stops before exceeding daily tenant USD cap. |
| **7. Tool Authorization** | `backend/app/authz.py`, `backend/app/tools.py` | Filters prompt tool list (`visible_tools()`), enforces deny-by-default scope checks before write-flag checks, strips spoofed `tenant_id`. |
| **8. Data Isolation & Policy** | `backend/app/tenancy.py` | Strict table/column/operator allowlists, bound SQLite parameters, mandatory `tenant_id = ?`, \$500 refund cap, no double refunds. |
| **9. Tamper-Evident Audit** | `backend/app/audit_chain.py` | Thread-safe SHA-256 canonical JSON hash chain + `.head.json` anchor detecting edits, truncations, and deletions. |

## 5. Production Deployment Topology

In production (`docker-compose.yml` + `docker-compose.prod.yml`):
- Only **Nginx (`frontend:8080`)** exposes a port to the host/load balancer.
- **FastAPI (`backend:8000`)** runs as non-root (`appuser`, UID `10001`), with `read_only: true` root filesystem, `/tmp` tmpfs, `no-new-privileges:true`, and a dedicated named volume mounted at `/app/backend/data`.
- `ENTERPRISE_ENV=prod` and `ENTERPRISE_DEMO_MODE=false` disable persona minting, tamper simulation, and audit chain resets.
- `ENTERPRISE_JWT_SECRET` and `CORS_ORIGINS` are mandatory environment variables (fail-fast if omitted).

## 6. Scaling Beyond Local Prototype

For multi-node horizontal scaling:
1. Replace SQLite (`enterprise.db`) with **PostgreSQL** with **Row-Level Security (RLS)** per tenant and regional read/write clusters (US & EU).
2. Replace `spend.json` and `flags.json` with **Redis** (atomic `INCRBYFLOAT` / Lua scripts) or PostgreSQL transactional tables.
3. Ship `audit_chain.jsonl` entries to append-only object storage (e.g., S3 Object Lock WORM) or a dedicated audit database with periodic external root-hash anchoring.
4. Plug a real LLM provider (e.g., OpenAI/Anthropic/Vertex via an adapter interface) behind `agent.py` while keeping all tool execution inside `tools.execute_tool()`.
