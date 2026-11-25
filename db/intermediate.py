from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

import pyodbc

from config import settings

logger = logging.getLogger("etl.db")

REQUIRED_TABLES = ("PRODUCT", "USERS", "SORDER", "SORDER_LINE")


@contextmanager
def connect() -> Iterator[pyodbc.Connection]:
    conn = pyodbc.connect(settings.odbc_connect_string, autocommit=False, timeout=30)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_schema() -> None:
    """Verify connection and the staging tables exist (schema owned by client)."""
    with connect() as conn:
        rows = fetchall(
            conn,
            "SELECT name FROM sys.tables WHERE name IN ('PRODUCT', 'USERS', 'SORDER', 'SORDER_LINE')",
        )

    found = {r["name"] for r in rows}
    missing = [name for name in REQUIRED_TABLES if name not in found]
    if missing:
        raise RuntimeError(
            f"Intermediate DB '{settings.MSSQL_DATABASE}' is missing {', '.join(missing)} table. "
            "Point MSSQL_DATABASE at the client-provided intermediate database."
        )
    logger.info("Intermediate DB schema OK (%s) — %s", settings.MSSQL_DATABASE, ", ".join(REQUIRED_TABLES))


def fetchall(conn: pyodbc.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def execute(conn: pyodbc.Connection, sql: str, params: tuple = ()) -> None:
    conn.cursor().execute(sql, params)
