import time
import jwt
from fastapi.testclient import TestClient
from app import auth
from app.main import app

client = TestClient(app)


def _auth_header(persona_id: str) -> dict[str, str]:
    res = client.post("/api/auth/token", json={"persona_id": persona_id})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_health_public():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_control_plane_requires_auth():
    assert client.get("/api/flags").status_code == 401
    assert client.post("/api/flags/kill-switch").status_code == 401
    assert client.post("/api/flags/rollback").status_code == 401
    assert client.get("/api/audit/logs").status_code == 401
    assert client.post("/api/audit/verify").status_code == 401
    assert client.post("/api/audit/simulate-tamper", json={"line_number": 1}).status_code == 401
    assert client.post("/api/audit/reset").status_code == 401
    assert client.get("/api/budget/tenant_a").status_code == 401
    assert client.post("/api/budget/tenant_a/reset").status_code == 401


def test_jwt_tampered_and_expired_rejected():
    valid = auth.create_token(auth.PERSONAS["alice@tenant_a"])
    tampered = valid[:-2] + ("AA" if valid[-2:] != "AA" else "BB")
    res = client.post("/api/agent/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {tampered}"})
    assert res.status_code == 401

    expired = auth.create_token(auth.PERSONAS["alice@tenant_a"], ttl_seconds=-10)
    res2 = client.post("/api/agent/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {expired}"})
    assert res2.status_code == 401

    none_alg = jwt.encode(
        {"sub": "admin@tenant_a", "tenant_id": "tenant_a", "iat": int(time.time()), "exp": int(time.time()) + 300},
        key="",
        algorithm="none",
    )
    res3 = client.post("/api/agent/chat", json={"message": "hi"}, headers={"Authorization": f"Bearer {none_alg}"})
    assert res3.status_code == 401


def test_rbac_and_tenant_isolation_on_api():
    viewer_h = _auth_header("bob@tenant_a")
    hans_h = _auth_header("hans@tenant_b")
    admin_h = _auth_header("admin@tenant_a")

    # Viewer cannot mutate flags, kill switch, rollback, tamper, reset audit, or reset budget
    assert client.post("/api/flags", json={"rollout_pct": 50}, headers=viewer_h).status_code == 403
    assert client.post("/api/flags/kill-switch", headers=viewer_h).status_code == 403
    assert client.post("/api/flags/rollback", headers=viewer_h).status_code == 403
    assert client.post("/api/audit/simulate-tamper", json={"line_number": 1}, headers=viewer_h).status_code == 403
    assert client.post("/api/audit/reset", headers=viewer_h).status_code == 403
    assert client.post("/api/budget/tenant_a/reset", headers=viewer_h).status_code == 403

    # Cross-tenant budget access blocked
    assert client.get("/api/budget/tenant_a", headers=hans_h).status_code == 403
    assert client.get("/api/budget/tenant_b", headers=admin_h).status_code == 403

    # Admin can manage flags & verify audit chain
    res = client.post("/api/flags", json={"rollout_pct": 50}, headers=admin_h)
    assert res.status_code == 200
    assert res.json()["rollout_pct"] == 50

    ks = client.post("/api/flags/kill-switch", headers=admin_h)
    assert ks.status_code == 200
    assert ks.json()["flags"]["agent_enabled"] is False

    # Audit logs scoped to tenant_b do not leak tenant_a events
    client.post("/api/agent/chat", json={"message": "Lookup ticket T-1001"}, headers=viewer_h)
    hans_logs = client.get("/api/audit/logs", headers=hans_h).json()
    assert all(e.get("tenant_id") == "tenant_b" for e in hans_logs["logs"])


def test_negative_cost_rejected_by_api():
    h = _auth_header("alice@tenant_a")
    res = client.post("/api/agent/chat", json={"message": "Lookup ticket", "estimated_cost_usd": -10}, headers=h)
    assert res.status_code == 422


def test_undeclared_tool_via_chat_api():
    h = _auth_header("admin@tenant_a")
    res = client.post("/api/agent/chat", json={"message": "Run drop_database"}, headers=h)
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "denied"
    assert "no declared scope" in body["answer"]
