"""Honest presentation of a consult result (#660).

The consult surface used to open every answer with ``### Chairman's Synthesis``
regardless of what happened, and to append the "N of M models" disclosure below
the content. A field report on v0.45.1 showed what that costs: a ``high``-tier
run lost the chairman and one member to timeout, fell back to a single surviving
member's *raw response*, and presented it under a heading that was wrong twice —
it was not a synthesis, and the chairman is what failed.

The disclosure is not merely a sampling caveat, either. Models that time out are
the slowest, which are generally the strongest reasoners, so the survivor set is
skewed toward the faster and weaker members. A reader who skims past a footnote
treats one fast model's take as a deliberated verdict.

So the rules here are:

1. The heading is a function of the outcome, never a constant.
2. Degradation is disclosed *above* the content it qualifies.
3. A machine-readable block accompanies every answer — emitted unconditionally,
   because a block that appears only on failure is one more thing a caller has
   to detect by parsing prose.

Pure functions, no I/O: the council decides what happened, this module only says
so. Consumed by ``mcp_server.consult_council``.
"""

import json
from typing import Any, Dict, List, Optional

from llm_council.council_rankings import borda_score_text

__all__ = [
    "responded_models",
    "failed_models",
    "peer_review_ran",
    "synthesis_heading",
    "degradation_notice",
    "status_block",
    "render_consult_body",
    "ON_PARTIAL_MODES",
    "is_partial",
    "incomplete_error",
    "render_raw_responses",
    "tier_line",
    "evidence_notes",
    "verdict_section",
    "dissent_section",
    "rankings_section",
    "quality_metrics_section",
    "details_section",
]

# Synthesis types that mean "stage 2 never ran" — the quick_synthesis fallback
# path skips peer review entirely, which is most of what a council *is*.
_NO_PEER_REVIEW = frozenset({"partial", "stage1_only", "single_model_raw", "none"})

_OK = "ok"


def responded_models(model_responses: Dict[str, Dict[str, Any]]) -> List[str]:
    """Models that returned a usable stage-1 response."""
    return [m for m, info in model_responses.items() if info.get("status") == _OK]


def failed_models(model_responses: Dict[str, Dict[str, Any]]) -> List[Dict[str, str]]:
    """Every model that did not respond, with the reason it didn't."""
    return [
        {"model": model, "status": info.get("status", "unknown")}
        for model, info in model_responses.items()
        if info.get("status") != _OK
    ]


def peer_review_ran(metadata: Dict[str, Any]) -> bool:
    """Whether stage 2 completed — the difference between a council and a poll."""
    return metadata.get("synthesis_type", "none") not in _NO_PEER_REVIEW


def _counts(metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]) -> tuple:
    """(responded, requested), preferring the council's own accounting.

    ``completed_models`` can legitimately differ from the number of ok statuses
    (a model may answer stage 1 and then drop out), so trust metadata first and
    fall back to counting only when it is absent.
    """
    responded = metadata.get("completed_models")
    if responded is None:
        responded = len(responded_models(model_responses))
    requested = metadata.get("requested_models")
    if requested is None:
        requested = len(model_responses) or responded
    return responded, requested


def synthesis_heading(metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]) -> str:
    """The heading this particular result has earned.

    ``### Chairman's Synthesis`` is reserved for output the chairman actually
    produced. Everything else says what it is in the heading itself, because
    that is the one line a skim-reader is guaranteed to see.
    """
    status = metadata.get("status")
    synthesis_type = metadata.get("synthesis_type")
    responded, requested = _counts(metadata, model_responses)

    if status == "failed" or synthesis_type == "none":
        return "### Council Failed"

    if synthesis_type == "single_model_raw":
        # Not a synthesis at all: the chairman failed, so this is one surviving
        # member's raw text, chosen arbitrarily among the survivors.
        source = metadata.get("fallback_source_model", "unknown model")
        return (
            f"### Single-model response from {source} — council incomplete "
            f"({responded}/{requested}), chairman unavailable"
        )

    if synthesis_type in _NO_PEER_REVIEW:
        # quick_synthesis did produce a synthesis, but over stage-1 drafts only.
        return f"### Partial synthesis — {responded} of {requested} models, no peer review"

    if synthesis_type == "full" and status == "complete":
        return "### Chairman's Synthesis"

    if synthesis_type == "full":
        # Stage 2 ran and the chairman synthesised; only the membership was
        # short. That is still a chairman synthesis — with the shortfall named.
        return f"### Chairman's Synthesis — {responded} of {requested} models"

    # Unknown/absent status: fail honest rather than inheriting the success
    # heading by default. An unlabelled result is the failure mode this module
    # exists to prevent.
    return f"### Council response — status unknown ({responded}/{requested} models)"


def degradation_notice(metadata: Dict[str, Any]) -> Optional[str]:
    """The human-readable "what you are not getting" line, or None if complete."""
    warning = metadata.get("warning")
    if not warning:
        return None
    return f"> **Note**: {warning}"


