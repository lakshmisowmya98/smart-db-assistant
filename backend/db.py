"""Database connection + schema introspection.

Engine-agnostic via SQLAlchemy: the user supplies a connection string for
Postgres, MySQL, SQL Server, SQLite, etc., and everything below works the same.

Nothing here is persisted. Connections and their introspected schema live in an
in-memory registry keyed by a random connection id, for the life of the process.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine


@dataclass
class Connection:
    """A live engine plus its cached, introspected schema."""

    id: str
    engine: Engine
    dialect: str
    schema: dict[str, Any] = field(default_factory=dict)
    schema_text: str = ""


# In-memory registry — gone when the process stops. No app DB.
_CONNECTIONS: dict[str, Connection] = {}


# Maps a SQLAlchemy dialect to the pip package that provides its driver.
_DRIVER_HINTS = {
    "postgresql": "psycopg2-binary",
    "mysql": "pymysql   (and use mysql+pymysql:// in the URL)",
    "mariadb": "pymysql",
    "mssql": "pyodbc    (also needs the system ODBC Driver for SQL Server)",
    "oracle": "oracledb",
    "snowflake": "snowflake-sqlalchemy",
}


def connect(db_url: str) -> Connection:
    """Open an engine, verify it works, introspect the schema, and register it."""
    try:
        engine = create_engine(db_url, pool_pre_ping=True)
        # Fail fast if the credentials/host are wrong.
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except ModuleNotFoundError as e:
        # A required DB driver isn't installed — tell the user exactly what to do.
        dialect = db_url.split(":", 1)[0].split("+", 1)[0]
        hint = _DRIVER_HINTS.get(dialect, "the appropriate DB driver")
        raise RuntimeError(
            f"Missing driver for '{dialect}' ({e.name}). Install it with:  pip install {hint}"
        ) from e

    connection = Connection(
        id=uuid.uuid4().hex,
        engine=engine,
        dialect=engine.dialect.name,
    )
    connection.schema = introspect(engine)
    connection.schema_text = render_schema_text(connection.schema)
    _CONNECTIONS[connection.id] = connection
    return connection


def get(connection_id: str) -> Connection | None:
    return _CONNECTIONS.get(connection_id)


def introspect(engine: Engine) -> dict[str, Any]:
    """Read tables, columns, types, primary keys and foreign keys.

    Returns a plain dict so it can be cached and rendered to text for the LLM.
    """
    inspector = inspect(engine)
    tables: dict[str, Any] = {}

    for table_name in inspector.get_table_names():
        columns = []
        for col in inspector.get_columns(table_name):
            columns.append(
                {
                    "name": col["name"],
                    "type": str(col["type"]),
                    "nullable": col.get("nullable", True),
                }
            )

        pk = inspector.get_pk_constraint(table_name).get("constrained_columns", [])

        fks = []
        for fk in inspector.get_foreign_keys(table_name):
            fks.append(
                {
                    "columns": fk.get("constrained_columns", []),
                    "ref_table": fk.get("referred_table"),
                    "ref_columns": fk.get("referred_columns", []),
                }
            )

        tables[table_name] = {"columns": columns, "primary_key": pk, "foreign_keys": fks}

    return {"tables": tables}


def render_schema_text(schema: dict[str, Any]) -> str:
    """Turn the introspected schema into a compact text block for the LLM prompt.

    Sample values for low-cardinality columns could be added here later to
    improve SQL quality; kept lean for the MVP.
    """
    lines: list[str] = []
    for table_name, table in schema.get("tables", {}).items():
        lines.append(f"Table: {table_name}")
        pk = set(table.get("primary_key", []))
        for col in table["columns"]:
            flags = []
            if col["name"] in pk:
                flags.append("primary key")
            if not col["nullable"]:
                flags.append("not null")
            suffix = f"  [{', '.join(flags)}]" if flags else ""
            lines.append(f"  - {col['name']} ({col['type']}){suffix}")
        for fk in table.get("foreign_keys", []):
            cols = ", ".join(fk["columns"])
            ref_cols = ", ".join(fk["ref_columns"])
            lines.append(f"  FK: {cols} -> {fk['ref_table']}({ref_cols})")
        lines.append("")
    return "\n".join(lines).strip()
