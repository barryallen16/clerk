# Design and trade-offs

## Why local inference

The database holds HR records.
Sending employee records and internal policy questions to a hosted cloud API creates privacy and compliance exposure.
Running inference locally keeps all data on the machine, at the cost of smaller model capacity and dependence on local hardware.

## Why RAG instead of fine-tuning

HR policies change often.
Fine-tuning model weights for every policy edit takes too long and requires GPU runs.
Keeping policies in ChromaDB as section-level Markdown chunks means an update is one Markdown edit and a re-index.

## Why structured tool calling instead of raw SQL

The model never writes SQL.
It calls typed Python functions defined by strict JSON schemas, which blocks prompt-injected queries and hallucinated table names.
Each new action requires writing and registering a new tool handler.

## Orchestration, MCP, and evaluation

The default loop in `agent/orchestrator.py` and the LangGraph implementation in `agent/graph.py` share the same tools and database layer.
`mcp_server.py` wraps those same tools over stdio so external MCP clients can call them without going through FastAPI.
`eval/run_eval.py` runs 14 fixed scenarios (`eval/cases.py`) against an isolated temporary database and supports `--mode compare` to benchmark orchestrator modes on the same cases.

## Trade-offs accepted

Session history is stored in SQLite (`sessions` table) keyed by employee ID and capped at a 20-message sliding window so prompts do not overflow small local context windows.
Caller identity relies on the `X-Employee-ID` header, and mismatched body IDs return `403 Forbidden`.
SQLite handles local single-user workloads and needs to be swapped for PostgreSQL with connection pooling before multi-user deployment.

## Next steps

- Combine BM25 keyword matching with vector search and a cross-encoder reranker.
- Add a pending-approval state machine for leave requests instead of immediate balance deductions.
- Validate signed JWTs at an API gateway in front of FastAPI.
