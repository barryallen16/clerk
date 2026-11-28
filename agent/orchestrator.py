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
        args = arguments or {}

    log.debug("Executing tool: %s %s", name, args)
    if name == "vector_search_hr_policy":
        return vector_search_hr_policy(args.get("query", "")), True
    if name == "submit_leave_request":
        user_turns = [
            m.get("content", "")
            for m in messages
            if isinstance(m, dict) and m.get("role") == "user"
        ]
        combined_user_text = " ".join(user_turns).lower()
        booking_kw = any(k in combined_user_text for k in ["book", "apply", "deduct", "request", "take"])
        has_date = bool(re.search(r"\d{4}-\d{2}-\d{2}", combined_user_text))
        if not (booking_kw and has_date):
            return json.dumps({"status": "error", "message": "Not an explicit booking request; ask user for details."}), False
        return (
            submit_leave_request(
                employee_id=args.get("employee_id", employee_id),
                leave_type=args.get("leave_type"),
                start_date=args.get("start_date"),
                total_days=args.get("total_days"),
            ),
            True,
        )
    return json.dumps({"status": "error", "message": f"unknown tool {name}"}), True


def run_agentic_workflow(user_prompt, employee_id="EMP123", history=None):
    t0 = time.perf_counter()
    if history is None:
        history = _load_history(employee_id)
    today_str = datetime.now().strftime("%Y-%m-%d")
    messages = [{"role": "system", "content": SYSTEM_PROMPT.format(employee_id=employee_id, today_date=today_str)}]
    tools_called = []
    prompt_tokens = 0
    completion_tokens = 0
    if history:
        messages.extend(history[-MAX_HISTORY_MESSAGES:])
    messages.append({"role": "user", "content": user_prompt})
    log.info("User query: %s", user_prompt)

    for _ in range(MAX_ITERS):
        try:
            resp = _get_client().chat.completions.create(
                model=MODEL_NAME, messages=messages, tools=hr_agent_tools, tool_choice="auto"
            )
        except Exception:
            log.exception("LLM call failed")
            serializable = [_msg_to_dict(m) for m in messages[1:]]
            _save_history(employee_id, serializable)
            return {
                "tools": tools_called,
                "answer": "",
                "history": serializable,
                "metrics": {
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                },
            }
        pt, ct = _extract_usage(resp)
        prompt_tokens += pt
        completion_tokens += ct
        msg = resp.choices[0].message
        messages.append(_msg_to_dict(msg))
        if not msg.tool_calls:
            log.info("Final agent response: %s", msg.content)
            serializable = [_msg_to_dict(m) for m in messages[1:]]
            _save_history(employee_id, serializable)
            return {
                "tools": tools_called,
                "answer": msg.content or "",
                "history": serializable,
                "metrics": {
                    "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                },
            }
        for tc in msg.tool_calls:
            name = tc.function.name
            result, should_record = execute_tool_call(name, tc.function.arguments, employee_id, messages)
            if should_record:
                tools_called.append(name)
            log.debug("Tool result: %s", result)
            messages.append({"role": "tool", "tool_call_id": tc.id, "name": name, "content": str(result)})
    log.warning("Max iterations reached")
    serializable = [_msg_to_dict(m) for m in messages[1:]]
    _save_history(employee_id, serializable)
    return {
        "tools": tools_called,
        "answer": "",
        "history": serializable,
        "metrics": {
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        },
    }