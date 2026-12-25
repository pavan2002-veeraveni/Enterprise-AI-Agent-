import pathlib
import pytest
from app import budget


def test_budget_80pct_warning_and_hard_stop(tmp_path: pathlib.Path):
    spend = tmp_path / "spend.json"
    # tenant_b cap is $1.00/day
    res1 = budget.charge("tenant_b", 0.50, spend_path=spend)
    assert res1["warn"] is False

    res2 = budget.charge("tenant_b", 0.35, spend_path=spend)  # 0.85 / 1.00 = 85%
    assert res2["warn"] is True
    assert res2["remaining"] == 0.15

    # Pre-flight hard stop BEFORE exceeding $1.00
    with pytest.raises(budget.BudgetExceeded):
        budget.charge("tenant_b", 0.20, spend_path=spend)


@pytest.mark.parametrize("bad_amount", [0, -0.5, float("nan"), float("inf"), float("-inf"), True])
def test_invalid_budget_amounts_rejected(tmp_path: pathlib.Path, bad_amount):
    spend = tmp_path / "spend.json"
    with pytest.raises(ValueError):
        budget.check_preflight("tenant_a", bad_amount, spend_path=spend)
    with pytest.raises(ValueError):
        budget.charge("tenant_a", bad_amount, spend_path=spend)
