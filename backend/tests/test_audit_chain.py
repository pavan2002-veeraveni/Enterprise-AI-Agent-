import pathlib
import pytest
from app import audit_chain


def test_valid_chain_and_tamper_detection(tmp_path: pathlib.Path):
    log = tmp_path / "audit_test.jsonl"
    audit_chain.record({"event": "step_1", "user_id": "alice"}, log_path=log)
    audit_chain.record({"event": "step_2", "user_id": "alice"}, log_path=log)
    audit_chain.record({"event": "step_3", "user_id": "alice"}, log_path=log)

    ok, line_no = audit_chain.verify_chain(log_path=log)
    assert ok is True
    assert line_no == 0

    # Tamper with record 2
    assert audit_chain.simulate_tamper(2, log_path=log) is True
    ok, bad_line = audit_chain.verify_chain(log_path=log)
    assert ok is False
    assert bad_line == 2


def test_reserved_keys_rejected(tmp_path: pathlib.Path):
    log = tmp_path / "audit_reserved.jsonl"
    for key in ("hash", "prev", "ts"):
        with pytest.raises(ValueError, match="reserved keys"):
            audit_chain.record({"event": "spoof", key: "bad"}, log_path=log)


def test_truncation_and_deletion_detected_by_anchor(tmp_path: pathlib.Path):
    log = tmp_path / "audit_anchor.jsonl"
    audit_chain.record({"event": "e1"}, log_path=log)
    audit_chain.record({"event": "e2"}, log_path=log)

    # Truncate last line
    lines = log.read_text(encoding="utf-8").splitlines()
    log.write_text(lines[0] + "\n", encoding="utf-8")
    ok, bad_line = audit_chain.verify_chain(log_path=log)
    assert ok is False
    assert bad_line == 2

    # Delete log file entirely while anchor remains
    log.unlink()
    ok, bad_line = audit_chain.verify_chain(log_path=log)
    assert ok is False
    assert bad_line == 1
