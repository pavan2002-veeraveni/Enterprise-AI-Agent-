import os
from typing import Any
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from app import agent, audit_chain, auth, budget, flags, rbac, residency

app = FastAPI(title="Enterprise Agentic AI — Topic 12", version="1.0.0")

_default_origins = [
    "http://localhost:5173",
    "http://localhost:5174",
    "http://localhost:5175",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:5174",
    "http://127.0.0.1:5175",
]
_env_origins = os.environ.get("CORS_ORIGINS", "")
_allowed_origins = [o.strip() for o in _env_origins.split(",") if o.strip()] or _default_origins

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


class TokenRequest(BaseModel):
    persona_id: str


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    estimated_cost_usd: float = Field(default=0.05, gt=0, le=100, allow_inf_nan=False)


class FlagsUpdateRequest(BaseModel):
    agent_enabled: bool | None = None
    agent_can_write: bool | None = None
    rollout_pct: int | None = Field(default=None, ge=0, le=100)


class TamperRequest(BaseModel):
    line_number: int = Field(default=1, ge=1)


def _require_principal(authorization: str | None) -> auth.Principal:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer JWT token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        return auth.decode_token(token)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc))


def _enforce_permission(principal: auth.Principal, permission: str, action: str) -> None:
    try:
        rbac.require_permission(principal, permission, action=action)
    except rbac.RBACDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc))


def _enforce_tenant(
    principal: auth.Principal,
    tenant_id: str,
    action: str,
    allow_cross_tenant_permission: str | None = None,
) -> None:
    try:
        rbac.require_tenant_access(
            principal,
            tenant_id,
            allow_cross_tenant_permission=allow_cross_tenant_permission,
            action=action,
        )
    except rbac.RBACDenied as exc:
        raise HTTPException(status_code=403, detail=str(exc))


def _require_demo_mode() -> None:
    if not auth.DEMO_MODE:
        raise HTTPException(status_code=403, detail="Endpoint disabled outside DEMO_MODE")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/auth/personas")
def list_personas() -> list[dict[str, Any]]:
    _require_demo_mode()
    return list(auth.PERSONAS.values())


@app.post("/api/auth/token")
def mint_token(req: TokenRequest) -> dict[str, Any]:
    _require_demo_mode()
    persona = auth.PERSONAS.get(req.persona_id)
    if not persona:
        raise HTTPException(status_code=404, detail="Unknown persona")
    token = auth.create_token(persona)
    principal = auth.decode_token(token)
    prompt, tools = agent.build_system_prompt(principal)
    region = principal.region.upper()
    endpoint = residency.REGION_ENDPOINTS.get(region)
    return {
        "token": token,
        "principal": persona,
        "permissions": sorted(rbac.resolve_effective_permissions(principal)),
        "visible_tools": tools,
        "system_prompt": prompt,
        "residency": {"region": region, "endpoint_url": endpoint} if endpoint else None,
    }


@app.get("/api/rbac/matrix")
def rbac_matrix(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.RBAC_READ, action="GET /api/rbac/matrix")
    matrix = rbac.get_matrix()
    matrix["caller"] = {
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "roles": sorted(principal.roles),
        "effective_permissions": sorted(rbac.resolve_effective_permissions(principal)),
    }
    return matrix


@app.post("/api/agent/chat")
def chat(req: ChatRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    return agent.run_agent(principal, req.message, estimated_cost_usd=req.estimated_cost_usd)


@app.get("/api/audit/logs")
def get_audit_logs(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.AUDIT_READ, action="GET /api/audit/logs")
    logs = audit_chain.read_all()
    ok, bad_line = audit_chain.verify_chain()
    can_read_all = rbac.has_permission(principal, rbac.AUDIT_READ_ALL)
    can_see_global = rbac.has_permission(principal, rbac.FLAGS_WRITE)
    if can_read_all:
        visible = logs
    else:
        visible = [
            entry
            for entry in logs
            if entry.get("tenant_id") == principal.tenant_id or (can_see_global and "tenant_id" not in entry)
        ]
    return {
        "valid": ok,
        "corrupted_line": bad_line,
        "total_count": len(logs),
        "count": len(visible),
        "scope": "all_tenants" if can_read_all else principal.tenant_id,
        "logs": visible[-50:],
    }


@app.post("/api/audit/verify")
def verify_audit(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.AUDIT_VERIFY, action="POST /api/audit/verify")
    ok, bad_line = audit_chain.verify_chain()
    return {"valid": ok, "corrupted_line": bad_line}


@app.post("/api/audit/simulate-tamper")
def tamper_audit(req: TamperRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _require_demo_mode()
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.AUDIT_TAMPER_DEMO, action="POST /api/audit/simulate-tamper")
    mutated = audit_chain.simulate_tamper(req.line_number)
    ok, bad_line = audit_chain.verify_chain()
    return {"mutated": mutated, "valid": ok, "corrupted_line": bad_line}


@app.post("/api/audit/reset")
def reset_audit(authorization: str | None = Header(default=None)) -> dict[str, str]:
    _require_demo_mode()
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.AUDIT_RESET, action="POST /api/audit/reset")
    audit_chain.reset_chain()
    return {"status": "reset"}


@app.get("/api/budget/{tenant_id}")
def budget_status(tenant_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.BUDGET_READ, action=f"GET /api/budget/{tenant_id}")
    _enforce_tenant(principal, tenant_id, action=f"GET /api/budget/{tenant_id}")
    return budget.get_status(tenant_id)


@app.post("/api/budget/{tenant_id}/reset")
def budget_reset(tenant_id: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.BUDGET_RESET, action=f"POST /api/budget/{tenant_id}/reset")
    _enforce_tenant(principal, tenant_id, action=f"POST /api/budget/{tenant_id}/reset")
    budget.reset_spend(tenant_id)
    return budget.get_status(tenant_id)


@app.get("/api/flags")
def get_flags(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.FLAGS_READ, action="GET /api/flags")
    return dict(flags.FLAGS)


@app.post("/api/flags")
def set_flags(req: FlagsUpdateRequest, authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.FLAGS_WRITE, action="POST /api/flags")
    try:
        return flags.update_flags(req.model_dump(), actor=principal.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/flags/kill-switch")
def trigger_kill_switch(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.FLAGS_KILL_SWITCH, action="POST /api/flags/kill-switch")
    return flags.kill_switch(actor=principal.user_id)


@app.post("/api/flags/rollback")
def trigger_rollback(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    principal = _require_principal(authorization)
    _enforce_permission(principal, rbac.FLAGS_ROLLBACK, action="POST /api/flags/rollback")
    return flags.rollback(actor=principal.user_id)
