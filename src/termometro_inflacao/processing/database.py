"""DuckDB connection lifecycle and parameterized query helpers."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import duckdb


class DuckDBManager:
    """Manage DuckDB connections and safe parameterized SQL execution."""

    def __init__(self, db_path: Path, read_only: bool = False) -> None:
        self.db_path = db_path
        self.read_only = read_only

    @contextmanager
    def connect(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Open a scoped DuckDB connection, creating parent folders if writable."""
        if not self.read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        connection = duckdb.connect(str(self.db_path), read_only=self.read_only)
        try:
            yield connection
        finally:
            connection.close()

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> None:
        """Execute a parameterized SQL statement."""
        with self.connect() as conn:
            conn.execute(sql, list(params) if params is not None else [])

    def fetch_all(self, sql: str, params: Sequence[Any] | None = None) -> list[tuple[Any, ...]]:
        """Execute a parameterized SQL query and return all resulting rows."""
        with self.connect() as conn:
            cursor = conn.execute(sql, list(params) if params is not None else [])
            return cursor.fetchall()

    def table_exists(self, table_name: str, schema_name: str = "main") -> bool:
        """Check whether a table exists in the target DuckDB schema."""
        if not self.db_path.exists():
            return False
        rows = self.fetch_all(
            """
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = ? AND table_name = ?
            LIMIT 1
            """,
            [schema_name, table_name],
        )
        return len(rows) > 0

    def list_tables(self, schema_name: str = "main") -> list[str]:
        """Return sorted table names present in the target DuckDB schema."""
        if not self.db_path.exists():
            return []
        rows = self.fetch_all(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = ?
            ORDER BY table_name
            """,
            [schema_name],
        )
        return [str(row[0]) for row in rows]
