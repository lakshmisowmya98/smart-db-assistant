"""FastAPI app wiring the pipeline together.

Endpoints:
  POST /connect   -> open a DB connection, introspect schema, return a connection id
  POST /query     -> NL -> SQL -> classify; run reads immediately, gate writes/destructive
  POST /execute   -> run a previously-confirmed destructive/write statement with a token
  GET  /          -> the dashboard UI

Stateless: no app database. Connections, schema, and confirmation tokens all live
in process memory only.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text

from . import config, db, impact, llm, sql_guard

app = FastAPI(title="NL-to-SQL Dashboard")

# Confirmation tokens for gated operations: token -> {connection_id, sql, expires}
_PENDING: dict[str, dict[str, Any]] = {}
_TOKEN_TTL = 120  # seconds


# ---------- request models ----------

class ConnectRequest(BaseModel):
    db_url: str | None = None  # falls back to TARGET_DB_URL from env


class QueryRequest(BaseModel):
    connection_id: str
    text: str


class ExecuteRequest(BaseModel):
    confirmation_token: str
    typed_phrase: str | None = None


# ---------- helpers ----------

def _run_select(connection: db.Connection, sql: str) -> dict[str, Any]:
    stmt = text(sql)
    with connection.engine.connect() as conn:
        if config.QUERY_TIMEOUT and connection.dialect == "postgresql":
            conn.execute(text(f"SET statement_timeout = {config.QUERY_TIMEOUT * 1000}"))
        result = conn.execute(stmt)
        columns = list(result.keys())
        rows = [list(r) for r in result.fetchall()]
    return {"columns": columns, "rows": rows, "row_count": len(rows)}


def _run_write(connection: db.Connection, sql: str) -> dict[str, Any]:
    # Wrap in a transaction so a mid-statement failure rolls back.
    with connection.engine.begin() as conn:
        result = conn.execute(text(sql))
        affected = result.rowcount if result.rowcount is not None else -1
    return {"rows_affected": affected}


# ---------- endpoints ----------

@app.post("/connect")
def connect(req: ConnectRequest) -> dict[str, Any]:
    db_url = req.db_url or config.TARGET_DB_URL
    if not db_url:
        raise HTTPException(400, "No db_url provided and TARGET_DB_URL is not set.")
    try:
        connection = db.connect(db_url)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Connection failed: {e}") from e

    return {
        "connection_id": connection.id,
        "dialect": connection.dialect,
        "tables": list(connection.schema.get("tables", {}).keys()),
        "schema_text": connection.schema_text,
    }


@app.post("/query")
def query(req: QueryRequest) -> dict[str, Any]:
    connection = db.get(req.connection_id)
    if connection is None:
        raise HTTPException(404, "Unknown connection_id. Reconnect.")

    try:
        gen = llm.generate_sql(req.text, connection.schema_text, connection.dialect)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, f"SQL generation failed: {e}") from e

    sql = gen["sql"]
    try:
        cls = sql_guard.classify(sql, connection.dialect)
    except sql_guard.SQLGuardError as e:
        raise HTTPException(400, str(e)) from e

    base = {
        "sql": sql,
        "explanation": gen["explanation"],
        "tier": cls.tier,
        "statement_type": cls.statement_type,
    }

    if cls.tier == sql_guard.BLOCKED:
        return {**base, "status": "blocked", "message": cls.reason}

    if cls.tier == sql_guard.READ:
        safe_sql = sql_guard.enforce_limit(sql, config.MAX_ROWS, connection.dialect)
        try:
            result = _run_select(connection, safe_sql)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"Query failed: {e}") from e
        return {**base, "sql": safe_sql, "status": "ok", "result": result}

    # WRITE or DESTRUCTIVE: do not execute. Build impact summary + confirmation token.
    summary = impact.analyze(connection, sql, cls.statement_type, cls.target_table)
    token = uuid.uuid4().hex
    _PENDING[token] = {
        "connection_id": connection.id,
        "sql": sql,
        "tier": cls.tier,
        "target_table": cls.target_table,
        "expires": time.time() + _TOKEN_TTL,
    }

    # Strong confirmation (typed table name) for the riskiest operations.
    requires_phrase = cls.statement_type in ("DROP", "TRUNCATE") or (
        cls.statement_type in ("DELETE", "UPDATE") and not impact._extract_where(sql, connection.dialect)
    )

    return {
        **base,
        "status": "confirm",
        "impact": summary,
        "confirmation_token": token,
        "required_phrase": cls.target_table if requires_phrase else None,
    }


@app.post("/execute")
def execute(req: ExecuteRequest) -> dict[str, Any]:
    pending = _PENDING.pop(req.confirmation_token, None)
    if pending is None:
        raise HTTPException(400, "Invalid or already-used confirmation token.")
    if time.time() > pending["expires"]:
        raise HTTPException(400, "Confirmation expired. Re-run the query.")

    connection = db.get(pending["connection_id"])
    if connection is None:
        raise HTTPException(404, "Connection no longer available. Reconnect.")

    # If a typed phrase was required, verify it matches the target table.
    if pending.get("target_table"):
        requires_phrase = pending["tier"] == sql_guard.DESTRUCTIVE
        if requires_phrase and req.typed_phrase != pending["target_table"]:
            # Re-stage the token so the user can retry without re-generating.
            _PENDING[req.confirmation_token] = pending
            raise HTTPException(400, "Typed phrase does not match the table name.")

    sql = pending["sql"]
    try:
        result = _run_write(connection, sql)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Execution failed: {e}") from e

    return {"status": "executed", "sql": sql, "result": result}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(Path(__file__).resolve().parent.parent / "frontend" / "index.html"))
