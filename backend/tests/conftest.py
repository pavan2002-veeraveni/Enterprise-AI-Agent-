import pathlib
import pytest
from app import audit_chain, budget, flags, tenancy


@pytest.fixture(autouse=True)
def isolated_runtime_state(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Redirect all mutable runtime state to tmp_path so pytest never pollutes backend/data/."""
    test_log = tmp_path / "audit_chain.jsonl"
    test_spend = tmp_path / "spend.json"
    test_db = tmp_path / "enterprise.db"
    test_flags = tmp_path / "flags.json"

    monkeypatch.setattr(audit_chain, "LOG", test_log)
    monkeypatch.setattr(budget, "SPEND_FILE", test_spend)
    monkeypatch.setattr(tenancy, "DB_PATH", test_db)
    monkeypatch.setattr(flags, "FLAGS_FILE", test_flags)

    tenancy.init_db(test_db)
    flags.FLAGS.clear()
    flags.FLAGS.update(flags.DEFAULT_FLAGS)
    yield
