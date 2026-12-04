import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
os.environ["SQL_DB_PATH"] = str(tmp / "t.db")
os.environ["VECTOR_DB_PATH"] = str(tmp / "chroma")
os.environ["EMPLOYEES_CSV_PATH"] = str(ROOT / "data" / "employees.csv")
os.environ["POLICIES_CSV_PATH"] = str(ROOT / "data" / "hr_policies.csv")
os.environ["HANDBOOK_MD_PATH"] = str(ROOT / "data" / "employee_handbook.md")

from agent.graph import run_langgraph_workflow
from agent.orchestrator import clear_session, run_agentic_workflow
from database.relational import init_relational_db, reset_employee_balances
from database.vector import init_vector_db
from eval.cases import CASES


def _run_mode(mode_name, runner):
    results = []
    tool_ok = 0
    total_latency = 0.0
    total_prompt = 0
    total_completion = 0
    for c in CASES:
        clear_session(c["employee_id"])
        reset_employee_balances(c["employee_id"])
        r = runner(c["query"], employee_id=c["employee_id"], history=[])
        actual = r.get("tools", [])
        ans = (r.get("answer") or "").lower()
        metrics = r.get("metrics", {})
        tm = set(actual) == set(c["expected_tools"])
        am = all(k.lower() in ans for k in c["answer_contains"])
        if tm:
            tool_ok += 1
        total_latency += metrics.get("latency_ms", 0.0)
        total_prompt += metrics.get("prompt_tokens", 0)
        total_completion += metrics.get("completion_tokens", 0)
        results.append({
            "mode": mode_name,
            "id": c["id"],
            "tools": actual,
            "tool_match": tm,
            "answer_match": am,
            "metrics": metrics,
        })
        print(
            f"[{mode_name}] {c['id']}: tools={actual} tool_match={tm} answer_match={am} "
            f"latency_ms={metrics.get('latency_ms')} tokens=({metrics.get('prompt_tokens')},{metrics.get('completion_tokens')})"
        )

    avg_latency = round(total_latency / len(CASES), 2)
    print(
        f"\n[{mode_name}] Tool accuracy: {tool_ok}/{len(CASES)} = {100 * tool_ok / len(CASES):.1f}% | "
        f"Avg latency: {avg_latency}ms | Tokens: {total_prompt} prompt / {total_completion} completion\n"
    )
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["raw", "langgraph", "compare"], default="raw")
    args = parser.parse_args()

    init_relational_db()
    init_vector_db()

    runners = {"raw": run_agentic_workflow, "langgraph": run_langgraph_workflow}
    modes = ["raw", "langgraph"] if args.mode == "compare" else [args.mode]
    all_results = []
    for mode in modes:
        all_results.extend(_run_mode(mode, runners[mode]))

    Path("eval/results.json").write_text(json.dumps(all_results, indent=2))


if __name__ == "__main__":
    main()
