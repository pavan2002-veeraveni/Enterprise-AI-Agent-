import pytest
from fastapi.testclient import TestClient
from app import audit_chain, auth, rbac
from app.authz import Principal
from app.main import app

client = TestClient(app)


def _header(persona_id: str) -> dict[str, str]:
    tok = client.post("/api/auth/token", json={"persona_id": persona_id}).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_role_inheritance_and_deny_by_default():
    assert rbac.resolve_role_permissions("unknown_role") == frozenset()
    viewer = rbac.resolve_role_permissions("viewer")
    support = rbac.resolve_role_permissions("support_agent")
    admin = rbac.resolve_role_permissions("billing_admin")

    assert viewer.issubset(support)
    assert support.issubset(admin)
    assert rbac.TICKETS_WRITE in support
    assert rbac.TICKETS_WRITE not in viewer
    assert rbac.BILLING_WRITE in admin
    assert rbac.DATA_EXPORT in admin


def test_require_permission_audits_rbac_denied():
    viewer = Principal("bob@tenant_a", "tenant_a", frozenset({"viewer"}), frozenset({rbac.TICKETS_READ}))
    with pytest.raises(rbac.RBACDenied, match="lacks required permission"):
        rbac.require_permission(viewer, rbac.FLAGS_KILL_SWITCH, action="POST /api/flags/kill-switch")
    events = audit_chain.read_all()
    assert events[-1]["event"] == "rbac_denied"
    assert events[-1]["required_permission"] == rbac.FLAGS_KILL_SWITCH


def test_unknown_permission_denied():
    admin = Principal("admin@tenant_a", "tenant_a", frozenset({"billing_admin"}), frozenset({rbac.TICKETS_READ}))
    assert rbac.has_permission(admin, "nuclear:launch") is False


def test_platform_operator_separation_of_duties():
    ops_h = _header("ops@tenant_a")
    # Operator CAN manage flags, kill switch, and rollback
    assert client.post("/api/flags", json={"rollout_pct": 25}, headers=ops_h).status_code == 200
    assert client.post("/api/flags/kill-switch", headers=ops_h).status_code == 200
    assert client.post("/api/flags/rollback", headers=ops_h).status_code == 200

    # Operator CANNOT reset budget, tamper audit, or reset audit
    assert client.post("/api/budget/tenant_a/reset", headers=ops_h).status_code == 403
    assert client.post("/api/audit/simulate-tamper", json={"line_number": 1}, headers=ops_h).status_code == 403
    assert client.post("/api/audit/reset", headers=ops_h).status_code == 403


def test_security_auditor_read_only_cross_tenant_audit():
    alice_h = _header("alice@tenant_a")
    auditor_h = _header("auditor@tenant_b")

    # Generate tenant_a audit record
    client.post("/api/agent/chat", json={"message": "Lookup ticket T-1001"}, headers=alice_h)

    # Auditor CAN inspect audit logs across tenants and verify chain
    logs = client.get("/api/audit/logs", headers=auditor_h)
    assert logs.status_code == 200
    assert logs.json()["scope"] == "all_tenants"
    assert any(e.get("tenant_id") == "tenant_a" for e in logs.json()["logs"])
    assert client.post("/api/audit/verify", headers=auditor_h).status_code == 200

    # Auditor CANNOT mutate flags, tamper audit, or read tenant_a budget
    assert client.post("/api/flags/kill-switch", headers=auditor_h).status_code == 403
    assert client.post("/api/audit/simulate-tamper", json={"line_number": 1}, headers=auditor_h).status_code == 403
    assert client.get("/api/budget/tenant_a", headers=auditor_h).status_code == 403


def test_rbac_matrix_endpoint():
    h = _header("alice@tenant_a")
    res = client.get("/api/rbac/matrix", headers=h)
    assert res.status_code == 200
    data = res.json()
    role_names = {r["name"] for r in data["roles"]}
    assert role_names == {"viewer", "support_agent", "platform_operator", "security_auditor", "billing_admin"}
    assert data["caller"]["user_id"] == "alice@tenant_a"
    assert rbac.TICKETS_WRITE in data["caller"]["effective_permissions"]
    assert rbac.BILLING_WRITE not in data["caller"]["effective_permissions"]
