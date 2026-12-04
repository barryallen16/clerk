import json
from unittest.mock import MagicMock

from agent import orchestrator


class MockMessage:
    def __init__(self, content=None, tool_calls=None):
        self.role = "assistant"
        self.content = content
        self.tool_calls = tool_calls or []

    def __getattr__(self, name):
        if name == "tool_call_id":
            return getattr(self, "_tool_call_id", None)
        if name == "name":
            return getattr(self, "_name", None)
        raise AttributeError(name)


def _make_chat_resp(content=None, tool_calls=None):
    msg = MockMessage(content=content, tool_calls=tool_calls)
    choice = MagicMock()
    choice.message = msg
    resp = MagicMock()
    resp.choices = [choice]
    return resp


def _tool_call(name, args):
    tc = MagicMock()
    tc.id = "call_1"
    tc.function = MagicMock()
    tc.function.name = name
    tc.function.arguments = json.dumps(args)
    return tc


def test_policy_question_triggers_vector_search():
    client = MagicMock()
    call_count = 0

    def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _make_chat_resp(
                tool_calls=[_tool_call("vector_search_hr_policy", {"query": "casual leave allowance"})]
            )
        else:
            return _make_chat_resp(content="Employees get 12 casual leaves per year.")

    client.chat.completions.create.side_effect = side_effect
    orchestrator.set_client_for_testing(client)
    try:
        result = orchestrator.run_agentic_workflow("How many casual leaves?")
    finally:
        orchestrator.set_client_for_testing(None)
    assert "vector_search_hr_policy" in result["tools"]
    assert result["answer"] != ""
    assert "history" in result


def test_booking_question_skips_vector_search():
    client = MagicMock()
    client.chat.completions.create.return_value = _make_chat_resp(
        tool_calls=[_tool_call("submit_leave_request", {"employee_id": "EMP101", "leave_type": "casual", "start_date": "2026-06-10", "total_days": 2})]
    )
    orchestrator.set_client_for_testing(client)
    try:
        result = orchestrator.run_agentic_workflow("Book casual leave 2026-06-10 for 2 days", employee_id="EMP101")
    finally:
        orchestrator.set_client_for_testing(None)
    assert "submit_leave_request" in result["tools"]
    assert "vector_search_hr_policy" not in result["tools"]


def test_multi_turn_context():
    client = MagicMock()
    call_count = 0

    def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _make_chat_resp(
                tool_calls=[_tool_call("vector_search_hr_policy", {"query": "casual leave allowance"})]
            )
        elif call_count == 2:
            return _make_chat_resp(content="You get 12 casual leaves per year.")
        else:
            return _make_chat_resp(content="Your balance is 10 days.")

    client.chat.completions.create.side_effect = side_effect
    orchestrator.set_client_for_testing(client)
    try:
        r1 = orchestrator.run_agentic_workflow("How many casual leaves?", employee_id="EMP101")
        assert "vector_search_hr_policy" in r1["tools"]
        r2 = orchestrator.run_agentic_workflow("What's my balance?", employee_id="EMP101", history=r1["history"])
        assert r2["history"] is not None
        assert len(r2["history"]) > len(r1["history"])
    finally:
        orchestrator.set_client_for_testing(None)


def test_multi_turn_booking_succeeds_with_split_keywords():
    client = MagicMock()
    call_count = 0

    def side_effect(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return _make_chat_resp(content="Please provide the start date in YYYY-MM-DD.")
        elif call_count == 2:
            return _make_chat_resp(
                tool_calls=[_tool_call("submit_leave_request", {
                    "employee_id": "EMP101",
                    "leave_type": "casual",
                    "start_date": "2026-06-10",
                    "total_days": 2
                })]
            )
        else:
            return _make_chat_resp(content="Casual leave approved.")

    client.chat.completions.create.side_effect = side_effect
    orchestrator.set_client_for_testing(client)
    try:
        r1 = orchestrator.run_agentic_workflow("Book 2 casual days", employee_id="EMP101", history=[])
        assert r1["tools"] == []

        r2 = orchestrator.run_agentic_workflow("2026-06-10", employee_id="EMP101", history=r1["history"])
        assert "submit_leave_request" in r2["tools"]
    finally:
        orchestrator.set_client_for_testing(None)


def test_session_history_bounded_by_window():
    client = MagicMock()
    captured_messages = []

    def side_effect(*args, **kwargs):
        captured_messages.extend(kwargs.get("messages", []))
        return _make_chat_resp(content="ok")

    client.chat.completions.create.side_effect = side_effect
    orchestrator.set_client_for_testing(client)
    try:
        large_history = [{"role": "user", "content": f"msg {i}"} for i in range(30)]
        orchestrator.run_agentic_workflow("New query", employee_id="EMP101", history=large_history)

        assert len(captured_messages) <= 22
        assert "Today's Date:" in captured_messages[0]["content"]
    finally:
        orchestrator.set_client_for_testing(None)


def test_raw_workflow_returns_metrics():
    client = MagicMock()
    resp = _make_chat_resp(content="ok")
    resp.usage = MagicMock(prompt_tokens=12, completion_tokens=5)
    client.chat.completions.create.return_value = resp
    orchestrator.set_client_for_testing(client)
    try:
        result = orchestrator.run_agentic_workflow("Hello", employee_id="EMP101")
    finally:
        orchestrator.set_client_for_testing(None)
    assert set(result["metrics"].keys()) == {"latency_ms", "prompt_tokens", "completion_tokens"}
    assert result["metrics"]["latency_ms"] >= 0
    assert result["metrics"]["prompt_tokens"] == 12
    assert result["metrics"]["completion_tokens"] == 5


def test_tool_impersonation_blocked():
    from database import relational as R

    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP102", "leave_type": "casual", "start_date": "2026-06-10", "total_days": 2},
                )
            ]
        ),
        _make_chat_resp(content="Cannot book leave for another employee."),
    ]
    orchestrator.set_client_for_testing(client)
    try:
        result = orchestrator.run_agentic_workflow("Book 2 casual days starting 2026-06-10", employee_id="EMP101", history=[])
    finally:
        orchestrator.set_client_for_testing(None)

    assert result["tools"] == []
    with R._conn() as conn:
        row = conn.execute("SELECT casual_balance FROM employees WHERE emp_id=?", ("EMP102",)).fetchone()
        assert row["casual_balance"] == 12


