import pytest

from agent import orchestrator
from database import relational as R
from database import vector as V


@pytest.fixture(autouse=True)
def seeded_db(tmp_path, monkeypatch):
    p = str(tmp_path / "hr.db")
    monkeypatch.setattr(R, "SQL_DB_PATH", p)
    monkeypatch.setattr(orchestrator, "SQL_DB_PATH", p)
    monkeypatch.setattr(V, "VECTOR_DB_PATH", str(tmp_path / "chroma"))
    monkeypatch.setattr(V, "_client", None)
    monkeypatch.setattr(V, "_collection", None)
    R.init_relational_db()
    yield
