from typing import Any
from app.audit_chain import record

REGION_ENDPOINTS: dict[str, str] = {
    "US": "https://us-east.model-gateway.internal/v1/chat",
    "EU": "https://eu-central.model-gateway.internal/v1/chat",
}

TENANT_REGIONS: dict[str, str] = {
    "tenant_a": "US",
    "tenant_b": "EU",
}


class ResidencyViolation(Exception):
    """Raised if a tenant request violates data-residency routing guarantees."""
    pass


def resolve_endpoint(tenant_id: str, region: str) -> dict[str, Any]:
    normalized = region.upper().strip() if isinstance(region, str) else ""
    endpoint = REGION_ENDPOINTS.get(normalized)
    if endpoint is None:
        record({
            "event": "residency_violation",
            "tenant_id": tenant_id,
            "requested_region": region,
            "reason": f"unsupported region '{region}'",
        })
        raise ResidencyViolation(f"Unsupported residency region '{region}' for tenant {tenant_id}")

    bound_region = TENANT_REGIONS.get(tenant_id)
    if bound_region is not None and normalized != bound_region:
        record({
            "event": "residency_violation",
            "tenant_id": tenant_id,
            "requested_region": normalized,
            "expected_region": bound_region,
            "reason": f"tenant {tenant_id} is pinned to {bound_region}, cannot route to {normalized}",
        })
        raise ResidencyViolation(
            f"Residency violation: tenant {tenant_id} is pinned to {bound_region} and cannot route to {normalized}"
        )

    # Hard invariant: EU tenants MUST ONLY hit eu-central endpoints
    if normalized == "EU" and "eu-central" not in endpoint:
        record({
            "event": "residency_violation",
            "tenant_id": tenant_id,
            "requested_region": normalized,
            "endpoint_url": endpoint,
            "reason": "EU tenant cannot route to non-EU endpoint",
        })
        raise ResidencyViolation(f"EU tenant {tenant_id} cannot be routed to non-EU endpoint {endpoint}")

    record({
        "event": "residency_routed",
        "tenant_id": tenant_id,
        "residency_region": normalized,
        "endpoint_url": endpoint,
    })
    return {"region": normalized, "endpoint_url": endpoint}