def test_booking_guard_resets_after_completed_booking():
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP101", "leave_type": "casual", "start_date": "2026-06-10", "total_days": 1},
                )
            ]
        ),
        _make_chat_resp(content="Leave approved."),
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP101", "leave_type": "casual", "start_date": "2026-06-10", "total_days": 1},
                )
            ]
        ),
        _make_chat_resp(content="Here is the policy info."),
    ]
    orchestrator.set_client_for_testing(client)
    try:
        r1 = orchestrator.run_agentic_workflow("Book 1 casual leave starting 2026-06-10", employee_id="EMP101", history=[])
        assert r1["tools"] == ["submit_leave_request"]
        r2 = orchestrator.run_agentic_workflow("How many casual leaves per year?", employee_id="EMP101", history=r1["history"])
    finally:
        orchestrator.set_client_for_testing(None)

    assert r2["tools"] == []


def test_history_slice_never_starts_with_orphan_tool():
    client = MagicMock()
    captured_messages = []

    def side_effect(*args, **kwargs):
        captured_messages.extend(kwargs.get("messages", []))
        return _make_chat_resp(content="ok")

    client.chat.completions.create.side_effect = side_effect
    history = [
        {"role": "user", "content": "q0"},
        {"role": "assistant", "tool_calls": [{"id": "c0", "type": "function", "function": {"name": "vector_search_hr_policy", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c0", "name": "vector_search_hr_policy", "content": "doc"},
        {"role": "assistant", "content": "a0"},
    ] + [{"role": "user", "content": f"u{i}"} for i in range(18)]

    orchestrator.set_client_for_testing(client)
    try:
        orchestrator.run_agentic_workflow("new q", employee_id="EMP101", history=history)
    finally:
        orchestrator.set_client_for_testing(None)

    assert captured_messages[0]["role"] == "system"
    assert captured_messages[1]["role"] != "tool"


def test_multi_turn_booking_survives_policy_lookup_and_blocks_stale_leak():
    client = MagicMock()
    client.chat.completions.create.side_effect = [
        _make_chat_resp(tool_calls=[_tool_call("vector_search_hr_policy", {"query": "medical leave"})]),
        _make_chat_resp(content="What start date?"),
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP101", "leave_type": "medical", "start_date": "2026-06-10", "total_days": 2},
                )
            ]
        ),
        _make_chat_resp(content="Approved."),
        _make_chat_resp(
            tool_calls=[
                _tool_call(
                    "submit_leave_request",
                    {"employee_id": "EMP101", "leave_type": "medical", "start_date": "2026-06-11", "total_days": 1},
                )
            ]
        ),
        _make_chat_resp(content="Holiday info."),
    ]
    orchestrator.set_client_for_testing(client)
    try:
        r1 = orchestrator.run_agentic_workflow("Book 2 medical leave days", employee_id="EMP101", history=[])
        r2 = orchestrator.run_agentic_workflow("2026-06-10", employee_id="EMP101", history=r1["history"])
        r3 = orchestrator.run_agentic_workflow("Is 2026-06-11 a holiday?", employee_id="EMP101", history=r2["history"])
    finally:
        orchestrator.set_client_for_testing(None)

    assert "submit_leave_request" in r2["tools"]
    assert r3["tools"] == []


def test_non_dict_tool_arguments_handled():
    result, recorded = orchestrator.execute_tool_call("vector_search_hr_policy", "null", "EMP101", [])
    assert recorded is True
    assert isinstance(result, str)


def test_llm_error_does_not_overwrite_saved_history():
    orchestrator._save_history("EMP101", [{"role": "user", "content": "ok"}, {"role": "assistant", "content": "done"}])
    client = MagicMock()
    client.chat.completions.create.side_effect = RuntimeError("connection refused")
    orchestrator.set_client_for_testing(client)
    try:
        res = orchestrator.run_agentic_workflow("failing turn", employee_id="EMP101")
    finally:
        orchestrator.set_client_for_testing(None)

    assert res["answer"] == ""
    assert len(orchestrator._load_history("EMP101")) == 2



