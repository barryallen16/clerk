import argparse

from agent.orchestrator import clear_session, run_agentic_workflow
from database.relational import init_relational_db, reset_employee_balances
from database.vector import init_vector_db


def setup():
    print("Initializing Clerk local databases...")
    init_relational_db()
    init_vector_db()
    print("Clerk ready.\n")


def _reset_demo_state(employee_id: str):
    clear_session(employee_id)
    reset_employee_balances(employee_id)


def run_cli(runner=run_agentic_workflow):
    parser = argparse.ArgumentParser()
    parser.add_argument("--employee-id", default="EMP123")
    parser.add_argument("query", nargs="*")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    setup()
    if args.demo:
        _reset_demo_state(args.employee_id)
        for q in [
            "Do I need a doctor's note for 3 days sick leave?",
            "Deduct 2 casual leave days starting 2026-06-10",
        ]:
            print(f"> Query: {q}")
            res = runner(q, employee_id=args.employee_id)
            print(f"Tools called: {res.get('tools')}")
            print(f"Answer: {res.get('answer')}\n")
        return
    if args.query:
        res = runner(" ".join(args.query), employee_id=args.employee_id)
        print(f"Tools called: {res.get('tools')}")
        print(f"Answer: {res.get('answer')}")
        return
    print("Interactive mode. Type 'exit' to quit.")
    while True:
        q = input("> ").strip()
        if not q or q.lower() in {"exit", "quit"}:
            break
        res = runner(q, employee_id=args.employee_id)
        print(f"\n{res.get('answer')}\n")


def main():
    run_cli()


if __name__ == "__main__":
    main()