import hashlib
import json
import pathlib
import threading
import time
from typing import Any
from app.audit_chain import record

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
FLAGS_FILE = DATA_DIR / "flags.json"

DEFAULT_FLAGS: dict[str, Any] = {
    "agent_enabled": True,
    "agent_can_write": False,
    "rollout_pct": 100,  # Default 100 for interactive UI; tests verify 10% rollout explicitly
    "version": "v1.2.0",
}

PREVIOUS_STABLE_FLAGS: dict[str, Any] = {
    "agent_enabled": False,
    "agent_can_write": False,
    "rollout_pct": 0,
    "version": "v1.1.0-safe",
}

_LOCK = threading.RLock()


def _load_flags(flags_path: pathlib.Path | None = None) -> dict[str, Any]:
    target = flags_path if flags_path is not None else FLAGS_FILE
    if not target.exists():
        return dict(DEFAULT_FLAGS)
    try:
        loaded = json.loads(target.read_text(encoding="utf-8"))
        merged = dict(DEFAULT_FLAGS)
        merged.update(loaded)
        return merged
    except (json.JSONDecodeError, OSError):
        # Fail closed if flags file is corrupted
        return dict(PREVIOUS_STABLE_FLAGS)


def _save_flags(data: dict[str, Any], flags_path: pathlib.Path | None = None) -> None:
    target = flags_path if flags_path is not None else FLAGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(target)


FLAGS: dict[str, Any] = _load_flags()


def bucket_for(user_id: str) -> int:
    """Deterministic 0-99 bucket using SHA-256 so rollout is stable across restarts."""
    digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()
    return int(digest, 16) % 100


def enabled_for(user_id: str) -> bool:
    with _LOCK:
        if not FLAGS["agent_enabled"]:
            return False
        return bucket_for(user_id) < int(FLAGS["rollout_pct"])


def can_write() -> bool:
    with _LOCK:
        return bool(FLAGS["agent_enabled"] and FLAGS["agent_can_write"])


def update_flags(updates: dict[str, Any], actor: str = "operator") -> dict[str, Any]:
    with _LOCK:
        candidate = dict(FLAGS)
        if "agent_enabled" in updates and updates["agent_enabled"] is not None:
            if not isinstance(updates["agent_enabled"], bool):
                raise ValueError("agent_enabled must be a boolean")
            candidate["agent_enabled"] = updates["agent_enabled"]
        if "agent_can_write" in updates and updates["agent_can_write"] is not None:
            if not isinstance(updates["agent_can_write"], bool):
                raise ValueError("agent_can_write must be a boolean")
            candidate["agent_can_write"] = updates["agent_can_write"]
        if "rollout_pct" in updates and updates["rollout_pct"] is not None:
            pct = updates["rollout_pct"]
            if isinstance(pct, bool) or not isinstance(pct, int) or not (0 <= pct <= 100):
                raise ValueError("rollout_pct must be an integer between 0 and 100")
            candidate["rollout_pct"] = pct

        FLAGS.clear()
        FLAGS.update(candidate)
        _save_flags(FLAGS)
        snapshot = dict(FLAGS)
    record({"event": "flags_updated", "actor": actor, "flags": snapshot})
    return snapshot


def kill_switch(actor: str = "operator") -> dict[str, Any]:
    t0 = time.perf_counter()
    with _LOCK:
        FLAGS["agent_enabled"] = False
        FLAGS["agent_can_write"] = False
        _save_flags(FLAGS)
        snapshot = dict(FLAGS)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
    record({
        "event": "kill_switch_activated",
        "actor": actor,
        "elapsed_ms": elapsed_ms,
        "flags": snapshot,
    })
    return {
        "status": "agent disabled for all users",
        "elapsed_ms": elapsed_ms,
        "flags": snapshot,
    }


def rollback(actor: str = "operator") -> dict[str, Any]:
    t0 = time.perf_counter()
    with _LOCK:
        FLAGS.clear()
        FLAGS.update(PREVIOUS_STABLE_FLAGS)
        _save_flags(FLAGS)
        snapshot = dict(FLAGS)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
    record({
        "event": "rollback_completed",
        "actor": actor,
        "elapsed_ms": elapsed_ms,
        "flags": snapshot,
    })
    return {
        "status": f"rolled back to {snapshot['version']}",
        "elapsed_ms": elapsed_ms,
        "flags": snapshot,
    }
