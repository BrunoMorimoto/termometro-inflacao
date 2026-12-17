"""Shared raw artifact storage with SHA-256 checksums and resilient HTTP fetching."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

logger = logging.getLogger(__name__)

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SAFE_EXT_RE = re.compile(r"^[A-Za-z0-9]+$")
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class RetryableHTTPStatusError(httpx.HTTPStatusError):
    """HTTP error raised for transient status codes eligible for retry."""


class RawArtifactMetadata(BaseModel):
    """Auditability manifest stored alongside each immutable raw download."""

    source: str
    dataset: str
    artifact_key: str
    url: str
    collected_at_utc: str
    vintage_date: str
    http_status: int
    content_bytes: int
    sha256: str
    file_path: str


def _validate_segment(value: str, label: str) -> str:
    if not _SAFE_SEGMENT_RE.fullmatch(value) or ".." in value:
        raise ValueError(
            f"Invalid {label} '{value}'. Must match [A-Za-z0-9][A-Za-z0-9._-]* without '..'."
        )
    return value


class RawStore:
    """Persist immutable raw official payloads with SHA-256 checksums and JSON metadata."""

    def __init__(self, raw_dir: Path) -> None:
        self.raw_dir = raw_dir

    def _source_dir(self, source: str) -> Path:
        safe_source = _validate_segment(source, "source")
        base_resolved = self.raw_dir.resolve()
        candidate = (base_resolved / safe_source).resolve()
        if candidate.parent != base_resolved:
            raise ValueError(f"Unsafe raw source path: '{source}'.")
        return self.raw_dir / safe_source

    def artifact_path(self, source: str, artifact_key: str, ext: str) -> Path:
        """Resolve and validate the target path for a raw artifact."""
        safe_key = _validate_segment(artifact_key, "artifact_key")
        clean_ext = ext.lstrip(".").lower()
        if not _SAFE_EXT_RE.fullmatch(clean_ext):
            raise ValueError(f"Invalid artifact extension '{ext}'.")
        return self._source_dir(source) / f"{safe_key}.{clean_ext}"

    def metadata_path(self, source: str, artifact_key: str) -> Path:
        """Resolve and validate the JSON metadata sidecar path for a raw artifact."""
        safe_key = _validate_segment(artifact_key, "artifact_key")
        return self._source_dir(source) / f"{safe_key}.meta.json"

    def has_artifact(self, source: str, artifact_key: str, ext: str) -> bool:
        """Return True when both the raw artifact and its metadata sidecar exist."""
        return (
            self.artifact_path(source, artifact_key, ext).is_file()
            and self.metadata_path(source, artifact_key).is_file()
        )

    def save_bytes(
        self,
        source: str,
        dataset: str,
        artifact_key: str,
        ext: str,
        content: bytes,
        url: str,
        http_status: int,
        vintage_date: str | None = None,
    ) -> RawArtifactMetadata:
        """Write raw bytes and SHA-256 metadata manifest to `data/raw/<source>/`."""
        artifact_file = self.artifact_path(source, artifact_key, ext)
        meta_file = self.metadata_path(source, artifact_key)
        artifact_file.parent.mkdir(parents=True, exist_ok=True)

        now_utc = datetime.now(UTC)
        resolved_vintage = vintage_date or now_utc.date().isoformat()
        digest = hashlib.sha256(content).hexdigest()

        artifact_file.write_bytes(content)
        metadata = RawArtifactMetadata(
            source=source,
            dataset=dataset,
            artifact_key=artifact_key,
            url=url,
            collected_at_utc=now_utc.isoformat(),
            vintage_date=resolved_vintage,
            http_status=http_status,
            content_bytes=len(content),
            sha256=digest,
            file_path=str(artifact_file),
        )
        meta_file.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")
        return metadata

    def read_bytes(self, source: str, artifact_key: str, ext: str) -> bytes:
        """Read cached raw bytes for a previously saved artifact."""
        artifact_file = self.artifact_path(source, artifact_key, ext)
        if not artifact_file.is_file():
            raise FileNotFoundError(f"Raw artifact not found: '{artifact_file}'.")
        return artifact_file.read_bytes()

    def read_metadata(self, source: str, artifact_key: str) -> RawArtifactMetadata:
        """Read JSON metadata manifest for a previously saved artifact."""
        meta_file = self.metadata_path(source, artifact_key)
        if not meta_file.is_file():
            raise FileNotFoundError(f"Raw metadata not found: '{meta_file}'.")
        return RawArtifactMetadata.model_validate_json(meta_file.read_text(encoding="utf-8"))


def build_http_client(timeout_seconds: float) -> httpx.Client:
    """Create a configured synchronous HTTPX client for official Brazilian data sources."""
    return httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers={"User-Agent": DEFAULT_USER_AGENT},
    )


def _is_retryable_exception(exc: BaseException) -> bool:
    return isinstance(
        exc,
        (httpx.TransportError, httpx.TimeoutException, RetryableHTTPStatusError),
    )


@retry(
    reraise=True,
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=12),
    retry=retry_if_exception(_is_retryable_exception),
    before_sleep=before_sleep_log(logger, logging.WARNING),
)
def fetch_with_retry(
    client: httpx.Client,
    url: str,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    """Perform an HTTP GET request with exponential backoff on transient failures."""
    response = client.get(url, params=params)
    if response.status_code in _RETRYABLE_STATUS_CODES:
        raise RetryableHTTPStatusError(
            f"Transient HTTP {response.status_code} from {response.request.url}",
            request=response.request,
            response=response,
        )
    response.raise_for_status()
    return response
