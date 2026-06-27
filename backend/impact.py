"""Blast-radius analysis for destructive operations.

Before a DELETE / DROP / TRUNCATE / UPDATE runs, we compute how much it would
affect using cheap read-only queries, so the user can confirm with full
knowledge. This never executes the destructive statement itself.
"""
from __future__ import annotations

from typing import Any

import sqlglot
from sqlalchemy import text

from .db import Connection
from .sql_guard import sqlglot_dialect


def analyze(connection: Connection, sql: str, statement_type: str, target_table: str | None) -> dict[str, Any]:
    """Return a human-readable impact summary for a destructive/write statement."""
    summary: dict[str, Any] = {
        "operation": statement_type,
        "target_table": target_table,
        "rows_affected": None,
        "total_rows": None,
        "notes": [],
    }

    if not target_table:
        summary["notes"].append("Could not determine target table.")
        return summary

    dialect = connection.dialect

    # Total rows in the table (context for the percentage).
    summary["total_rows"] = _safe_count(connection, f"SELECT COUNT(*) FROM {target_table}")

    if statement_type in ("DELETE", "UPDATE"):
        where = _extract_where(sql, dialect)
        if where:
            count_sql = f"SELECT COUNT(*) FROM {target_table} WHERE {where}"
            summary["rows_affected"] = _safe_count(connection, count_sql)
        else:
            # No WHERE clause means the whole table.
            summary["rows_affected"] = summary["total_rows"]
            summary["notes"].append(
                f"No WHERE clause — this affects EVERY row in '{target_table}'."
            )
    elif statement_type == "TRUNCATE":
        summary["rows_affected"] = summary["total_rows"]
        summary["notes"].append("TRUNCATE removes all rows and cannot be rolled back on most engines.")
    elif statement_type == "DROP":
        summary["rows_affected"] = summary["total_rows"]
        summary["notes"].append(f"DROP removes the entire '{target_table}' table definition and all its data.")

    # Warn about child tables that reference this one (FK cascade / block).
    dependents = _dependent_tables(connection, target_table)
    if dependents:
        summary["notes"].append(
            "Referenced by foreign keys in: " + ", ".join(dependents)
            + " — the operation may cascade or be blocked."
        )

    summary["reversible"] = False  # No automatic backup in the MVP.
    return summary


def _safe_count(connection: Connection, sql: str) -> int | None:
    try:
        with connection.engine.connect() as conn:
            return int(conn.execute(text(sql)).scalar() or 0)
    except Exception:  # noqa: BLE001 - impact analysis must never crash the request
        return None


def _extract_where(sql: str, dialect: str | None) -> str | None:
    d = sqlglot_dialect(dialect)
    try:
        node = sqlglot.parse_one(sql, read=d)
    except Exception:  # noqa: BLE001
        return None
    where = node.args.get("where")
    if where is None:
        return None
    return where.this.sql(dialect=d)


def _dependent_tables(connection: Connection, target_table: str) -> list[str]:
    dependents = []
    for name, table in connection.schema.get("tables", {}).items():
        for fk in table.get("foreign_keys", []):
            if fk.get("ref_table") == target_table:
                dependents.append(name)
    return dependents
