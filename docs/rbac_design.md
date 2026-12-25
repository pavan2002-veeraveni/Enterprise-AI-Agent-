# Role-Based Access Control (RBAC) Design

## 1. Design Goals

- **Centralized Policy Definition:** Single source of truth in `backend/app/rbac.py` shared by API enforcement, JWT persona minting, audit logging, and the React Governance Console.
- **Least Privilege & Separation of Duties:** Operational incident response (`platform_operator`) is separated from billing/data exports (`billing_admin`) and compliance auditing (`security_auditor`).
- **Deny-by-Default:** Unknown roles, unknown permissions, and undeclared tools always deny and write a tamper-evident audit event (`rbac_denied`, `authz_denied`, or `cross_tenant_denied`).
- **Tenant Isolation by Default:** Every permission is scoped to the caller's `tenant_id` unless explicitly granted `audit:read_all` (read-only compliance role).

## 2. Role Hierarchy

```mermaid
flowchart TD
    V["viewer<br/>(tickets:read + own-tenant read-only)"]
    SA["support_agent<br/>(+ tickets:write)"]
    BA["billing_admin<br/>(+ billing:write, data:export, flags/budget/audit admin)"]
    PO["platform_operator<br/>(flags, kill switch, rollback, read-only audit/budget)"]
    AU["security_auditor<br/>(tickets:read, cross-tenant audit read & verify)"]

    V --> SA --> BA
```

## 3. Canonical Permission Matrix

### A. Agent Tool Permissions (Checked against JWT `scopes` in `authz.py`)

| Role | `tickets:read`<br/>(`lookup_ticket`) | `tickets:write`<br/>(`add_tag`*) | `billing:write`<br/>(`issue_refund`*) | `data:export`<br/>(`export_data`) |
| :--- | :---: | :---: | :---: | :---: |
| `viewer` | Allow | Deny | Deny | Deny |
| `support_agent` | Allow | Allow* | Deny | Deny |
| `platform_operator` | Deny | Deny | Deny | Deny |
| `security_auditor` | Allow | Deny | Deny | Deny |
| `billing_admin` | Allow | Allow* | Allow* | Allow |

*\*Write tools additionally require `FLAGS["agent_can_write"] == true`. Scope checks run **before** flag checks so unauthorized callers always log `authz_denied`.*

### B. Control-Plane API Permissions (Resolved in `rbac.py`)

| Permission | Endpoint(s) | `viewer` | `support_agent` | `platform_operator` | `security_auditor` | `billing_admin` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `flags:read` | `GET /api/flags` | Allow | Allow | Allow | Allow | Allow |
| `flags:write` | `POST /api/flags` | Deny | Deny | Allow | Deny | Allow |
| `flags:kill_switch` | `POST /api/flags/kill-switch` | Deny | Deny | Allow | Deny | Allow |
| `flags:rollback` | `POST /api/flags/rollback` | Deny | Deny | Allow | Deny | Allow |
| `audit:read` | `GET /api/audit/logs` (own tenant) | Allow | Allow | Allow | Allow | Allow |
| `audit:read_all` | `GET /api/audit/logs` (all tenants) | Deny | Deny | Deny | Allow | Deny |
| `audit:verify` | `POST /api/audit/verify` | Allow | Allow | Allow | Allow | Allow |
| `audit:tamper_demo` | `POST /api/audit/simulate-tamper`† | Deny | Deny | Deny | Deny | Allow |
| `audit:reset` | `POST /api/audit/reset`† | Deny | Deny | Deny | Deny | Allow |
| `budget:read` | `GET /api/budget/{tenant_id}`‡ | Allow | Allow | Allow | Allow | Allow |
| `budget:reset` | `POST /api/budget/{tenant_id}/reset`‡ | Deny | Deny | Deny | Deny | Allow |
| `rbac:read` | `GET /api/rbac/matrix` | Allow | Allow | Allow | Allow | Allow |

*† Also requires `ENTERPRISE_DEMO_MODE=true` (disabled in production).*  
*‡ Strictly tenant-scoped: `principal.tenant_id == tenant_id`.*

## 4. JWT Claim Structure

```json
{
  "sub": "ops@tenant_a",
  "tenant_id": "tenant_a",
  "roles": ["platform_operator"],
  "scopes": [],
  "region": "US",
  "iat": 1798199000,
  "exp": 1798202600
}
```

### Dual-Layer Scope vs. Role Resolution
- **Agent tools (`authz.py`):** Checked strictly against `principal.scopes` carried in the JWT, preserving least privilege even if a token was intentionally minted with narrower scopes than its role.
- **Control-plane APIs (`rbac.py`):** Resolved from `principal.roles` via `ROLE_DEFINITIONS` (plus any explicit control-plane permission present in `principal.scopes`). Unknown roles resolve to `frozenset()`.

## 5. Audit Events Emitted by RBAC / AuthZ

| Event | Trigger |
| :--- | :--- |
| `authz_allowed` | Tool execution authorized by scope check. |
| `authz_denied` | Undeclared tool or missing JWT tool scope. |
| `write_flag_blocked` | Authorized write tool blocked because `agent_can_write == false`. |
| `rbac_denied` | Control-plane route called without required RBAC permission. |
| `cross_tenant_denied` | Caller attempted to read or reset another tenant's resource. |

## 6. Demo Personas

| Persona ID | Tenant | Region | Role | Primary Use Case |
| :--- | :--- | :--- | :--- | :--- |
| `alice@tenant_a` | `tenant_a` | `US` | `support_agent` | Ticket lookup & tagging. |
| `bob@tenant_a` | `tenant_a` | `US` | `viewer` | Read-only user & `issue_refund` denial demo. |
| `admin@tenant_a` | `tenant_a` | `US` | `billing_admin` | Full tenant tool & control-plane admin. |
| `ops@tenant_a` | `tenant_a` | `US` | `platform_operator` | Kill switch, rollback & rollout control (no billing/exports). |
| `hans@tenant_b` | `tenant_b` | `EU` | `support_agent` | EU residency routing & cross-tenant isolation demo. |
| `auditor@tenant_b` | `tenant_b` | `EU` | `security_auditor` | Read-only cross-tenant audit verification. |

## 7. Adding a New Role or Permission

1. Add the permission constant to `TOOL_PERMISSIONS` or `CONTROL_PLANE_PERMISSIONS` in `backend/app/rbac.py`.
2. Add or update the `RoleDefinition` entry in `ROLE_DEFINITIONS`.
3. If the permission guards a new FastAPI route, call `_enforce_permission(principal, rbac.<PERM>, action=...)`.
4. If it guards a new agent tool, register it in `authz.REQUIRED_SCOPE` and `tools.RAW_TOOL_REGISTRY`.
5. Add positive and negative tests in `backend/tests/test_rbac.py` and/or `backend/tests/test_authz.py`.
6. Update `docs/permission_matrix.md` and `docs/rbac_design.md`. The Governance Console UI updates automatically from `GET /api/rbac/matrix`.
