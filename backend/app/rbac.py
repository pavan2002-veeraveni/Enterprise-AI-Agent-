from dataclasses import dataclass
from typing import Any
from app.audit_chain import record
from app.authz import Principal


class RBACDenied(Exception):
    """Raised when a Principal lacks a required control-plane permission or tenant access."""
    pass


# Canonical permission identifiers
# --- Agent tool scopes (also checked strictly against JWT scopes in authz.py) ---
TICKETS_READ = "tickets:read"
TICKETS_WRITE = "tickets:write"
BILLING_WRITE = "billing:write"
DATA_EXPORT = "data:export"

TOOL_PERMISSIONS: frozenset[str] = frozenset({
    TICKETS_READ,
    TICKETS_WRITE,
    BILLING_WRITE,
    DATA_EXPORT,
})

# --- Control-plane API permissions ---
FLAGS_READ = "flags:read"
FLAGS_WRITE = "flags:write"
FLAGS_KILL_SWITCH = "flags:kill_switch"
FLAGS_ROLLBACK = "flags:rollback"
AUDIT_READ = "audit:read"
AUDIT_READ_ALL = "audit:read_all"
AUDIT_VERIFY = "audit:verify"
AUDIT_TAMPER_DEMO = "audit:tamper_demo"
AUDIT_RESET = "audit:reset"
BUDGET_READ = "budget:read"
BUDGET_RESET = "budget:reset"
RBAC_READ = "rbac:read"

CONTROL_PLANE_PERMISSIONS: frozenset[str] = frozenset({
    FLAGS_READ,
    FLAGS_WRITE,
    FLAGS_KILL_SWITCH,
    FLAGS_ROLLBACK,
    AUDIT_READ,
    AUDIT_READ_ALL,
    AUDIT_VERIFY,
    AUDIT_TAMPER_DEMO,
    AUDIT_RESET,
    BUDGET_READ,
    BUDGET_RESET,
    RBAC_READ,
})

ALL_PERMISSIONS: frozenset[str] = TOOL_PERMISSIONS | CONTROL_PLANE_PERMISSIONS


@dataclass(frozen=True)
class RoleDefinition:
    name: str
    description: str
    inherits: tuple[str, ...]
    direct_permissions: frozenset[str]


ROLE_DEFINITIONS: dict[str, RoleDefinition] = {
    "viewer": RoleDefinition(
        name="viewer",
        description="Read-only tenant user: lookup tickets and inspect own-tenant governance telemetry.",
        inherits=(),
        direct_permissions=frozenset({
            TICKETS_READ,
            FLAGS_READ,
            AUDIT_READ,
            AUDIT_VERIFY,
            BUDGET_READ,
            RBAC_READ,
        }),
    ),
    "support_agent": RoleDefinition(
        name="support_agent",
        description="Support tier: viewer privileges plus tagging tickets within their own tenant.",
        inherits=("viewer",),
        direct_permissions=frozenset({TICKETS_WRITE}),
    ),
    "platform_operator": RoleDefinition(
        name="platform_operator",
        description="Incident-response operator: manage rollout flags, kill switch, and rollback without billing or data export rights.",
        inherits=(),
        direct_permissions=frozenset({
            FLAGS_READ,
            FLAGS_WRITE,
            FLAGS_KILL_SWITCH,
            FLAGS_ROLLBACK,
            AUDIT_READ,
            AUDIT_VERIFY,
            BUDGET_READ,
            RBAC_READ,
        }),
    ),
    "security_auditor": RoleDefinition(
        name="security_auditor",
        description="Read-only compliance auditor: verify hash-chain integrity and inspect audit records across tenants.",
        inherits=(),
        direct_permissions=frozenset({
            TICKETS_READ,
            FLAGS_READ,
            AUDIT_READ,
            AUDIT_READ_ALL,
            AUDIT_VERIFY,
            BUDGET_READ,
            RBAC_READ,
        }),
    ),
    "billing_admin": RoleDefinition(
        name="billing_admin",
        description="Tenant administrator: full tenant tool access (refunds, exports) plus control-plane administration for their tenant.",
        inherits=("support_agent",),
        direct_permissions=frozenset({
            BILLING_WRITE,
            DATA_EXPORT,
            FLAGS_WRITE,
            FLAGS_KILL_SWITCH,
            FLAGS_ROLLBACK,
            AUDIT_TAMPER_DEMO,
            AUDIT_RESET,
            BUDGET_RESET,
        }),
    ),
}


