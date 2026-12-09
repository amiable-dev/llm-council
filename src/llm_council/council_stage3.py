"""Stage 3 of the council: chairman synthesis (#720 split from council_stages.py).

A verbatim move of ``stage3_synthesize_final`` and its parse-error helper.
``council_stages`` re-exports both names, so imports and patches on
``llm_council.council_stages`` (and on ``llm_council.council``) are unchanged.
"""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from llm_council.council_usage import _add_cost_to_usage
from llm_council.gateway_adapter import STATUS_OK
from llm_council.verdict import (
    VerdictResult,
    VerdictType,
    calculate_borda_spread,
    get_chairman_prompt,
    parse_binary_verdict,
    parse_tie_breaker_verdict,
)

# Same logger as before the move, so log filters and captures keep matching.
logger = logging.getLogger("llm_council.council_stages")


def _late(name: str) -> Callable[..., Any]:
    """Resolve ``name`` on ``llm_council.council_stages`` each time it is called.

    The stage functions were moved here verbatim (#720). Tests and callers patch
    the gateway calls and config helpers on ``council_stages``, the module this
    code used to live in, so those names are looked up there at call time, never
    bound at import. A patch on this module's own attribute also works: it
    replaces the forwarder.
    """

    def forward(*args: Any, **kwargs: Any) -> Any:
        from llm_council import council_stages

        return getattr(council_stages, name)(*args, **kwargs)

    forward.__name__ = name
    return forward


query_model_with_status = _late("query_model_with_status")
query_model_stream_with_status = _late("query_model_stream_with_status")
_get_chairman_disabled = _late("_get_chairman_disabled")
_get_chairman_model = _late("_get_chairman_model")
_get_synthesis_mode = _late("_get_synthesis_mode")


def _record_verdict_parse_error(response: Dict[str, Any], exc: BaseException) -> None:
    """Persist why the chairman's structured verdict failed to parse (#544).

    The parse failure was previously only a WARNING log line, so nothing in the
    response distinguished "the chairman emitted a clean verdict" from "the
    verdict JSON was malformed and the verdict was scraped out of prose".

    Records the exception TYPE and message only — never the offending payload,
    which is model output and may embed reviewed file content (cf. ADR-050 D3
    `scrub_exception`). Diagnostics must never raise.
    """
    try:
        response["verdict_parse_error"] = f"{type(exc).__name__}: {exc}"
    except Exception:  # pragma: no cover - defensive; telemetry never raises
        pass


