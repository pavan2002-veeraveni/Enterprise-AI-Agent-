import pytest
from app import audit_chain, residency


def test_eu_and_us_residency_routing():
    eu = residency.resolve_endpoint("tenant_b", "EU")
    assert eu["region"] == "EU"
    assert "eu-central" in eu["endpoint_url"]

    us = residency.resolve_endpoint("tenant_a", "US")
    assert us["region"] == "US"
    assert "us-east" in us["endpoint_url"]


def test_invalid_region_raises_violation():
    with pytest.raises(residency.ResidencyViolation):
        residency.resolve_endpoint("tenant_b", "APAC")
    events = [r["event"] for r in audit_chain.read_all()]
    assert "residency_violation" in events


def test_tenant_region_mismatch_raises_violation():
    with pytest.raises(residency.ResidencyViolation, match="pinned to EU"):
        residency.resolve_endpoint("tenant_b", "US")
    with pytest.raises(residency.ResidencyViolation, match="pinned to US"):
        residency.resolve_endpoint("tenant_a", "EU")
