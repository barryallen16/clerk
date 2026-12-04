import pytest
from fastapi.testclient import TestClient

import api
from api import app


@pytest.fixture
def client():
    return TestClient(app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_query_requires_key(client, monkeypatch):
    monkeypatch.setattr("api.API_AUTH_KEY", "secret123")
    r = client.post("/query", json={"query": "How many casual leaves?"})
    assert r.status_code == 401


def test_query_with_key(client, monkeypatch):
    monkeypatch.setattr("api.API_AUTH_KEY", "secret123")
    monkeypatch.setattr(api, "run_agentic_workflow", lambda q, employee_id="": {"tools": [], "answer": "ok"})
    r = client.post("/query", json={"query": "How many casual leaves?"}, headers={"X-API-Key": "secret123"})
    assert r.status_code == 200
    assert r.json()["answer"] == "ok"


def test_multi_turn_session(client, monkeypatch):
    monkeypatch.setattr("api.API_AUTH_KEY", "secret123")
    calls = []
    def mock_run(q, employee_id=""):
        calls.append({"q": q})
        return {"tools": [], "answer": f"response-{len(calls)}"}
    monkeypatch.setattr(api, "run_agentic_workflow", mock_run)

    r1 = client.post("/query", json={"query": "Q1", "employee_id": "EMP1"}, headers={"X-API-Key": "secret123"})
    assert r1.status_code == 200
    assert r1.json()["answer"] == "response-1"

    r2 = client.post("/query", json={"query": "Q2", "employee_id": "EMP1"}, headers={"X-API-Key": "secret123"})
    assert r2.status_code == 200
    assert r2.json()["answer"] == "response-2"

    assert len(calls) == 2


def test_impersonation_blocked(client):
    r = client.post(
        "/query",
        json={"query": "Deduct casual leave", "employee_id": "EMP999"},
        headers={"X-Employee-ID": "EMP101"},
    )
    assert r.status_code == 403
    assert "Forbidden" in r.json()["detail"]


def test_header_identity_authoritative(client, monkeypatch):
    captured_id = None

    def mock_run(q, employee_id=""):
        nonlocal captured_id
        captured_id = employee_id
        return {"tools": [], "answer": "ok"}

    monkeypatch.setattr(api, "run_agentic_workflow", mock_run)
    r = client.post(
        "/query",
        json={"query": "Check balance"},
        headers={"X-Employee-ID": "EMP102"},
    )
    assert r.status_code == 200
    assert captured_id == "EMP102"


def test_reset_requires_key(client, monkeypatch):
    monkeypatch.setattr("api.API_AUTH_KEY", "secret123")
    r = client.post("/reset", json={"employee_id": "EMP101"})
    assert r.status_code == 401


def test_reset_impersonation_blocked(client):
    r = client.post(
        "/reset",
        json={"employee_id": "EMP999"},
        headers={"X-Employee-ID": "EMP101"},
    )
    assert r.status_code == 403


def test_reset_restores_csv_baseline_and_clears_session(client):
    from agent import orchestrator
    from database import relational as R

    R.submit_leave_request("EMP101", "casual", "2026-06-10", 2)
    orchestrator._save_history("EMP101", [{"role": "user", "content": "hi"}])

    r = client.post("/reset", headers={"X-Employee-ID": "EMP101"})
    assert r.status_code == 200
    assert orchestrator._load_history("EMP101") == []
    with R._conn() as conn:
        row = conn.execute("SELECT medical_balance, casual_balance FROM employees WHERE emp_id=?", ("EMP101",)).fetchone()
        assert (row["medical_balance"], row["casual_balance"]) == (5, 8)


def test_non_ascii_api_key_returns_401(client, monkeypatch):
    monkeypatch.setattr("api.API_AUTH_KEY", "secret123")
    r = client.post("/query", json={"query": "hi"}, headers=[(b"x-api-key", b"\xe9")])
    assert r.status_code == 401


def test_reset_unknown_employee_returns_404(client):
    r = client.post("/reset", headers={"X-Employee-ID": "EMP999"})
    assert r.status_code == 404


