"""Application settings and Medallion directory management."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Field(default=Path("data"), description="Root Medallion data directory.")
    models_dir: Path = Field(default=Path("models"), description="Trained model artifacts folder.")
    random_seed: int = Field(default=42, ge=0, description="Deterministic seed for modeling.")
    log_level: str = Field(default="INFO", description="Structured application log level.")
    http_timeout_seconds: float = Field(default=60.0, gt=0.0, description="HTTP client timeout.")

    @property
    def raw_dir(self) -> Path:
        """Directory holding immutable official raw downloads and checksums."""
        return self.data_dir / "raw"

    @property
    def staging_dir(self) -> Path:
        """Directory holding cleaned and typed Parquet tables."""
        return self.data_dir / "staging"

    @property
    def marts_dir(self) -> Path:
        """Directory holding analytical DuckDB database and Parquet marts."""
        return self.data_dir / "marts"

    @property
    def features_dir(self) -> Path:
        """Directory holding reproducible temporal feature tables."""
        return self.data_dir / "features"

    @property
    def published_dir(self) -> Path:
        """Directory holding trimmed read-only snapshot for web deployment."""
        return self.data_dir / "published"

    @property
    def primary_duckdb_path(self) -> Path:
        """Primary read/write analytical DuckDB database path."""
        return self.marts_dir / "termometro_inflacao.duckdb"

    @property
    def published_duckdb_path(self) -> Path:
        """Trimmed read-only DuckDB snapshot path for published web UI."""
        return self.published_dir / "termometro_inflacao_web.duckdb"

    @property
    def duckdb_path(self) -> Path:
        """Resolve active DuckDB path, falling back to published snapshot when primary is absent."""
        if self.primary_duckdb_path.exists() or not self.published_duckdb_path.exists():
            return self.primary_duckdb_path
        return self.published_duckdb_path

    @property
    def is_published_snapshot(self) -> bool:
        """Return True when running strictly on the trimmed published snapshot database."""
        return (not self.primary_duckdb_path.exists()) and self.published_duckdb_path.exists()

    def ensure_directories(self) -> None:
        """Create all required Medallion and model directories idempotently."""
        for directory in (
            self.raw_dir,
            self.staging_dir,
            self.marts_dir,
            self.features_dir,
            self.published_dir,
            self.models_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