def status_block(metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]) -> str:
    """Machine-readable outcome, so a caller can branch without parsing prose.

    Emitted for complete runs too: a block that shows up only on degradation is
    itself something you have to detect.
    """
    responded, requested = _counts(metadata, model_responses)
    payload = {
        "status": metadata.get("status", "unknown"),
        "synthesis_type": metadata.get("synthesis_type", "unknown"),
        "models_responded": responded,
        "models_requested": requested,
        "peer_review": peer_review_ran(metadata),
        "tier": metadata.get("tier"),
        "failed_models": failed_models(model_responses),
    }
    return "```json\n" + json.dumps(payload) + "\n```"


def render_consult_body(
    metadata: Dict[str, Any],
    model_responses: Dict[str, Dict[str, Any]],
    synthesis: str,
) -> str:
    """Heading, then the caveat, then the content it qualifies."""
    parts = [synthesis_heading(metadata, model_responses)]
    notice = degradation_notice(metadata)
    if notice:
        parts.append(notice)
    parts.append(synthesis)
    return "\n\n".join(parts) + "\n"


# --- on_partial (#660) ------------------------------------------------------
#
# Honest labelling helps a human reading the output. It does nothing for an
# automated caller that will act on the text either way. `on_partial` gives
# that caller the choice the reporter asked for: a caller who asked for a full
# council may legitimately prefer an error to a confident single opinion.

ON_PARTIAL_MODES = ("synthesise", "error", "return_raw")


def is_partial(metadata: Dict[str, Any]) -> bool:
    """Whether this run delivered less than the council that was asked for."""
    return metadata.get("status", "unknown") != "complete"


def incomplete_error(
    metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]
) -> Dict[str, Any]:
    """The `on_partial="error"` payload.

    Deliberately does NOT include the synthesis text. A caller that asked to
    fail on a partial council should not have to discipline itself not to read
    an answer we handed it anyway.
    """
    responded, requested = _counts(metadata, model_responses)
    return {
        "error": "council_incomplete",
        "status": metadata.get("status", "unknown"),
        "synthesis_type": metadata.get("synthesis_type", "unknown"),
        "models_responded": responded,
        "models_requested": requested,
        "peer_review": peer_review_ran(metadata),
        "tier": metadata.get("tier"),
        "failed_models": failed_models(model_responses),
        "warning": metadata.get("warning"),
        "hint": (
            "on_partial='error' was requested and this run did not complete. "
            "Retry, lower the tier, or pass on_partial='synthesise' to accept a "
            "partial answer, or on_partial='return_raw' for the surviving "
            "members' responses without a synthesis."
        ),
    }


def render_raw_responses(
    metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]
) -> str:
    """The `on_partial="return_raw"` body: what each member actually said.

    No chairman voice over the top. When the council is short and skewed toward
    its faster members, an unsynthesised set of attributed answers is more
    honest than a smooth one — the reader can see the disagreement that a
    synthesis would have ironed out.
    """
    responded, requested = _counts(metadata, model_responses)
    parts = [f"### Raw council responses — {responded} of {requested} models, no synthesis"]
    notice = degradation_notice(metadata)
    if notice:
        parts.append(notice)
    parts.append(
        '*Returned unsynthesised at the caller\'s request (`on_partial="return_raw"`). '
        "These are individual model answers, not a council verdict.*"
    )
    for model, info in model_responses.items():
        if info.get("status") == _OK and info.get("response"):
            parts.append(f"#### {model}\n\n{info['response']}")
    return "\n\n".join(parts) + "\n"


# --- sections of the answer (#720) ------------------------------------------
#
# Each function returns text to append to the answer, or "" when its section
# does not apply. They were one long run of `if` blocks in `consult_council`.


def tier_line(metadata: Dict[str, Any]) -> str:
    """Name the tier, on a complete run that had one."""
    tier_used = metadata.get("tier")
    if metadata.get("status") == "complete" and tier_used:
        return f"\n*Tier: {tier_used}*\n"
    return ""


def evidence_notes(evidence_prep: Optional[Dict[str, Any]], tier: str) -> str:
    """#619 (ADR-042): what happened to caller-supplied evidence."""
    if not evidence_prep:
        return ""
    m = evidence_prep["metrics"]
    text = (
        f"\n*Evidence: {m['evidence_items_kept']}/{m['evidence_items_requested']} "
        f"item(s) rendered ({m['evidence_chars_rendered']} chars)*\n"
    )
    downgraded = [r["evidence_id"] for r in evidence_prep["summary"] if r["downgraded"]]
    if downgraded:
        text += (
            f"> **Note**: 'blocking' evidence downgraded to informational for "
            f"consult ({', '.join(downgraded)}) — consult has no gate; use "
            f"verify() for gate semantics.\n"
        )
    dropped = [r["evidence_id"] for r in evidence_prep["summary"] if r["status"] != "rendered"]
    if dropped:
        text += (
            f"> **Note**: dropped over the {tier}-tier evidence budget "
            f"({', '.join(dropped)}) — whole items are dropped, never truncated.\n"
        )
    return text


