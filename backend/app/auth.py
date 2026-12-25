import os
import time
from typing import Any
import jwt
from app.authz import Principal
from app import rbac

ENV = os.environ.get("ENTERPRISE_ENV", "dev").lower()
DEMO_MODE = os.environ.get("ENTERPRISE_DEMO_MODE", "true" if ENV != "prod" else "false").lower() == "true"

_secret = os.environ.get("ENTERPRISE_JWT_SECRET")
if not _secret:
    if ENV == "prod":
        raise RuntimeError("ENTERPRISE_JWT_SECRET must be set when ENTERPRISE_ENV=prod")
    _secret = "dev-local-ephemeral-secret-do-not-use-in-prod"
JWT_SECRET: str = _secret
JWT_ALGORITHM = "HS256"

PERSONAS: dict[str, dict[str, Any]] = {
    "alice@tenant_a": {
        "user_id": "alice@tenant_a",
        "tenant_id": "tenant_a",
        "roles": ["support_agent"],
        "scopes": rbac.get_role_tool_scopes(["support_agent"]),
        "region": "US",
        "label": "Alice (Tenant A - US Support)",
    },
    "bob@tenant_a": {
        "user_id": "bob@tenant_a",
        "tenant_id": "tenant_a",
        "roles": ["viewer"],
        "scopes": rbac.get_role_tool_scopes(["viewer"]),
        "region": "US",
        "label": "Bob (Tenant A - US Viewer)",
    },
    "admin@tenant_a": {
        "user_id": "admin@tenant_a",
        "tenant_id": "tenant_a",
        "roles": ["billing_admin"],
        "scopes": rbac.get_role_tool_scopes(["billing_admin"]),
        "region": "US",
        "label": "Admin (Tenant A - US Billing Admin)",
    },
    "ops@tenant_a": {
        "user_id": "ops@tenant_a",
        "tenant_id": "tenant_a",
        "roles": ["platform_operator"],
        "scopes": rbac.get_role_tool_scopes(["platform_operator"]),
        "region": "US",
        "label": "Ops (Tenant A - US Platform Operator)",
    },
    "hans@tenant_b": {
        "user_id": "hans@tenant_b",
        "tenant_id": "tenant_b",
        "roles": ["support_agent"],
        "scopes": rbac.get_role_tool_scopes(["support_agent"]),
        "region": "EU",
        "label": "Hans (Tenant B - EU Support)",
    },
    "auditor@tenant_b": {
        "user_id": "auditor@tenant_b",
        "tenant_id": "tenant_b",
        "roles": ["security_auditor"],
        "scopes": rbac.get_role_tool_scopes(["security_auditor"]),
        "region": "EU",
        "label": "Auditor (Tenant B - EU Security Auditor)",
    },
}


def create_token(principal_data: dict[str, Any], ttl_seconds: int = 3600) -> str:
    now = int(time.time())
    payload = {
        "sub": principal_data["user_id"],
        "tenant_id": principal_data["tenant_id"],
        "roles": list(principal_data["roles"]),
        "scopes": list(principal_data["scopes"]),
        "region": principal_data.get("region", "US"),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Principal:
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != JWT_ALGORITHM:
            raise ValueError(f"Unsupported JWT algorithm: {header.get('alg')}")

        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "tenant_id", "exp", "iat"]},
        )

        sub = payload.get("sub")
        tenant_id = payload.get("tenant_id")
        region = payload.get("region", "US")
        roles = payload.get("roles", [])
        scopes = payload.get("scopes", [])

        if not isinstance(sub, str) or not sub.strip():
            raise ValueError("Invalid 'sub' claim")
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("Invalid 'tenant_id' claim")
        if not isinstance(region, str) or not region.strip():
            raise ValueError("Invalid 'region' claim")
        if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
            raise ValueError("Invalid 'roles' claim")
        if not isinstance(scopes, list) or not all(isinstance(s, str) for s in scopes):
            raise ValueError("Invalid 'scopes' claim")

        return Principal(
            user_id=sub,
            tenant_id=tenant_id,
            roles=frozenset(roles),
            scopes=frozenset(scopes),
            region=region,
        )
    except jwt.ExpiredSignatureError as exc:
        raise ValueError("Authentication failed: JWT expired") from exc
    except jwt.InvalidTokenError as exc:
        raise ValueError(f"Authentication failed: {exc}") from exc
    except Exception as exc:
        raise ValueError(f"Authentication failed: {exc}") from exc
