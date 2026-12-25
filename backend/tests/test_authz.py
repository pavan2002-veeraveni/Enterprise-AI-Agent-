import pytest
from app import audit_chain, flags
from app.agent import build_system_prompt
from app.authz import Denied, Principal, guarded, visible_tools
from app.tools import RAW_TOOL_REGISTRY, execute_tool


def test_denied_missing_scope():
    viewer = Principal("bob@tenant_a", "tenant_a", frozenset({"viewer"}), frozenset({"tickets:read"}))
    fn = guarded("issue_refund", lambda tenant_id, invoice_id: {"ok": True})
    with pytest.raises(Denied, match="lacks billing:write"):
        fn(viewer, invoice_id="INV-A1")


def test_denied_undeclared_tool_by_default():
    admin = Principal("admin@tenant_a", "tenant_a", frozenset({"admin"}), frozenset({"tickets:read", "billing:write"}))
    fn = guarded("drop_database", lambda tenant_id: {"ok": True})
    with pytest.raises(Denied, match="has no declared scope"):
        fn(admin)


def test_authz_denied_precedes_write_flag_block():
    flags.update_flags({"agent_enabled": True, "agent_can_write": False})
    viewer = Principal("bob@tenant_a", "tenant_a", frozenset({"viewer"}), frozenset({"tickets:read"}))
    with pytest.raises(Denied, match="lacks billing:write"):
        execute_tool("issue_refund", viewer, invoice_id="INV-A1")
    events = [r["event"] for r in audit_chain.read_all()]
    assert "authz_denied" in events
    assert "write_flag_blocked" not in events


def test_authorized_write_blocked_by_flag():
    flags.update_flags({"agent_enabled": True, "agent_can_write": False})
    admin = Principal("admin@tenant_a", "tenant_a", frozenset({"billing_admin"}), frozenset({"billing:write"}))
    with pytest.raises(Denied, match="agent_can_write flag is disabled"):
        execute_tool("issue_refund", admin, invoice_id="INV-A1")
    events = [r["event"] for r in audit_chain.read_all()]
    assert events[-1] == "write_flag_blocked"


def test_tenant_id_spoofing_stripped():
    captured: dict[str, str] = {}

    def inner(tenant_id: str, item: str) -> str:
        captured["tenant_id"] = tenant_id
        return item

    alice = Principal("alice@tenant_a", "tenant_a", frozenset({"support_agent"}), frozenset({"tickets:read"}))
    fn = guarded("lookup_ticket", inner)
    assert fn(alice, tenant_id="tenant_b", item="ok") == "ok"
    assert captured["tenant_id"] == "tenant_a"


def test_visible_tools_hides_unpermitted():
    viewer = Principal("bob@tenant_a", "tenant_a", frozenset({"viewer"}), frozenset({"tickets:read"}))
    vis = visible_tools(viewer, RAW_TOOL_REGISTRY)
    assert list(vis.keys()) == ["lookup_ticket"]
    prompt, _ = build_system_prompt(viewer)
    assert "lookup_ticket" in prompt
    assert "issue_refund" not in prompt
    assert "export_data" not in prompt
