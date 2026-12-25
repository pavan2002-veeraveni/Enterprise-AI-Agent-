import datetime
import hashlib
import json
import pathlib
import threading
from typing import Any

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
LOG = DATA_DIR / "audit_chain.jsonl"
RESERVED_KEYS: frozenset[str] = frozenset({"hash", "prev", "ts"})

_LOCK = threading.RLock()


def _anchor_path(log_path: pathlib.Path) -> pathlib.Path:
    return log_path.with_suffix(".head.json")


def _canonical_hash(body_without_hash: dict[str, Any]) -> str:
    payload = json.dumps(body_without_hash, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _read_anchor(log_path: pathlib.Path) -> dict[str, Any] | None:
    anchor = _anchor_path(log_path)
    if not anchor.exists():
        return None
    try:
        return json.loads(anchor.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"corrupted": True}


def _write_anchor(log_path: pathlib.Path, count: int, last_hash: str) -> None:
    anchor = _anchor_path(log_path)
    tmp = anchor.with_suffix(".tmp")
    tmp.write_text(json.dumps({"count": count, "last_hash": last_hash}, sort_keys=True), encoding="utf-8")
    tmp.replace(anchor)


def _read_lines(log_path: pathlib.Path) -> list[str]:
    if not log_path.exists():
        return []
    text = log_path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    return text.splitlines()


def _last_hash_and_count(log_path: pathlib.Path) -> tuple[str, int]:
    lines = _read_lines(log_path)
    if not lines:
        return "genesis", 0
    return json.loads(lines[-1])["hash"], len(lines)


def record(event: dict[str, Any], log_path: pathlib.Path | None = None) -> str:
    target = log_path if log_path is not None else LOG
    forbidden = RESERVED_KEYS.intersection(event.keys())
    if forbidden:
        raise ValueError(f"Audit event cannot override reserved keys: {sorted(forbidden)}")

    with _LOCK:
        target.parent.mkdir(parents=True, exist_ok=True)
        prev, count = _last_hash_and_count(target)
        body = {
            **event,
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "prev": prev,
        }
        h = _canonical_hash(body)
        body["hash"] = h
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(body, sort_keys=True) + "\n")
        _write_anchor(target, count + 1, h)
        return h


def read_all(log_path: pathlib.Path | None = None) -> list[dict[str, Any]]:
    target = log_path if log_path is not None else LOG
    with _LOCK:
        lines = _read_lines(target)
        return [json.loads(line) for line in lines]


def verify_chain(log_path: pathlib.Path | None = None) -> tuple[bool, int]:
    """Verify hash chain integrity and head anchor.

    Returns (True, 0) if valid, or (False, 1-based line_number) on corruption/truncation/deletion.
    """
    target = log_path if log_path is not None else LOG
    with _LOCK:
        anchor = _read_anchor(target)
        if anchor and anchor.get("corrupted"):
            return False, 1

        if not target.exists():
            if anchor and anchor.get("count", 0) > 0:
                return False, 1
            return True, 0

        text = target.read_text(encoding="utf-8").strip()
        if not text:
            if anchor and anchor.get("count", 0) > 0:
                return False, 1
            return True, 0

        prev = "genesis"
        lines = text.splitlines()
        for i, line in enumerate(lines, 1):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                return False, i
            if "hash" not in rec or "prev" not in rec:
                return False, i
            h = rec.pop("hash")
            if rec["prev"] != prev:
                return False, i
            if _canonical_hash(rec) != h:
                return False, i
            prev = h

        if anchor is not None:
            if anchor.get("count") != len(lines) or anchor.get("last_hash") != prev:
                return False, len(lines) + 1

        return True, 0


def simulate_tamper(line_number: int = 1, log_path: pathlib.Path | None = None) -> bool:
    """Intentionally mutate a single record for tamper-detection demonstration."""
    target = log_path if log_path is not None else LOG
    with _LOCK:
        lines = _read_lines(target)
        if not lines or line_number < 1 or line_number > len(lines):
            return False
        rec = json.loads(lines[line_number - 1])
        rec["tampered"] = True
        lines[line_number - 1] = json.dumps(rec, sort_keys=True)
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return True


def reset_chain(log_path: pathlib.Path | None = None) -> None:
    target = log_path if log_path is not None else LOG
    with _LOCK:
        if target.exists():
            target.unlink()
        anchor = _anchor_path(target)
        if anchor.exists():
            anchor.unlink()
