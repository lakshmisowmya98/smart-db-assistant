"""Deterministic SQL classification and safety enforcement.

The LLM only *proposes* SQL. This module — not the model — decides the risk
tier, blocks forbidden statements, and enforces a row LIMIT. Two independent
layers: the model is told to behave, and this parser enforces it regardless.
"""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

# Risk tiers
READ = "read"
WRITE = "write"
DESTRUCTIVE = "destructive"
BLOCKED = "blocked"

# Statement expression types per tier.
_READ_TYPES = (exp.Select,)
_WRITE_TYPES = (exp.Insert, exp.Update)
_DESTRUCTIVE_TYPES = (exp.Delete, exp.Drop, exp.TruncateTable, exp.Alter)
# Anything in here is refused outright regardless of tier.
_BLOCKED_TYPES = (exp.Grant, exp.Command)


@dataclass
class Classification:
    tier: str
    statement_type: str
    target_table: str | None
    reason: str = ""


class SQLGuardError(Exception):
    """Raised when SQL cannot be parsed or is explicitly blocked."""


# SQLAlchemy dialect names differ from sqlglot's. Translate, then validate.
_DIALECT_MAP = {
    "postgresql": "postgres",
    "mssql": "tsql",
    "mariadb": "mysql",
    "cockroachdb": "postgres",
}


def sqlglot_dialect(dialect: str | None) -> str | None:
    """Map a SQLAlchemy dialect to a sqlglot one, or None for generic parsing.

    Unknown engines fall back to dialect-agnostic parsing so ANY database works.
    """
    if not dialect:
        return None
    mapped = _DIALECT_MAP.get(dialect, dialect)
    try:
        sqlglot.Dialect.get_or_raise(mapped)
        return mapped
    except Exception:  # noqa: BLE001 - unknown dialect -> parse generically
        return None


def _target_table(node: exp.Expression) -> str | None:
    table = node.find(exp.Table)
    return table.name if table else None


def classify(sql: str, dialect: str | None = None) -> Classification:
    """Parse one SQL statement and assign a risk tier.

    Multiple statements (a possible injection vector) are blocked.
    """
    sql = sql.strip().rstrip(";").strip()
    try:
        statements = sqlglot.parse(sql, read=sqlglot_dialect(dialect))
    except Exception as e:  # noqa: BLE001 - surface a clean message
        raise SQLGuardError(f"Could not parse SQL: {e}") from e

    statements = [s for s in statements if s is not None]
    if len(statements) == 0:
        raise SQLGuardError("No SQL statement found.")
    if len(statements) > 1:
        raise SQLGuardError("Multiple statements are not allowed.")

    node = statements[0]

    if isinstance(node, _BLOCKED_TYPES):
        return Classification(BLOCKED, node.key.upper(), None, "Statement type not permitted.")
    if isinstance(node, _DESTRUCTIVE_TYPES):
        return Classification(DESTRUCTIVE, node.key.upper(), _target_table(node))
    if isinstance(node, _WRITE_TYPES):
        return Classification(WRITE, node.key.upper(), _target_table(node))
    if isinstance(node, _READ_TYPES):
        return Classification(READ, node.key.upper(), _target_table(node))

    # Unknown / unhandled statement type -> block by default.
    return Classification(BLOCKED, node.key.upper(), None, "Unrecognized statement type.")


def enforce_limit(sql: str, max_rows: int, dialect: str | None = None) -> str:
    """Add or tighten a LIMIT on a SELECT so it can't return unbounded rows."""
    sql = sql.strip().rstrip(";").strip()
    d = sqlglot_dialect(dialect)
    try:
        node = sqlglot.parse_one(sql, read=d)
    except Exception as e:  # noqa: BLE001
        raise SQLGuardError(f"Could not parse SQL: {e}") from e

    if not isinstance(node, exp.Select):
        return sql

    existing = node.args.get("limit")
    if existing is not None:
        try:
            current = int(existing.expression.this)
            if current <= max_rows:
                return node.sql(dialect=d)
        except (AttributeError, ValueError, TypeError):
            pass  # weird limit expression — just clamp it below

    node = node.limit(max_rows)
    return node.sql(dialect=d)