async def stage3_synthesize_final(
    user_query: str,
    stage1_results: List[Dict[str, Any]],
    stage2_results: List[Dict[str, Any]],
    aggregate_rankings: Optional[List[Dict[str, Any]]] = None,
    verdict_type: VerdictType = VerdictType.SYNTHESIS,
    timeout: float = 120.0,
    dispositions_instruction: Optional[str] = None,
    on_synthesis_delta: Optional[Callable[[str], Awaitable[None]]] = None,
) -> Tuple[Dict[str, Any], Dict[str, int], Optional[VerdictResult]]:
    """
    Stage 3: Chairman synthesizes final response.

    Supports multiple modes:
    - "consensus": Synthesize a single best answer (default)
    - "debate": Highlight key disagreements and present trade-offs
    - VerdictType.BINARY: Go/no-go decision (approved/rejected)
    - VerdictType.TIE_BREAKER: Chairman resolves deadlocked decisions
    - chairman_disabled: Skip chairman synthesis, return top-ranked response

    Args:
        user_query: The original user query
        stage1_results: Individual model responses from Stage 1
        stage2_results: Rankings from Stage 2
        aggregate_rankings: Optional aggregate rankings for context
        verdict_type: Type of verdict to render (ADR-025b Jury Mode)

    Returns:
        Tuple of (result dict with 'model' and 'response', usage dict, optional VerdictResult)
    """
    # ADR-032: Check if chairman is disabled - return top-ranked response instead
    if _get_chairman_disabled():
        logger.info("Chairman disabled - returning top-ranked response without synthesis")
        # Find top-ranked response
        top_response = None
        if aggregate_rankings and len(aggregate_rankings) > 0:
            top_model = aggregate_rankings[0]["model"]
            for result in stage1_results:
                if result["model"] == top_model:
                    top_response = result["response"]
                    break
        if top_response is None and stage1_results:
            # Fallback: use first available response
            top_response = stage1_results[0]["response"]
            top_model = stage1_results[0]["model"]
        else:
            top_model = aggregate_rankings[0]["model"] if aggregate_rankings else "unknown"

        return (
            {
                "model": top_model,
                "response": top_response or "No response available",
                "chairman_disabled": True,
            },
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            None,
        )

    # Build comprehensive context for chairman
    stage1_text = "\n\n".join(
        [f"Model: {result['model']}\nResponse: {result['response']}" for result in stage1_results]
    )

    stage2_text = "\n\n".join(
        [f"Model: {result['model']}\nRanking: {result['ranking']}" for result in stage2_results]
    )

    # Add aggregate rankings context if available
    rankings_context = ""
    if aggregate_rankings:
        rankings_list = "\n".join(
            [
                f"  #{r['rank']}. {r['model']} (avg score: {r.get('average_score', 'N/A')}, votes: {r.get('vote_count', 0)})"
                for r in aggregate_rankings
            ]
        )
        rankings_context = f"\n\nAGGREGATE RANKINGS (after excluding self-votes):\n{rankings_list}"

    # ADR-025b: Jury Mode verdict type handling
    # For BINARY or TIE_BREAKER, use verdict-specific prompts
    if verdict_type in (VerdictType.BINARY, VerdictType.TIE_BREAKER):
        # Build top candidates string for tie-breaker mode
        top_candidates = ""
        if verdict_type == VerdictType.TIE_BREAKER and aggregate_rankings:
            top_candidates = "\n".join(
                [
                    f"  - {r['model']}: Borda score {r.get('borda_score', 'N/A')}"
                    for r in aggregate_rankings[:3]  # Top 3 for context
                ]
            )

        # Combine rankings info for verdict prompt
        rankings_summary = f"{stage2_text}{rankings_context}"

        chairman_prompt = get_chairman_prompt(
            verdict_type=verdict_type,
            query=user_query,
            rankings=rankings_summary,
            top_candidates=top_candidates,
            dispositions_instruction=dispositions_instruction,
        )
    else:
        # Mode-specific instructions for SYNTHESIS mode
        if _get_synthesis_mode() == "debate":
            mode_instructions = """Your task as Chairman is to present a STRUCTURED ANALYSIS with clear sections.

You MUST include ALL of these sections in your response, using EXACTLY these headers:

## 1. Consensus Points
What do most or all responses agree on? List the areas of clear agreement.

## 2. Axes of Disagreement
Identify 2-3 key dimensions where responses fundamentally differ. Name each axis (e.g., "Scalability vs. Simplicity", "Security vs. Developer Experience").

## 3. Position Summaries
For each axis of disagreement, summarize the competing positions:
- **Position A**: [Summary of this view] — Held by: [which responses]
- **Position B**: [Summary of opposing view] — Held by: [which responses]

## 4. Crucial Assumptions
What different contexts or assumptions lead to different conclusions? For example:
- Response X assumes: [context, e.g., "high traffic, enterprise scale"]
- Response Y assumes: [different context, e.g., "startup, rapid iteration"]

## 5. Minority Reports
Are there valuable insights from lower-ranked responses that shouldn't be discarded? Surface any unique perspectives, even if they were outvoted.

## 6. Chairman's Assessment
Your overall recommendation, with explicit acknowledgment of trade-offs. Be clear about WHICH position you favor and WHY, while validating the merits of alternatives.

IMPORTANT: Do NOT flatten nuance into a single "best" answer. The user benefits from seeing structured disagreement. Include ALL 6 sections."""
        else:  # consensus mode (default)
            mode_instructions = """Your task as Chairman is to synthesize all of this information into a single, comprehensive, accurate answer to the user's original question. Consider:
- The individual responses and their insights
- The peer rankings and what they reveal about response quality
- Any patterns of agreement or disagreement

Provide a clear, well-reasoned final answer that represents the council's collective wisdom."""

        # ADR-042: inject dispositions instruction when evidence is present.
        # Empty string when None preserves byte-identical prompt.
        dispositions_block = dispositions_instruction or ""
        chairman_prompt = f"""You are the Chairman of an LLM Council. Multiple AI models have provided responses to a user's question, and then ranked each other's responses.

Original Question: {user_query}

STAGE 1 - Individual Responses:
{stage1_text}

STAGE 2 - Peer Rankings:
{stage2_text}{rankings_context}
{dispositions_block}
{mode_instructions}"""

    messages = [{"role": "user", "content": chairman_prompt}]

    # Query the chairman model
    # Disable tools to prevent prompt injection via tool invocation
    # ADR-040: Pass timeout parameter instead of relying on default 120s
    # #397: use the status-preserving variant — query_model collapses every
    # failure (billing 402, auth, rate-limit, timeout) into None, which made
    # the 2026-07-02 billing outage undiagnosable ("dead model" misdiagnosis).
    # ADR-046 P2: optional token streaming. The streamed path assembles the
    # full text and feeds the IDENTICAL downstream flow, so the final result
    # object is the same by construction. Transport failure falls back to the
    # non-streaming call; cancellation always propagates (never a fallback).
    status_response = None
    if on_synthesis_delta is not None:
        try:
            status_response = await query_model_stream_with_status(
                _get_chairman_model(),
                messages,
                on_delta=on_synthesis_delta,
                timeout=timeout,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("streamed synthesis failed (%s); falling back to non-streaming", exc)
            status_response = None
    if status_response is None:
        status_response = await query_model_with_status(
            _get_chairman_model(), messages, disable_tools=True, timeout=timeout
        )

    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    if status_response.get("status") != STATUS_OK:
        # Fallback if chairman fails — SURFACE the status + underlying error
        # so operators can tell an infra outage apart from a code defect.
        error_status = status_response.get("status", "error")
        # #594: `.get(key, default)` does NOT fire its default for a
        # present-but-empty value, so an upstream `"error": ""` rendered as
        # "(error: )" for a whole outage. `or` covers empty/None regardless of
        # which producer supplied the response — query_model_with_status is
        # fixed at source, but the gateway adapter and any future router are
        # separate producers of this same shape.
        error_detail = status_response.get("error") or "no detail returned"
        logger.warning(
            "stage-3 chairman synthesis failed: %s — %s (model=%s, latency=%sms)",
            error_status,
            error_detail,
            _get_chairman_model(),
            status_response.get("latency_ms"),
        )
        return (
            {
                "model": _get_chairman_model(),
                "response": (
                    f"Error: Unable to generate final synthesis ({error_status}: {error_detail})"
                ),
                "error_status": error_status,
                "error_detail": error_detail,
            },
            total_usage,
            None,
        )

    response = {
        "content": status_response.get("content"),
        "reasoning_details": status_response.get("reasoning_details"),
        "usage": status_response.get("usage", {}),
    }

    # Capture usage
    usage = response.get("usage", {})
    total_usage["prompt_tokens"] = usage.get("prompt_tokens", 0)
    total_usage["completion_tokens"] = usage.get("completion_tokens", 0)
    total_usage["total_tokens"] = usage.get("total_tokens", 0)
    _add_cost_to_usage(total_usage, usage, model=_get_chairman_model())

    response_content = (response.get("content") or "")

    # ADR-025b: Parse verdict for BINARY/TIE_BREAKER modes
    verdict_result: Optional[VerdictResult] = None
    if verdict_type == VerdictType.BINARY:
        try:
            verdict_result = parse_binary_verdict(response_content)
            # Calculate Borda spread if we have aggregate rankings
            if aggregate_rankings:
                borda_scores = {
                    r["model"]: r.get("borda_score", 0.0)
                    for r in aggregate_rankings
                    if "borda_score" in r
                }
                verdict_result.borda_spread = calculate_borda_spread(borda_scores)
        except ValueError as e:
            # Log parsing error but don't fail - return raw response
            import logging

            logging.getLogger(__name__).warning(f"Failed to parse binary verdict: {e}")
            # #544: a log line is not a signal. Record the reason on the result so
            # build_verification_result can surface it in `diagnostics`; otherwise
            # `verdict_source="legacy"` is indistinguishable from "structured
            # findings are simply disabled", and a degrading chairman is invisible.
            _record_verdict_parse_error(response, e)
    elif verdict_type == VerdictType.TIE_BREAKER:
        try:
            verdict_result = parse_tie_breaker_verdict(response_content)
            if aggregate_rankings:
                borda_scores = {
                    r["model"]: r.get("borda_score", 0.0)
                    for r in aggregate_rankings
                    if "borda_score" in r
                }
                verdict_result.borda_spread = calculate_borda_spread(borda_scores)
        except ValueError as e:
            import logging

            logging.getLogger(__name__).warning(f"Failed to parse tie-breaker verdict: {e}")
            _record_verdict_parse_error(response, e)

    return (
        {"model": _get_chairman_model(), "response": response_content},
        total_usage,
        verdict_result,
    )
