import pytest
from app import flags


def test_10_percent_rollout_and_kill_switch():
    flags.update_flags({"agent_enabled": True, "rollout_pct": 10, "agent_can_write": False})
    enabled_count = sum(1 for i in range(100) if flags.enabled_for(f"user_{i}@tenant_a"))
    assert 3 <= enabled_count <= 20

    # Deterministic across repeated calls
    first_pass = [flags.enabled_for(f"user_{i}@tenant_a") for i in range(50)]
    second_pass = [flags.enabled_for(f"user_{i}@tenant_a") for i in range(50)]
    assert first_pass == second_pass

    # Kill switch disables everyone immediately (< 1 second)
    res = flags.kill_switch(actor="test_operator")
    assert res["elapsed_ms"] < 1000
    assert flags.enabled_for("user_0@tenant_a") is False
    assert sum(1 for i in range(100) if flags.enabled_for(f"user_{i}@tenant_a")) == 0

    # Reloaded state from disk preserves kill switch
    reloaded = flags._load_flags()
    assert reloaded["agent_enabled"] is False
    assert reloaded["agent_can_write"] is False


def test_rollout_pct_bounds_enforced():
    with pytest.raises(ValueError):
        flags.update_flags({"rollout_pct": -1})
    with pytest.raises(ValueError):
        flags.update_flags({"rollout_pct": 101})
