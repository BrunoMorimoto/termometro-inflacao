"""Application settings and Medallion directory management."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, SecretStr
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
    dagster_home: Path = Field(
        default=Path(".dagster"),
        description="Local Dagster storage and run history directory.",
    )
    random_seed: int = Field(default=42, ge=0, description="Deterministic seed for modeling.")
    log_level: str = Field(default="INFO", description="Structured application log level.")
    http_timeout_seconds: float = Field(default=60.0, gt=0.0, description="HTTP client timeout.")
    llm_provider: str = Field(
        default="gemini",
        description="LLM provider identifier for Phase 4 batch editorial agents.",
    )
    llm_model: str = Field(
        default="gemini-3.5-flash-lite",
        description="LLM model identifier for Phase 4 batch editorial agents.",
    )
    gemini_api_key: SecretStr | None = Field(
        default=None,
        exclude=True,
        description="Optional Gemini API key loaded from environment or .env.",
    )
    openai_api_key: SecretStr | None = Field(
        default=None,
        exclude=True,
        description="Optional OpenAI API key loaded from environment or .env.",
    )

    def get_llm_api_key(self, provider: str) -> str | None:
        """Resolve a configured LLM API key safely without exposing its value."""
        normalized = provider.lower().strip()
        if normalized == "gemini":
            if self.gemini_api_key is not None:
                val = self.gemini_api_key.get_secret_value().strip()
                if val:
                    return val
            env_val = os.getenv("GEMINI_API_KEY", "").strip()
            return env_val or None
        if normalized == "openai":
            if self.openai_api_key is not None:
                val = self.openai_api_key.get_secret_value().strip()
                if val:
                    return val
            env_val = os.getenv("OPENAI_API_KEY", "").strip()
            return env_val or None
        return None

    @property
    def raw_dir(self) -> Path:
        """Directory holding immutable official raw downloads and checksums."""
        return self.data_dir / "raw"

    @property
    def staging_dir(self) -> Path:
        """Directory holding cleaned and typed Delta Lake staging tables."""
        return self.data_dir / "staging"

    @property
    def marts_dir(self) -> Path:
        """Directory holding analytical Delta tables, DuckDB database, and Parquet marts."""
        return self.data_dir / "marts"

    @property
    def features_dir(self) -> Path:
        """Directory holding reproducible vintage-hygienic Delta feature tables."""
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