def verdict_section(verdict: Optional[Dict[str, Any]]) -> str:
    """ADR-025b: the verdict, for BINARY/TIE_BREAKER modes."""
    if not verdict:
        return ""
    text = "\n### Verdict\n"
    text += f"**Decision**: {verdict.get('verdict', 'unknown').upper()}\n"
    text += f"**Confidence**: {verdict.get('confidence', 0):.0%}\n"
    text += f"**Rationale**: {verdict.get('rationale', 'No rationale provided')}\n"
    if verdict.get("deadlocked"):
        text += "\n> *Note: Council was deadlocked. Chairman cast deciding vote.*\n"
    if verdict.get("dissent"):
        text += f"\n**Dissent**: {verdict.get('dissent')}\n"
    return text


def dissent_section(metadata: Dict[str, Any], *, include_dissent: bool) -> str:
    """#660 (F4): dissent for the default verdict type.

    The orchestrator stores dissent under ``metadata["dissent"]`` for SYNTHESIS
    mode, and the verdict block renders it only for binary/tie_breaker. So in
    the default verdict type a requested dissent used to be extracted and thrown
    away. Absence is explained rather than left to look like agreement.
    """
    verdict = metadata.get("verdict")
    if not include_dissent or (verdict and verdict.get("dissent")):
        return ""
    dissent_text = metadata.get("dissent")
    if dissent_text:
        return f"\n### Dissent\n{dissent_text}\n"
    if not peer_review_ran(metadata):
        return (
            "\n### Dissent\n*None extracted: peer review did not run, so there "
            "are no reviewer evaluations to draw a minority opinion from.*\n"
        )
    return (
        "\n### Dissent\n*None extracted: no reviewer scored a response far "
        "enough from the median to register as a minority opinion.*\n"
    )


def rankings_section(metadata: Dict[str, Any]) -> str:
    """The top five of the aggregate rankings."""
    aggregate = metadata.get("aggregate_rankings", [])
    if not aggregate:
        return ""
    text = "\n### Council Rankings\n"
    for entry in aggregate[:5]:
        text += f"- {entry['model']}: {borda_score_text(entry)}\n"
    return text


def _bar(value: float) -> str:
    filled = int(value * 10)
    return "█" * filled + "░" * (10 - filled)


def quality_metrics_section(metadata: Dict[str, Any]) -> str:
    """ADR-036: consensus strength, deliberation depth, grounding and alerts."""
    quality_metrics = metadata.get("quality_metrics")
    if not quality_metrics:
        return ""
    text = "\n### Quality Metrics\n"
    core = quality_metrics.get("core", {})

    css = core.get("consensus_strength", 0.0)
    text += f"- **Consensus Strength**: {css:.2f} [{_bar(css)}]\n"

    ddi = core.get("deliberation_depth", 0.0)
    text += f"- **Deliberation Depth**: {ddi:.2f} [{_bar(ddi)}]\n"

    sas = core.get("synthesis_attribution", {})
    if sas:
        grounded = "✓" if sas.get("grounded", False) else "✗"
        text += f"- **Synthesis Grounded**: {grounded} (alignment: {sas.get('max_source_alignment', 0):.2f})\n"
        if sas.get("hallucination_risk", 0) > 0.3:
            text += f"  - ⚠️ Hallucination risk: {sas.get('hallucination_risk', 0):.2f}\n"

    alerts = quality_metrics.get("quality_alerts", [])
    if alerts:
        text += f"\n**Alerts**: {', '.join(alerts)}\n"
    return text


def details_section(metadata: Dict[str, Any], model_responses: Dict[str, Dict[str, Any]]) -> str:
    """The `include_details` block: per-model status (ADR-012), each successful
    stage-1 answer, and the stage-2 label mappings when peer review ran."""
    text = "\n\n### Council Details\n"

    text += "\n#### Model Status\n"
    for model, info in model_responses.items():
        model_short = model.split("/")[-1]
        status_icon = "✓" if info.get("status") == "ok" else "✗"
        latency = info.get("latency_ms", 0)
        text += f"- {status_icon} {model_short}: {info.get('status', 'unknown')} ({latency}ms)\n"

    text += "\n#### Stage 1: Individual Opinions\n"
    for model, info in model_responses.items():
        if info.get("status") == "ok" and info.get("response"):
            text += f"\n**{model}**:\n{info['response']}\n"

    label_to_model = metadata.get("label_to_model", {})
    if label_to_model:
        text += "\n#### Stage 2: Peer Review\n"
        text += f"*Label mappings: {json.dumps(label_to_model)}*\n"
    return text