def resolve_role_permissions(role_name: str, _visited: set[str] | None = None) -> frozenset[str]:
    """Resolve inherited + direct permissions for a single role. Unknown roles return empty set (deny-by-default)."""
    visited = _visited if _visited is not None else set()
    if role_name in visited:
        return frozenset()
    role = ROLE_DEFINITIONS.get(role_name)
    if role is None:
        return frozenset()
    visited.add(role_name)
    perms = set(role.direct_permissions)
    for parent in role.inherits:
        perms.update(resolve_role_permissions(parent, visited))
    return frozenset(perms)


def get_role_tool_scopes(roles: list[str] | frozenset[str]) -> list[str]:
    """Return sorted tool scopes granted by the given roles."""
    scopes: set[str] = set()
    for role in roles:
        scopes.update(resolve_role_permissions(role) & TOOL_PERMISSIONS)
    return sorted(scopes)


def resolve_control_plane_permissions(principal: Principal) -> frozenset[str]:
    """Resolve control-plane permissions from the caller's roles (deny-by-default for unknown roles)."""
    perms: set[str] = set()
    for role in principal.roles:
        perms.update(resolve_role_permissions(role) & CONTROL_PLANE_PERMISSIONS)
    # Allow explicit control-plane scopes carried in the JWT if recognized
    perms.update(principal.scopes & CONTROL_PLANE_PERMISSIONS)
    return frozenset(perms)


def resolve_effective_permissions(principal: Principal) -> frozenset[str]:
    """Effective permissions = JWT tool scopes (least privilege) + resolved control-plane permissions."""
    tool_scopes = principal.scopes & TOOL_PERMISSIONS
    return tool_scopes | resolve_control_plane_permissions(principal)


def has_permission(principal: Principal, permission: str) -> bool:
    """Check whether principal holds the specified tool or control-plane permission."""
    if permission not in ALL_PERMISSIONS:
        return False
    return permission in resolve_effective_permissions(principal)


def require_permission(principal: Principal, permission: str, action: str | None = None) -> None:
    """Enforce a permission check and audit any denial (deny-by-default)."""
    if has_permission(principal, permission):
        return
    reason = f"{principal.user_id} lacks required permission '{permission}'"
    if action:
        reason = f"{reason} for {action}"
    record({
        "event": "rbac_denied",
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "roles": sorted(principal.roles),
        "required_permission": permission,
        "action": action or permission,
        "reason": reason,
    })
    raise RBACDenied(reason)


def require_tenant_access(
    principal: Principal,
    target_tenant_id: str,
    allow_cross_tenant_permission: str | None = None,
    action: str = "tenant_resource",
) -> None:
    """Enforce strict tenant boundary unless caller holds an explicit cross-tenant permission."""
    if principal.tenant_id == target_tenant_id:
        return
    if allow_cross_tenant_permission and has_permission(principal, allow_cross_tenant_permission):
        return
    reason = f"Cross-tenant access denied: {principal.user_id} ({principal.tenant_id}) cannot access {target_tenant_id}"
    record({
        "event": "cross_tenant_denied",
        "user_id": principal.user_id,
        "tenant_id": principal.tenant_id,
        "target_tenant_id": target_tenant_id,
        "action": action,
        "reason": reason,
    })
    raise RBACDenied(reason)


def get_matrix() -> dict[str, Any]:
    """Return canonical RBAC role definitions and sorted permission matrix."""
    roles_out: list[dict[str, Any]] = []
    for role in ROLE_DEFINITIONS.values():
        resolved = resolve_role_permissions(role.name)
        roles_out.append({
            "name": role.name,
            "description": role.description,
            "inherits": list(role.inherits),
            "tool_permissions": sorted(resolved & TOOL_PERMISSIONS),
            "control_plane_permissions": sorted(resolved & CONTROL_PLANE_PERMISSIONS),
            "permissions": sorted(resolved),
        })
    return {
        "tool_permissions": sorted(TOOL_PERMISSIONS),
        "control_plane_permissions": sorted(CONTROL_PLANE_PERMISSIONS),
        "roles": roles_out,
    }
