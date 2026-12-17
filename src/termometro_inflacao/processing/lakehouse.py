"""Delta Lake table management with Polars interoperability and time travel."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import polars as pl
from deltalake import DeltaTable, write_deltalake

_SAFE_TABLE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class DeltaLakeManager:
    """Manage local Delta Lake tables for Medallion storage and vintage time travel."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir

    def table_path(self, table_name: str) -> Path:
        """Validate and resolve a single-segment Delta table path under `base_dir`."""
        if not _SAFE_TABLE_NAME_RE.fullmatch(table_name):
            raise ValueError(
                f"Invalid Delta table name '{table_name}'. "
                "Use a single segment matching [A-Za-z0-9][A-Za-z0-9_-]*."
            )
        base_resolved = self.base_dir.resolve()
        candidate = (base_resolved / table_name).resolve()
        if candidate.parent != base_resolved:
            raise ValueError(f"Unsafe Delta table path outside base_dir: '{table_name}'.")
        return self.base_dir / table_name

    def table_exists(self, table_name: str) -> bool:
        """Return True when a valid `_delta_log` directory exists for the table."""
        target = self.table_path(table_name)
        return (target / "_delta_log").is_dir()

    def write_table(
        self,
        table_name: str,
        df: pl.DataFrame,
        mode: Literal["overwrite", "append", "error", "ignore"] = "overwrite",
        schema_mode: Literal["merge", "overwrite"] | None = None,
        partition_by: list[str] | None = None,
    ) -> int:
        """Write a Polars DataFrame to a Delta Lake table and return the new version."""
        target = self.table_path(table_name)
        target.mkdir(parents=True, exist_ok=True)

        write_kwargs: dict[str, Any] = {"mode": mode}
        if schema_mode is not None:
            write_kwargs["schema_mode"] = schema_mode
        if partition_by is not None:
            write_kwargs["partition_by"] = partition_by

        write_deltalake(str(target), df.to_arrow(), **write_kwargs)
        return self.current_version(table_name)

    def read_table(
        self,
        table_name: str,
        version: int | None = None,
        columns: list[str] | None = None,
    ) -> pl.DataFrame:
        """Read a Delta Lake table (optionally at a specific version) as a Polars DataFrame."""
        target = self.table_path(table_name)
        if not self.table_exists(table_name):
            raise FileNotFoundError(f"Delta table '{table_name}' does not exist at '{target}'.")

        dt = DeltaTable(str(target), version=version)
        arrow_table = dt.to_pyarrow_table(columns=columns, engine="datafusion")
        result = pl.from_arrow(arrow_table)
        if not isinstance(result, pl.DataFrame):
            raise TypeError(f"Expected Polars DataFrame from Arrow conversion, got {type(result)}.")
        return result

    def current_version(self, table_name: str) -> int:
        """Return the latest committed integer version of a Delta table."""
        target = self.table_path(table_name)
        if not self.table_exists(table_name):
            raise FileNotFoundError(f"Delta table '{table_name}' does not exist at '{target}'.")
        return int(DeltaTable(str(target)).version())

    def history(self, table_name: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Return commit history entries for a Delta table."""
        target = self.table_path(table_name)
        if not self.table_exists(table_name):
            raise FileNotFoundError(f"Delta table '{table_name}' does not exist at '{target}'.")
        return list(DeltaTable(str(target)).history(limit=limit))

    def list_tables(self) -> list[str]:
        """Return sorted Delta table names present under `base_dir`."""
        if not self.base_dir.exists():
            return []
        return sorted(
            entry.name
            for entry in self.base_dir.iterdir()
            if entry.is_dir() and (entry / "_delta_log").is_dir()
        )
