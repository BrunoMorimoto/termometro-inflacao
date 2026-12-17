"""Batch LangGraph multi-agent editorial and deterministic fact-checking workflows."""

from __future__ import annotations

from termometro_inflacao.agents.editorial_graph import (
    AgentTraceStep,
    BulletinRecord,
    EditorialRunOutcome,
    EditorialState,
    build_editorial_graph,
    generate_editorial_bulletins,
)
from termometro_inflacao.agents.fact_checker import (
    FactCheckAuditEntry,
    FactCheckReport,
    extract_metric_numbers,
    verify_bulletin_numbers,
)
from termometro_inflacao.agents.writer import (
    EditorialDraft,
    WriterFn,
    generate_deterministic_draft,
    generate_llm_draft,
    resolve_writer_mode,
)

__all__ = [
    "AgentTraceStep",
    "BulletinRecord",
    "EditorialDraft",
    "EditorialRunOutcome",
    "EditorialState",
    "FactCheckAuditEntry",
    "FactCheckReport",
    "WriterFn",
    "build_editorial_graph",
    "extract_metric_numbers",
    "generate_deterministic_draft",
    "generate_editorial_bulletins",
    "generate_llm_draft",
    "resolve_writer_mode",
    "verify_bulletin_numbers",
]
