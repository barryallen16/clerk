import json
from unittest.mock import MagicMock

import mcp_server
from agent import graph, orchestrator
from tests.test_orchestrator import _make_chat_resp, _tool_call


def test_langgraph_workflow_tool_and_metrics():
    client = MagicMock()
    r1 = _make_chat_resp(
        tool_calls=[_tool_call("vector_search_hr_policy", {"query": "casual leave allowance"})]
    )
    r1.usage = MagicMock(prompt_tokens=20, completion_tokens=8)
    r2 = _make_chat_resp(content="12 casual leaves per year.")
    r2.usage = MagicMock(prompt_tokens=30, completion_tokens=10)
    client.chat.completions.create.side_effect = [r1, r2]

    orchestrator.set_client_for_testing(client)
    try:
        result = graph.run_langgraph_workflow("How many casual leaves?", employee_id="EMP101")
    finally:
        orchestrator.set_client_for_testing(None)

    assert "vector_search_hr_policy" in result["tools"]
    assert result["answer"] == "12 casual leaves per year."
    assert set(result["metrics"].keys()) == {"latency_ms", "prompt_tokens", "completion_tokens"}
    assert result["metrics"]["latency_ms"] >= 0
    assert result["metrics"]["prompt_tokens"] == 50
    assert result["metrics"]["completion_tokens"] == 18


def test_langgraph_booking_guard_blocks_without_date():
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP101", "leave_type": "casual", "start_date": "2026-06-10", "total_days": 2},
                )
            ]
        ),
        _make_chat_resp(content="Please provide the start date."),
    ]
    orchestrator.set_client_for_testing(client)
    try:
        result = graph.run_langgraph_workflow("Book me leave next week", employee_id="EMP101", history=[])
    finally:
        orchestrator.set_client_for_testing(None)

    assert result["tools"] == []
    assert "start date" in result["answer"]


def test_mcp_server_exposes_tools(monkeypatch):
    monkeypatch.setattr(mcp_server, "_vector_search_hr_policy", lambda q: f"policy:{q}")
    assert mcp_server.vector_search_hr_policy("wfh") == "policy:wfh"

    res = json.loads(mcp_server.submit_leave_request("EMP101", "casual", "2026-06-10", 2))
    assert res["status"] == "success"
    assert res["new_balance"] == 6

    registered = {t.name for t in mcp_server.mcp._tool_manager.list_tools()}
    assert {"vector_search_hr_policy", "submit_leave_request"} <= registered


def test_langgraph_max_iters_executes_last_tool_without_orphan_tool_calls():
    client = MagicMock()
    client.chat.completions.create.return_value = _make_chat_resp(
        tool_calls=[_tool_call("vector_search_hr_policy", {"query": "casual leave"})]
    )
    orchestrator.set_client_for_testing(client)
    try:
        result = graph.run_langgraph_workflow("Loop test", employee_id="EMP101", history=[])
    finally:
        orchestrator.set_client_for_testing(None)

    assert len(result["tools"]) == orchestrator.MAX_ITERS
    assert result["history"][-1]["role"] == "tool"

