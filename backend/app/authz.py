from dataclasses import dataclass
from typing import Any, Callable
from app.audit_chain import record


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    roles: frozenset[str]
    scopes: frozenset[str]
    region: str = "US"


class Denied(Exception):
    """Raised when a Principal lacks required scope or a tool has no declared scope."""
    pass


REQUIRED_SCOPE: dict[str, str] = {
    "lookup_ticket": "tickets:read",
    "add_tag": "tickets:write",
    "issue_refund": "billing:write",
    "export_data": "data:export",
}

WRITE_TOOLS: frozenset[str] = frozenset({"add_tag", "issue_refund"})


def check_access(name: str, principal: Principal) -> str:
    """Validate tool declaration and caller scope, auditing any denial.

    Returns the required scope string if permitted; raises Denied otherwise.
    """
    if not principal.tenant_id or not principal.user_id:
        record({
            "event": "authz_denied",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "tool": name,
            "reason": "invalid principal identity",
        })
        raise Denied("invalid principal identity")

    need = REQUIRED_SCOPE.get(name)
    if need is None:
        record({
            "event": "authz_denied",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "tool": name,
            "reason": f"tool {name} has no declared scope",
        })
        raise Denied(f"tool {name} has no declared scope")

    if need not in principal.scopes:
        record({
            "event": "authz_denied",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "tool": name,
            "required_scope": need,
            "reason": f"{principal.user_id} lacks {need} for {name}",
        })
        raise Denied(f"{principal.user_id} lacks {need} for {name}")

    return need


def guarded(name: str, fn: Callable) -> Callable:
    """Wrap a tool function so every invocation enforces caller scope and tenant binding."""
    def wrapper(principal: Principal, **kwargs: Any) -> Any:
        need = check_access(name, principal)

        # Strip any caller/LLM-supplied tenant_id to prevent cross-tenant spoofing
        kwargs.pop("tenant_id", None)

        record({
            "event": "authz_allowed",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "tool": name,
            "scope": need,
        })
        return fn(tenant_id=principal.tenant_id, **kwargs)

    wrapper.__name__ = f"guarded_{name}"
    return wrapper


def visible_tools(principal: Principal, registry: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Filter tool registry so the model never sees tools the caller cannot use."""
    return {
        name: spec
        for name, spec in registry.items()
        if REQUIRED_SCOPE.get(name) in principal.scopes
    }
