import datetime
import json
import math
import pathlib
import threading
from typing import Any
from app.audit_chain import record

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
SPEND_FILE = DATA_DIR / "spend.json"

BUDGETS: dict[str, float] = {
    "tenant_a": 5.00,
    "tenant_b": 1.00,
}
DEFAULT_CAP = 0.50

_LOCK = threading.RLock()


class BudgetExceeded(Exception):
    """Raised when a tenant has exhausted or would exceed its daily USD budget."""
    pass


def _validate_amount(usd: float) -> float:
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not math.isfinite(usd):
        raise ValueError("Budget amount must be a finite number")
    if usd <= 0:
        raise ValueError("Budget amount must be strictly positive")
    return float(usd)


def _all(spend_path: pathlib.Path | None = None) -> dict[str, float]:
    target = spend_path if spend_path is not None else SPEND_FILE
    if not target.exists():
        return {}
    return json.loads(target.read_text(encoding="utf-8"))


def _save(data: dict[str, float], spend_path: pathlib.Path | None = None) -> None:
    target = spend_path if spend_path is not None else SPEND_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(target)


def _build_status(tenant_id: str, day: str, used: float, cap: float) -> dict[str, Any]:
    used_r = round(used, 6)
    pct = round(used_r / cap, 4) if cap > 0 else 1.0
    return {
        "tenant_id": tenant_id,
        "day": day,
        "used": used_r,
        "cap": cap,
        "pct": pct,
        "warn": pct >= 0.8,
        "exhausted": used_r >= cap,
        "remaining": round(max(0.0, cap - used_r), 4),
    }


def get_status(tenant_id: str, spend_path: pathlib.Path | None = None) -> dict[str, Any]:
    target = spend_path if spend_path is not None else SPEND_FILE
    day = datetime.date.today().isoformat()
    with _LOCK:
        data = _all(target)
        key = f"{tenant_id}:{day}"
        cap = BUDGETS.get(tenant_id, DEFAULT_CAP)
        return _build_status(tenant_id, day, data.get(key, 0.0), cap)


def check_preflight(tenant_id: str, estimated_usd: float, spend_path: pathlib.Path | None = None) -> dict[str, Any]:
    """Enforce budget BEFORE invoking the model."""
    amount = _validate_amount(estimated_usd)
    target = spend_path if spend_path is not None else SPEND_FILE
    with _LOCK:
        status = get_status(tenant_id, spend_path=target)
        if status["used"] >= status["cap"] or (status["used"] + amount) > status["cap"]:
            record({
                "event": "budget_hard_stop",
                "tenant_id": tenant_id,
                "used": status["used"],
                "estimated_usd": amount,
                "cap": status["cap"],
            })
            raise BudgetExceeded(
                f"{tenant_id} exhausted {status['cap']} USD for {status['day']} "
                f"(used={status['used']}, requested={amount})"
            )
        return status


def charge(tenant_id: str, usd: float, spend_path: pathlib.Path | None = None) -> dict[str, Any]:
    """Pre-flight check + atomic charge."""
    amount = _validate_amount(usd)
    target = spend_path if spend_path is not None else SPEND_FILE
    with _LOCK:
        check_preflight(tenant_id, amount, spend_path=target)
        day = datetime.date.today().isoformat()
        data = _all(target)
        key = f"{tenant_id}:{day}"
        cap = BUDGETS.get(tenant_id, DEFAULT_CAP)
        new_used = round(data.get(key, 0.0) + amount, 6)
        data[key] = new_used
        _save(data, spend_path=target)
        result = _build_status(tenant_id, day, new_used, cap)
        if result["warn"]:
            record({
                "event": "budget_warning_80pct",
                "tenant_id": tenant_id,
                "used": result["used"],
                "cap": cap,
                "pct": result["pct"],
            })
        return result


def reset_spend(tenant_id: str | None = None, spend_path: pathlib.Path | None = None) -> None:
    target = spend_path if spend_path is not None else SPEND_FILE
    with _LOCK:
        if tenant_id is None:
            _save({}, spend_path=target)
            return
        data = _all(target)
        day = datetime.date.today().isoformat()
        data.pop(f"{tenant_id}:{day}", None)
        _save(data, spend_path=target)
