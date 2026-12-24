"""Database access layer.

Creates/opens the SQLite database from `database/schema.sql` and provides
thin helpers for executing parameterized queries. Uses SQLAlchemy Core so the
same code migrates to PostgreSQL by swapping the connection URL.
"""
from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from config.settings import DB_DIR, DB_PATH

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent.parent.parent / "database" / "schema.sql"


def get_engine(db_path: Path = DB_PATH) -> Engine:
    """Return a SQLAlchemy engine for the SQLite database (creating parent dir)."""
    DB_DIR.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{db_path}"
    engine = create_engine(url, future=True)
    return engine


def init_db(engine: Engine | None = None) -> Engine:
    """Create all tables from schema.sql if they do not already exist."""
    engine = engine or get_engine()
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with engine.begin() as conn:
        # Enable FK enforcement for this connection.
        conn.execute(text("PRAGMA foreign_keys = ON"))
        for statement in _split_statements(schema_sql):
            conn.execute(text(statement))
    logger.info("Database initialised at %s", engine.url)
    return engine


def _split_statements(schema_sql: str) -> list[str]:
    """Split a .sql file into individual executable statements.

    Both full-line comments (a line whose first non-space chars are '--') and
    trailing inline comments are removed, then the file is split on ';'.
    This schema contains no '--' inside string literals, so a simple strip is
    safe here.
    """
    lines = []
    for line in schema_sql.splitlines():
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        # Remove trailing inline comment.
        if "--" in line:
            line = line.split("--", 1)[0]
        if line.strip():
            lines.append(line)
    cleaned_sql = "\n".join(lines)
    statements: list[str] = []
    for block in cleaned_sql.split(";"):
        if block.strip():
            statements.append(block.strip())
    return statements


def run_query(engine: Engine, sql: str, params: dict | None = None):
    """Execute a read query and return rows as list of mappings."""
    with engine.connect() as conn:
        result = conn.execute(text(sql), params or {})
        return [dict(row._mapping) for row in result]


def upsert(engine: Engine, sql: str, rows: list[dict]) -> int:
    """Execute an insert/upsert for many rows; returns number of rows written."""
    if not rows:
        return 0
    with engine.begin() as conn:
        conn.execute(text(sql), rows)
    return len(rows)
