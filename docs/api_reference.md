# REST API Reference

Base URL:
- **Local Dev (via Vite proxy):** `http://localhost:5173/api` (or port printed by Vite)
- **Local Backend Direct:** `http://127.0.0.1:8000/api`
- **Docker Compose:** `http://localhost:8080/api`
- **Interactive OpenAPI Docs:** `http://127.0.0.1:8000/docs`

All protected endpoints require the HTTP header:
```http
Authorization: Bearer <HS256_JWT>
```

---

## Endpoint Summary

| Method | Path | Auth | RBAC Permission | Tenant Scope | Demo Mode Only |
| :--- | :--- | :---: | :--- | :---: | :---: |
| `GET` | `/api/health` | Public | — | — | No |
| `GET` | `/api/auth/personas` | Public | — | — | **Yes** |
| `POST` | `/api/auth/token` | Public | — | — | **Yes** |
| `GET` | `/api/rbac/matrix` | JWT | `rbac:read` | Caller info | No |
| `POST` | `/api/agent/chat` | JWT | Tool scopes per call | Caller tenant | No |
| `GET` | `/api/audit/logs` | JWT | `audit:read` (`audit:read_all` for all) | Own tenant / All | No |
| `POST` | `/api/audit/verify` | JWT | `audit:verify` | Global chain | No |
| `POST` | `/api/audit/simulate-tamper` | JWT | `audit:tamper_demo` | Global chain | **Yes** |
| `POST` | `/api/audit/reset` | JWT | `audit:reset` | Global chain | **Yes** |
| `GET` | `/api/budget/{tenant_id}` | JWT | `budget:read` | `principal.tenant_id == tenant_id` | No |
| `POST` | `/api/budget/{tenant_id}/reset` | JWT | `budget:reset` | `principal.tenant_id == tenant_id` | No |
| `GET` | `/api/flags` | JWT | `flags:read` | Global | No |
| `POST` | `/api/flags` | JWT | `flags:write` | Global | No |
| `POST` | `/api/flags/kill-switch` | JWT | `flags:kill_switch` | Global | No |
| `POST` | `/api/flags/rollback` | JWT | `flags:rollback` | Global | No |

---

## Detailed Endpoints

### `GET /api/health`
Returns liveness status.
```json
{ "status": "ok" }
```

### `POST /api/auth/token` *(Demo Mode only)*
Mints an HS256 JWT for a configured demo persona.

Request:
```json
{ "persona_id": "alice@tenant_a" }
```
Response (`200 OK`):
```json
{
  "token": "<jwt>",
  "principal": { "user_id": "alice@tenant_a", "tenant_id": "tenant_a", "roles": ["support_agent"], "scopes": ["tickets:read", "tickets:write"], "region": "US", "label": "..." },
  "permissions": ["audit:read", "audit:verify", "budget:read", "flags:read", "rbac:read", "tickets:read", "tickets:write"],
  "visible_tools": ["add_tag", "lookup_ticket"],
  "system_prompt": "...",
  "residency": { "region": "US", "endpoint_url": "https://us-east.model-gateway.internal/v1/chat" }
}
```
Errors: `403` when `ENTERPRISE_DEMO_MODE=false`, `404` for unknown `persona_id`.

### `GET /api/rbac/matrix`
Returns the canonical RBAC role definitions, permission lists, and the caller's resolved permissions.

### `POST /api/agent/chat`
Executes one governed Reason → Act → Observe turn.

Request:
```json
{
  "message": "Lookup ticket T-1001",
  "estimated_cost_usd": 0.05
}
```
Validation:
- `message`: length `1..2000`
- `estimated_cost_usd`: finite float, `0 < value <= 100` (`422` otherwise)

Possible `status` values in `200 OK` JSON response:
- `"ok"` — Tool executed or conversational reply returned.
- `"denied"` — AuthZ denial (`authz_denied`), write-flag block (`write_flag_blocked`), missing record (`LookupError`), or policy denial (e.g., refund > \$500).
- `"refused"` — Cross-tenant prompt injection refused.
- `"blocked"` — Kill switch active or user outside `rollout_pct`.
- `"budget_exceeded"` — Daily USD cap would be exceeded (`budget_hard_stop`).
- `"residency_violation"` — Unsupported region or tenant-region mismatch.

### `GET /api/audit/logs`
Returns up to the latest 50 visible records plus full chain validity (`valid`, `corrupted_line`, `total_count`, `count`, `scope`). Non-auditors only receive records matching their own `tenant_id` (operators/admins with `flags:write` also see global system flag events without `tenant_id`).

### `POST /api/audit/verify`
Runs full SHA-256 hash-chain + `.head.json` anchor verification.
```json
{ "valid": true, "corrupted_line": 0 }
```

### `POST /api/audit/simulate-tamper` *(Demo Mode + `audit:tamper_demo`)*
Request: `{ "line_number": 1 }` (`>= 1`).  
Response: `{ "mutated": true, "valid": false, "corrupted_line": 1 }`.

### `POST /api/flags` *(`flags:write`)*
Request (all fields optional):
```json
{
  "agent_enabled": true,
  "agent_can_write": false,
  "rollout_pct": 10
}
```
`rollout_pct` must be an integer `0..100`. Persists atomically to `flags.json`.

### `POST /api/flags/kill-switch` *(`flags:kill_switch`)*
Sets `agent_enabled=false` and `agent_can_write=false`, persists atomically, logs `kill_switch_activated` with `actor=principal.user_id` and `elapsed_ms`.

### `POST /api/flags/rollback` *(`flags:rollback`)*
Reverts to `PREVIOUS_STABLE_FLAGS` (`v1.1.0-safe`), persists atomically, logs `rollback_completed`.

### `GET /api/budget/{tenant_id}` & `POST /api/budget/{tenant_id}/reset`
Strictly tenant-scoped (`403` if caller's `tenant_id` differs). `reset` requires `budget:reset`.

---

## Common HTTP Error Codes

| Code | Meaning |
| :--- | :--- |
| `401 Unauthorized` | Missing, malformed, wrong-algorithm, tampered, or expired Bearer JWT. |
| `403 Forbidden` | Missing RBAC permission, cross-tenant resource access, or demo endpoint called in prod mode. |
| `404 Not Found` | Unknown persona ID. |
| `422 Unprocessable Entity` | Request schema validation failed (e.g., negative cost, `rollout_pct > 100`). |

## Example `curl` Smoke Test

```bash
TOKEN=$(curl -s -X POST http://localhost:8080/api/auth/token \
  -H "Content-Type: application/json" \
  -d '{"persona_id":"admin@tenant_a"}' | python -c "import sys,json; print(json.load(sys.stdin)['token'])")

curl -s http://localhost:8080/api/flags -H "Authorization: Bearer $TOKEN"
curl -s -X POST http://localhost:8080/api/audit/verify -H "Authorization: Bearer $TOKEN"
```
