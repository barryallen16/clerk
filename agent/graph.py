import logging
import time
from datetime import datetime
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.orchestrator import (
    MAX_HISTORY_MESSAGES,
    MAX_ITERS,
    SYSTEM_PROMPT,
    _extract_usage,
    _get_client,
    _load_history,
    _msg_to_dict,
    _save_history,
    execute_tool_call,
)
from agent.tools import hr_agent_tools
from config import MODEL_NAME

log = logging.getLogger(__name__)


class AgentState(TypedDict):
    employee_id: str
    messages: list[dict[str, Any]]
    tools_called: list[str]
    answer: str
    iterations: int
    prompt_tokens: int
    completion_tokens: int
    pending_tool_calls: list[dict[str, Any]]
    failed: bool


def _agent_node(state: AgentState) -> dict[str, Any]:
    try:
        resp = _get_client().chat.completions.create(
            model=MODEL_NAME,
            messages=state["messages"],
            tools=hr_agent_tools,
            tool_choice="auto",
        )
    except Exception:
        log.exception("LLM call failed")
        return {"failed": True, "answer": "", "pending_tool_calls": []}

    pt, ct = _extract_usage(resp)
    msg = resp.choices[0].message
    msg_dict = _msg_to_dict(msg)
    messages = [*state["messages"], msg_dict]
    tool_calls = msg_dict.get("tool_calls") or []
    return {
        "messages": messages,
        "answer": "" if tool_calls else (msg.content or ""),
        "iterations": state["iterations"] + 1,
        "prompt_tokens": state["prompt_tokens"] + pt,
        "completion_tokens": state["completion_tokens"] + ct,
        "pending_tool_calls": tool_calls,
    }


def _tools_node(state: AgentState) -> dict[str, Any]:
    messages = list(state["messages"])
    tools_called = list(state["tools_called"])
    for tc in state["pending_tool_calls"]:
        name = tc["function"]["name"]
        result, should_record = execute_tool_call(
            name, tc["function"]["arguments"], state["employee_id"], messages
        )
        if should_record:
            tools_called.append(name)
        log.debug("Tool result: %s", result)
        messages.append({"role": "tool", "tool_call_id": tc["id"], "name": name, "content": str(result)})
    return {"messages": messages, "tools_called": tools_called, "pending_tool_calls": []}


def _route_after_agent(state: AgentState) -> str:
    if state.get("failed") or not state.get("pending_tool_calls"):
        return END
    if state["iterations"] >= MAX_ITERS:
        log.warning("Max iterations reached")
        return END
    return "tools"


def _build_graph():
    builder = StateGraph(AgentState)
    builder.add_node("agent", _agent_node)
    builder.add_node("tools", _tools_node)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", _route_after_agent, {"tools": "tools", END: END})
    builder.add_edge("tools", "agent")
    return builder.compile()


_GRAPH = _build_graph()


def run_langgraph_workflow(
    user_prompt: str,
    employee_id: str = "EMP123",
    history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    if history is None:
        history = _load_history(employee_id)
    today_str = datetime.now().strftime("%Y-%m-%d")
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(employee_id=employee_id, today_date=today_str)}
    ]
    if history:
        messages.extend(history[-MAX_HISTORY_MESSAGES:])
    messages.append({"role": "user", "content": user_prompt})
    log.info("User query: %s", user_prompt)

    final_state = _GRAPH.invoke(
        {
            "employee_id": employee_id,
            "messages": messages,
            "tools_called": [],
            "answer": "",
            "iterations": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "pending_tool_calls": [],
            "failed": False,
        }
    )
    serializable = [_msg_to_dict(m) for m in final_state["messages"][1:]]
    _save_history(employee_id, serializable)
    return {
        "tools": final_state["tools_called"],
        "answer": final_state["answer"],
        "history": serializable,
        "metrics": {
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "prompt_tokens": final_state["prompt_tokens"],
            "completion_tokens": final_state["completion_tokens"],
        },
    }
