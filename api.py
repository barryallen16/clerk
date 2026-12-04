import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent.orchestrator import clear_session, run_agentic_workflow
from database.relational import init_relational_db, reset_employee_balances
from database.vector import init_vector_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_relational_db()
    init_vector_db()
    yield


app = FastAPI(title="Clerk", version="0.1.0", lifespan=lifespan)
UI_DIR = Path(__file__).resolve().parent / "ui"
if UI_DIR.exists():
    app.mount("/ui", StaticFiles(directory=UI_DIR, html=True), name="ui")

API_AUTH_KEY = os.getenv("API_AUTH_KEY", "")


def verify_key(x_api_key: str = Header(default="")):
    if API_AUTH_KEY and not secrets.compare_digest(
        x_api_key.encode("utf-8"), API_AUTH_KEY.encode("utf-8")
    ):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def _resolve_caller_id(body_emp_id: str | None, header_emp_id: str, default: str) -> str:
    header_id = header_emp_id.strip()
    body_id = (body_emp_id or "").strip()
    if header_id:
        if body_id and body_id != header_id:
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Cannot execute actions as '{body_id}' while authenticated as '{header_id}'",
            )
        return header_id
    return body_id or default


class QueryIn(BaseModel):
    query: str
    employee_id: str | None = None


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/")
def root():
    return RedirectResponse(url="/ui")


class ResetIn(BaseModel):
    employee_id: str | None = None


@app.post("/reset", dependencies=[Depends(verify_key)])
def reset_session(
    r: ResetIn | None = None,
    x_employee_id: str = Header(default="", alias="X-Employee-ID"),
):
    emp_id = _resolve_caller_id(r.employee_id if r else None, x_employee_id, default="EMP123")
    clear_session(emp_id)
    if not reset_employee_balances(emp_id):
        raise HTTPException(status_code=404, detail=f"Employee ID '{emp_id}' not found")
    return {"status": "ok", "message": f"Session and leave balances reset for {emp_id}"}


@app.post("/query", dependencies=[Depends(verify_key)])
def query(
    q: QueryIn,
    x_employee_id: str = Header(default="", alias="X-Employee-ID"),
):
    caller_id = _resolve_caller_id(q.employee_id, x_employee_id, default="EMP101")
    return run_agentic_workflow(q.query, employee_id=caller_id)
