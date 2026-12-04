import json
import logging
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from openai import OpenAI

from agent.tools import hr_agent_tools
from config import API_KEY, LLM_BASE_URL, MODEL_NAME, SQL_DB_PATH
from database.relational import submit_leave_request
from database.vector import vector_search_hr_policy

log = logging.getLogger(__name__)

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = OpenAI(base_url=LLM_BASE_URL, api_key=API_KEY)
    return _client


def set_client_for_testing(client):
    """Allow tests to inject a mock client."""
    global _client
    _client = client


@contextmanager
def _session_conn():
    conn = sqlite3.connect(SQL_DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init_sessions_table():
    with _session_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                emp_id TEXT PRIMARY KEY,
                history TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)


def _load_history(employee_id: str):
    _init_sessions_table()
    with _session_conn() as conn:
        row = conn.execute("SELECT history FROM sessions WHERE emp_id=?", (employee_id,)).fetchone()
        if row:
            return json.loads(row["history"])
    return []


def _save_history(employee_id: str, history):
    _init_sessions_table()
    with _session_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO sessions (emp_id, history, updated_at) VALUES (?,?,datetime('now'))",
            (employee_id, json.dumps(history)),
        )


def clear_session(employee_id: str) -> None:
    _init_sessions_table()
    with _session_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE emp_id=?", (employee_id,))


MAX_ITERS = 5
MAX_HISTORY_MESSAGES = 20
SYSTEM_PROMPT = (
    "You are an enterprise HR automation agent. Employee ID: {employee_id}. "
    "Today's Date: {today_date}. Dates format: YYYY-MM-DD. "
    "Rules: For ANY HR policy question, you MUST call vector_search_hr_policy before answering; "
    "never answer policy questions from memory. Never state a policy fact without first calling "
    "vector_search_hr_policy. Never call submit_leave_request for policy questions. "
    "Example: 'How many casual leaves per year?' -> call vector_search_hr_policy with query 'casual leave allowance per year'. "
    "Only call submit_leave_request when the user explicitly asks to book/apply/deduct leave AND provides leave type, start date, and days. "
    "Never invent dates or employee IDs. If required info is missing, ask the user instead of guessing. "
    "Output constraint: Be concise. Answer in 1-2 sentences maximum directly stating the facts. Never generate markdown tables, checklists, or unsolicited explanations."
)


def _msg_to_dict(msg):
    """Convert OpenAI message object to serializable dict."""
    if isinstance(msg, dict):
        return msg
    d = {"role": msg.role}
    if msg.content is not None:
        d["content"] = msg.content
    if msg.tool_calls:
        d["tool_calls"] = [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in msg.tool_calls
        ]
    if getattr(msg, "tool_call_id", None):
        d["tool_call_id"] = msg.tool_call_id
        d["name"] = msg.name
    return d


def _extract_usage(resp: Any) -> tuple[int, int]:
    usage = getattr(resp, "usage", None)
    if usage is None:
        return 0, 0
    pt = getattr(usage, "prompt_tokens", 0)
    ct = getattr(usage, "completion_tokens", 0)
    return (pt if isinstance(pt, int) else 0, ct if isinstance(ct, int) else 0)


