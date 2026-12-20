"""Deterministic Python numerical fact-checker for LangGraph editorial bulletins."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field

_METRIC_SUFFIX_RE = re.compile(r"([+-]?\d+(?:[.,]\d+)?)\s*(?:%|p\.p\.|pp\b)", re.IGNORECASE)
_CURRENCY_RE = re.compile(r"R\$\s*([+-]?\d{1,3}(?:\.\d{3})*(?:,\d+)?|[+-]?\d+(?:[.,]\d+)?)")
_R2_RE = re.compile(
    r"R(?:\^2|²|2)\s*(?:ajustado\s*)?=\s*([+-]?\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)

DEFAULT_ALLOWED_CONSTANTS: frozenset[float] = frozenset({80.0, 95.0})


_HINT_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("livres", ("free_pp",)),
    ("monitorados", ("administered_pp",)),
    ("resíduo", ("residual_pp",)),
    ("soma dos grupos", ("explained_sum_pp",)),
    ("mm3m", ("diffusion_3m_ma_pct",)),
    ("difusão", ("diffusion_pct",)),
    ("produtos pesquisados", ("diffusion_pct",)),
    ("itens pesquisados", ("diffusion_pct",)),
    ("focus", ("focus_median_pct",)),
    ("rmse", ("mintrace_rmse_pp",)),
    ("ganho", ("mintrace_skill_vs_focus_pct",)),
    ("skill", ("mintrace_skill_vs_focus_pct",)),
    ("menor renda", ("low_income_12m_pct", "low_income_monthly_pct")),
    ("baixa renda", ("low_income_12m_pct", "low_income_monthly_pct")),
    ("alta renda", ("high_income_12m_pct", "high_income_monthly_pct")),
    ("diferença", ("gap_12m_pp", "gap_low_minus_high_pp")),
    ("r²", ("structural_r2",)),
    ("r^2", ("structural_r2",)),
    ("ic 80%", ("nowcast_lower_80_pct", "nowcast_upper_80_pct")),
    ("ic 95%", ("nowcast_lower_95_pct", "nowcast_upper_95_pct")),
    ("faixa mais provável", ("nowcast_lower_80_pct", "nowcast_upper_80_pct")),
    ("reconciliada", ("nowcast_top_group_pp",)),
)

_DOWNWARD_VERBS_RE = re.compile(
    r"\b(?:caiu|recuou|recuo de|queda de|aliviou|deflação de|reduziu|retração de)\b",
    re.IGNORECASE,
)
_UPWARD_VERBS_RE = re.compile(
    r"\b(?:subiu|alta de|avançou|disparou)\b",
    re.IGNORECASE,
)
_NEUTRAL_CONTEXT_RE = re.compile(
    r"\b(?:diferença|resíduo|ganho|skill|rmse|difusão|menor renda|baixa renda|alta renda|ic)\b",
    re.IGNORECASE,
)


class FactCheckAuditEntry(BaseModel):
    """Per-claim deterministic verification trace linking prose numbers to source metrics."""

    extracted_value: float
    matched_metric_key: str | None = None
    reference_value: float | None = None
    abs_diff: float | None = None
    status: Literal["verified", "allowed_constant", "unmatched", "polarity_mismatch"]


class FactCheckReport(BaseModel):
    """Structured deterministic verification outcome for a generated bulletin."""

    passed: bool
    checked_numbers: list[float]
    unmatched_numbers: list[float]
    required_metrics_missing: list[str]
    errors: list[str]
    audit_entries: list[FactCheckAuditEntry] = Field(default_factory=list)


def _parse_locale_number(raw: str) -> float:
    text = raw.strip().replace(" ", "")
    if "." in text and "," in text:
        # Brazilian thousands '.' + decimal ',' (e.g., 1.234,56)
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    return float(text)


def _extract_metric_mentions(
    text: str,
) -> list[tuple[float, str, Literal["pct", "pp", "brl", "r2"]]]:
    """Extract `(value, preceding_context, unit_kind)` tuples from Markdown prose."""
    mentions: list[tuple[float, str, Literal["pct", "pp", "brl", "r2"]]] = []
    for pattern, fixed_unit in (
        (_METRIC_SUFFIX_RE, None),
        (_CURRENCY_RE, "brl"),
        (_R2_RE, "r2"),
    ):
        for match in pattern.finditer(text):
            start = max(0, match.start() - 60)
            prev_ctx = text[start : match.start()]
            unit_kind: Literal["pct", "pp", "brl", "r2"]
            if fixed_unit is not None:
                unit_kind = fixed_unit
            else:
                unit_kind = "pct" if "%" in match.group(0) else "pp"
            mentions.append((_parse_locale_number(match.group(1)), prev_ctx, unit_kind))
    return mentions


def extract_metric_numbers(text: str) -> list[float]:
    """Extract quantitative metric numbers (%, p.p., R$, R²) from Markdown prose."""
    return [val for val, _, _ in _extract_metric_mentions(text)]


def _preferred_keys_from_context(prev_ctx: str) -> set[str]:
    lowered = prev_ctx.lower()
    best_pos = -1
    best_keys: set[str] = set()
    for kw, keys in _HINT_KEYWORDS:
        pos = lowered.rfind(kw)
        if pos > best_pos:
            best_pos = pos
            best_keys = set(keys)
    return best_keys


def _matches_reference(val: float, ref: float, tolerance: float) -> bool:
    return abs(val - ref) <= tolerance or abs(abs(val) - abs(ref)) <= tolerance


def verify_bulletin_numbers(
    summary_md: str,
    cited_metrics: dict[str, float],
    required_keys: list[str],
    tolerance: float = 0.015,
    allowed_constants: set[float] | frozenset[float] | None = None,
) -> FactCheckReport:
    """Verify every quantitative and directional claim in `summary_md` against `cited_metrics`."""
    constants = DEFAULT_ALLOWED_CONSTANTS if allowed_constants is None else allowed_constants
    mentions = _extract_metric_mentions(summary_md)
    checked = [val for val, _, _ in mentions]

    unmatched: list[float] = []
    polarity_errors: list[str] = []
    audit_entries: list[FactCheckAuditEntry] = []
    for val, prev_ctx, unit_kind in mentions:
        if any(abs(val - c) <= 1e-9 for c in constants):
            audit_entries.append(
                FactCheckAuditEntry(
                    extracted_value=val,
                    matched_metric_key="confidence_level_constant",
                    reference_value=val,
                    abs_diff=0.0,
                    status="allowed_constant",
                )
            )
            continue

        preferred_keys = _preferred_keys_from_context(prev_ctx)
        # Keep polarity check within the current clause so a previous sentence's verb
        # cannot flip the sign of the next metric (e.g. "recuo de 0,71%. A prévia aponta 0,78%").
        immediate_ctx = re.split(r"(?:\.\s+|[;\n])", prev_ctx[-42:])[-1]
        inferred_negative = bool(
            val > 0
            and not _NEUTRAL_CONTEXT_RE.search(immediate_ctx)
            and _DOWNWARD_VERBS_RE.search(immediate_ctx)
        )
        effective_val = -val if inferred_negative else val

        best_key: str | None = None
        best_ref: float | None = None
        best_diff = float("inf")
        best_rank = (float("inf"), float("inf"), float("inf"), float("inf"))
        for key, ref in cited_metrics.items():
            same_sign_diff = abs(effective_val - ref)
            abs_diff = abs(abs(effective_val) - abs(ref))
            if same_sign_diff <= tolerance:
                sign_pri = 0.0
                diff = same_sign_diff
            elif abs_diff <= tolerance:
                sign_pri = 1.0
                diff = abs_diff
            else:
                continue
            hint_pri = 0.0 if key in preferred_keys else 1.0
            unit_matches = (
                (unit_kind == "pct" and key.endswith("_pct"))
                or (unit_kind == "pp" and key.endswith("_pp"))
                or (unit_kind == "r2" and key == "structural_r2")
            )
            unit_pri = 0.0 if unit_matches else 1.0
            rank = (hint_pri, unit_pri, sign_pri, diff)
            if rank < best_rank:
                best_rank = rank
                best_diff = diff
                best_key = key
                best_ref = ref

        if best_key is not None and best_ref is not None:
            semantic_conflict = False
            if abs(best_ref) >= 0.05 and not _NEUTRAL_CONTEXT_RE.search(immediate_ctx):
                if _DOWNWARD_VERBS_RE.search(immediate_ctx) and best_ref > 0.05:
                    semantic_conflict = True
                    polarity_errors.append(
                        f"Semantic polarity mismatch for '{best_key}': downward verb paired "
                        f"with positive metric {best_ref:+.4f}."
                    )
                elif _UPWARD_VERBS_RE.search(immediate_ctx) and best_ref < -0.05:
                    semantic_conflict = True
                    polarity_errors.append(
                        f"Semantic polarity mismatch for '{best_key}': upward verb paired "
                        f"with negative metric {best_ref:+.4f}."
                    )

            audit_entries.append(
                FactCheckAuditEntry(
                    extracted_value=val,
                    matched_metric_key=best_key,
                    reference_value=best_ref,
                    abs_diff=round(best_diff, 6),
                    status="polarity_mismatch" if semantic_conflict else "verified",
                )
            )
        else:
            unmatched.append(val)
            audit_entries.append(
                FactCheckAuditEntry(
                    extracted_value=val,
                    status="unmatched",
                )
            )

    missing_required: list[str] = []
    for key in required_keys:
        if key not in cited_metrics:
            missing_required.append(key)
            continue
        ref = cited_metrics[key]
        if not any(_matches_reference(val, ref, tolerance) for val in checked):
            missing_required.append(key)

    errors: list[str] = []
    if unmatched:
        errors.append(
            f"Unverified numbers found in bulletin text not matching cited_metrics: {unmatched}"
        )
    if missing_required:
        errors.append(
            f"Required cited_metrics missing from bulletin text: {missing_required}"
        )
    errors.extend(polarity_errors)

    return FactCheckReport(
        passed=len(errors) == 0,
        checked_numbers=checked,
        unmatched_numbers=unmatched,
        required_metrics_missing=missing_required,
        errors=errors,
        audit_entries=audit_entries,
    )
