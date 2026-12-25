from typing import Any
from app.audit_chain import record
from app.authz import Denied, Principal, WRITE_TOOLS, check_access, guarded
from app import flags, tenancy


def _lookup_ticket(tenant_id: str, ticket_id: str | None = None) -> list[dict[str, Any]]:
    if ticket_id:
        return tenancy.query(tenant_id, "tickets", "id = ?", (ticket_id,))
    return tenancy.query(tenant_id, "tickets")


def _add_tag(tenant_id: str, ticket_id: str, tag: str) -> dict[str, Any]:
    return tenancy.update_ticket_tag(tenant_id, ticket_id, tag)


def _issue_refund(tenant_id: str, invoice_id: str) -> dict[str, Any]:
    return tenancy.refund_invoice(tenant_id, invoice_id)


def _export_data(tenant_id: str, table: str = "tickets") -> list[dict[str, Any]]:
    return tenancy.query(tenant_id, table)


RAW_TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "lookup_ticket": {
        "description": "Look up support tickets belonging to the caller's tenant.",
        "fn": guarded("lookup_ticket", _lookup_ticket),
        "scope": "tickets:read",
        "is_write": False,
    },
    "add_tag": {
        "description": "Add a triage tag to a ticket in the caller's tenant.",
        "fn": guarded("add_tag", _add_tag),
        "scope": "tickets:write",
        "is_write": True,
    },
    "issue_refund": {
        "description": "Issue a refund (up to $500) for an invoice in the caller's tenant.",
        "fn": guarded("issue_refund", _issue_refund),
        "scope": "billing:write",
        "is_write": True,
    },
    "export_data": {
        "description": "Export tenant-scoped records from an allowlisted table.",
        "fn": guarded("export_data", _export_data),
        "scope": "data:export",
        "is_write": False,
    },
}


def execute_tool(name: str, principal: Principal, **kwargs: Any) -> Any:
    """Enforce AuthZ scope FIRST (deny-by-default), then runtime write feature flag."""
    spec = RAW_TOOL_REGISTRY.get(name)
    if spec is None:
        # Still go through guarded() semantics so deny-by-default is audited
        return guarded(name, lambda **_: None)(principal, **kwargs)

    # Check scope BEFORE write flag so unauthorized callers always trigger authz_denied
    check_access(name, principal)

    if name in WRITE_TOOLS and not flags.can_write():
        record({
            "event": "write_flag_blocked",
            "user_id": principal.user_id,
            "tenant_id": principal.tenant_id,
            "tool": name,
        })
        raise Denied(f"Write tool '{name}' blocked: agent_can_write flag is disabled")

    return spec["fn"](principal, **kwargs)
