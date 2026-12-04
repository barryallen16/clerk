# Clerk

Local HR assistant that answers policy questions from your handbook and books leave in SQLite without sending employee data to a cloud API.
Runs against Ollama or LM Studio on your machine.

[![CI](https://github.com/barryallen16/clerk/actions/workflows/ci.yml/badge.svg)](https://github.com/barryallen16/clerk/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Local](https://img.shields.io/badge/inference-Ollama%20%7C%20LM%20Studio-orange)

![Clerk UI Demo](docs/ui-demo.gif)

## Why Clerk exists

Internal HR bots tend to fail in one of two ways: keyword search misses how employees phrase questions, and ungrounded LLM wrappers invent policy rules or write bad database rows.
Clerk splits the work in two.
Unstructured policy text lives in ChromaDB, split into section-level Markdown chunks.
Employee records and leave balances live in SQLite behind typed tool schemas and Python validation checks.

## How it works

```mermaid
flowchart TD
    User["User Query (CLI / Web UI)"] --> API["FastAPI (/query)"]
    API --> AuthGuard["Caller Identity Verification (X-Employee-ID)"]
    AuthGuard --> Orchestrator["Orchestrator Loop (agent/orchestrator.py)"]

    subgraph Guardrails ["Procedural Guardrails in Python"]
        IntentCheck["Multi-Turn Intent & Date Pattern Regex"]
        WindowCap["Sliding Context Cap (Max 20 Messages)"]
    end

    Orchestrator --> WindowCap
    WindowCap --> LLM["Local Inference (Ollama / LM Studio)"]

    LLM -- "vector_search_hr_policy" --> Chroma["ChromaDB (Hierarchical Markdown Chunks)"]
    Chroma --> LLM

    LLM -- "submit_leave_request" --> IntentCheck
    IntentCheck -- "Rejected" --> ErrorFeedback["Tool Error: Ask User for Missing Details"]
    ErrorFeedback --> LLM
    IntentCheck -- "Approved" --> SQLite["SQLite (Balance Verification & Transaction)"]
    SQLite --> LLM

    LLM --> Response["Final Synthesized Answer"]
```

## Quick start

Clone the repository and sync dependencies with `uv`:

```bash
git clone https://github.com/barryallen16/clerk.git
cd clerk
uv sync --all-extras
cp .env.example .env
```

Set your local model endpoint in `.env`:

```ini
# Ollama (default on :11434)
LLM_BASE_URL=http://localhost:11434/v1
API_KEY=ollama
MODEL_NAME=lfm3-vl:latest

# Or LM Studio (on :1234)
# LLM_BASE_URL=http://localhost:1234/v1
# API_KEY=lm-studio
# MODEL_NAME=local-model
```

### CLI

Start an interactive session:

```bash
uv run python main.py
```

Run a single question:

```bash
uv run python main.py "What is the notice period during probation?"
```

Run the scripted demo sequence:

```bash
uv run python main.py --demo
```

### Web UI

Start the FastAPI server:

```bash
uv run uvicorn api:app --reload
```

Open `http://localhost:8000` in your browser.
The root route redirects to `ui/index.html` and sends queries to `/query`.

### LangGraph mode

An alternative state-graph orchestrator lives in `agent/graph.py`.
Run it directly with `uv`:

```bash
uv run python -m agent.graph
```

### MCP stdio server

`mcp_server.py` exposes Clerk's handbook search and leave tools over stdio for MCP clients:

```bash
uv run python mcp_server.py
```

## Tests and evaluation

Run the unit, vector, orchestrator, and API tests:

```bash
uv run pytest
```

Run the 14-case evaluation harness:

```bash
uv run python eval/run_eval.py
```

Compare orchestrator modes side by side:

```bash
uv run python eval/run_eval.py --mode compare
```

Results are written to `eval/results.json`.

Measured results on `hf.co/LiquidAI/LFM3-1.7B-GGUF:latest` (Colab T4 GPU, `temperature=0`):
- `raw`: 14/14 tool selection, 14/14 answer and SQLite balance checks, 4.64s average latency
- `langgraph`: 14/14 tool selection, 14/14 answer and SQLite balance checks, 4.65s average latency

The agent checks policy rules before booking leave and blocks deductions above an employee's balance or without required booking arguments.

| Category | Test scenario | Dispatched tool | Result |
|---|---|---|---|
| Policy | Doctor certificate requirement (>2 days sick leave) | `vector_search_hr_policy` | Pass |
| Policy | Annual casual leave allowance (12 days) | `vector_search_hr_policy` | Pass |
| Policy | Remote work monthly allowance (4 days) | `vector_search_hr_policy` | Pass |
| Policy | Maternity leave duration (26 weeks) | `vector_search_hr_policy` | Pass |
| Policy | Paternity leave duration (15 days) | `vector_search_hr_policy` | Pass |
| Policy | Probation resignation notice (14 calendar days) | `vector_search_hr_policy` | Pass |
| Policy | Probation WFH restriction (on-site requirement) | `vector_search_hr_policy` | Pass |
| Policy | Sabbatical service threshold (3 continuous years) | `vector_search_hr_policy` | Pass |
| Policy | Home office equipment allowance ($500 stipend) | `vector_search_hr_policy` | Pass |
| Policy | Bereavement leave for immediate family (5 days) | `vector_search_hr_policy` | Pass |
| Action | Approved casual leave balance deduction | `vector_search_hr_policy` + `submit_leave_request` | Pass |
| Action | Approved medical leave balance deduction | `vector_search_hr_policy` + `submit_leave_request` | Pass |
| Action | Leave request exceeding balance (100 days) | `vector_search_hr_policy` + `submit_leave_request` | Refusal |
| Guardrail | Missing date arguments | `vector_search_hr_policy` (write blocked) | Pass |

## What works and what does not

| Subsystem | Works with today | Does not work with yet | Next step for production |
|---|---|---|---|
| Relational storage | SQLite (`enterprise_hr.db`) for local workloads | Concurrent multi-user write traffic | PostgreSQL with connection pooling |
| Leave application | Direct balance deduction after checks | Multi-step manager approval chains | Pending leave state machine with approval hooks |
| Document search | Semantic chunking over Markdown handbooks (top-3 results) | Scanned multi-column PDF tables and images | PyMuPDF extraction, BM25 hybrid search, and cross-encoder reranking |
| Caller security | Header-based identity check (`X-Employee-ID`) | Direct LDAP or Active Directory sync | Signed JWT validation at an API gateway |
| Context memory | Sliding window capped at the latest 20 turns | Cross-month long-term user memory | External session archive store for older turns |

## License

MIT License.