def _slice_history(history: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not history:
        return []
    sliced = list(history[-MAX_HISTORY_MESSAGES:])
    while sliced and isinstance(sliced[0], dict) and sliced[0].get("role") == "tool":
        sliced.pop(0)
    while (
        sliced
        and isinstance(sliced[-1], dict)
        and sliced[-1].get("role") == "assistant"
        and sliced[-1].get("tool_calls")
    ):
        sliced.pop()
    return sliced


_BOOKING_KWS = ("book", "apply", "deduct", "request", "take")


def _has_booking_kw(text: str) -> bool:
    return any(k in text for k in _BOOKING_KWS)


def _has_date(text: str) -> bool:
    return bool(re.search(r"\d{4}-\d{2}-\d{2}", text))


def _pending_booking_user_text(messages: list[dict[str, Any]]) -> str:
    last_user_idx = max(
        (i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "user"),
        default=-1,
    )
    if last_user_idx == -1:
        return ""
    turns: list[str] = []
    for m in reversed(messages[: last_user_idx + 1]):
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        if role == "tool" and m.get("name") == "submit_leave_request":
            if "Not an explicit booking request" not in (m.get("content") or ""):
                break
        elif role == "user":
            text = (m.get("content") or "").lower()
            if turns and _has_booking_kw(text) and _has_date(text):
                break
            turns.append(text)
            if len(turns) == 2:
                break
    return " ".join(reversed(turns))


def execute_tool_call(
    name: str,
    arguments: str | dict[str, Any],
    employee_id: str,
    messages: list[dict[str, Any]],
) -> tuple[str, bool]:
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments)
        except json.JSONDecodeError:
            args = {}
    else:
        args = arguments
    if not isinstance(args, dict):
        args = {}

    log.debug("Executing tool: %s %s", name, args)
    if name == "vector_search_hr_policy":
        return vector_search_hr_policy(args.get("query", "")), True
    if name == "submit_leave_request":
        requested_emp_id = args.get("employee_id")
        if requested_emp_id and requested_emp_id != employee_id:
            return (
                json.dumps(
                    {
                        "status": "error",
                        "message": f"Cannot submit leave for '{requested_emp_id}' while authenticated as '{employee_id}'.",
                    }
                ),
                False,
            )
        combined_user_text = _pending_booking_user_text(messages)
        if not (_has_booking_kw(combined_user_text) and _has_date(combined_user_text)):
            return json.dumps({"status": "error", "message": "Not an explicit booking request; ask user for details."}), False
        return (
            submit_leave_request(
                employee_id=employee_id,
                leave_type=args.get("leave_type"),
                start_date=args.get("start_date"),
                total_days=args.get("total_days"),
            ),
            True,
        )
    return json.dumps({"status": "error", "message": f"unknown tool {name}"}), True


def _finalize_workflow(
    employee_id: str,
    messages: list[dict[str, Any]],
    tools_called: list[str],
    answer: str,
    t0: float,
    prompt_tokens: int,
    completion_tokens: int,
    save: bool = True,
) -> dict[str, Any]:
    serializable = [_msg_to_dict(m) for m in messages[1:]]
    if save:
        _save_history(employee_id, serializable)
    return {
        "tools": tools_called,
        "answer": answer,
        "history": serializable,
        "metrics": {
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        },
    }


def run_agentic_workflow(user_prompt, employee_id="EMP123", history=None):
    t0 = time.perf_counter()
    if history is None:
        history = _load_history(employee_id)
    today_str = datetime.now().strftime("%Y-%m-%d")
    messages = [{"role": "system", "content": SYSTEM_PROMPT.format(employee_id=employee_id, today_date=today_str)}]
    tools_called = []
    prompt_tokens = 0
    completion_tokens = 0
    messages.extend(_slice_history(history))
    messages.append({"role": "user", "content": user_prompt})
    log.info("User query: %s", user_prompt)

    for _ in range(MAX_ITERS):
        try:
            resp = _get_client().chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                tools=hr_agent_tools,
                tool_choice="auto",
                temperature=0,
            )
        except Exception:
            log.exception("LLM call failed")
            return _finalize_workflow(
                employee_id, messages, tools_called, "", t0, prompt_tokens, completion_tokens, save=False
            )
        pt, ct = _extract_usage(resp)
        prompt_tokens += pt
        completion_tokens += ct
        msg = resp.choices[0].message
        messages.append(_msg_to_dict(msg))
        if not msg.tool_calls:
            log.info("Final agent response: %s", msg.content)
            return _finalize_workflow(
                employee_id, messages, tools_called, msg.content or "", t0, prompt_tokens, completion_tokens
            )
        for tc in msg.tool_calls:
            name = tc.function.name
            result, should_record = execute_tool_call(name, tc.function.arguments, employee_id, messages)
            if should_record:
                tools_called.append(name)
            log.debug("Tool result: %s", result)
            messages.append({"role": "tool", "tool_call_id": tc.id, "name": name, "content": str(result)})
    log.warning("Max iterations reached")
    return _finalize_workflow(employee_id, messages, tools_called, "", t0, prompt_tokens, completion_tokens)