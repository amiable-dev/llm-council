"""The separate jobs of `run_council_with_fallback` (#720).

Each function here does one thing the consult orchestrator needs: choose the
council's models, build the stream callbacks, work out per-model status when the
overall deadline fires, finish a run at that deadline, escalate a deadlocked
verdict, attach dissent, and build the events that report how a run ended.

`council.py` imports this module; this module does not import `council.py`
(`tests/test_issue720_split_boundaries.py`). To replace a name one of these
functions calls, patch it here: `llm_council.council_fallback.<name>`.
"""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from llm_council.council_config import (
    _get_chairman_model,
    _get_council_models,
    _get_exclude_self_votes,
    _get_max_reviewers,
    _get_style_normalization,
    _get_synthesis_mode,
)
from llm_council.council_rankings import (
    borda_scores_of,
    calculate_aggregate_rankings,
    emit_shadow_vote_events,
    should_track_shadow_votes,
)
from llm_council.council_stages import generate_partial_warning, quick_synthesis
from llm_council.council_usage import (
    MODEL_STATUS_ERROR,
    MODEL_STATUS_TIMEOUT,
    TIMED_OUT_BEFORE_ANY_ANSWER,
)
from llm_council.dissent import extract_dissent_from_stage2
from llm_council.gateway_adapter import STATUS_OK
from llm_council.layer_contracts import LayerEvent, LayerEventType, cross_l2_to_l3
from llm_council.telemetry import get_telemetry
from llm_council.tier_contract import TierContract
from llm_council.triage import run_triage
from llm_council.verdict import VerdictType, detect_deadlock
from llm_council.webhooks import EventBridge

logger = logging.getLogger(__name__)


def _select_council_models(
    user_query: str,
    models: Optional[List[str]],
    tier_contract: Optional[TierContract],
    use_wildcard: bool,
    optimize_prompts: bool,
) -> Tuple[List[str], Optional[Dict[str, Any]]]:
    """Which models sit on this council, and the triage metadata if triage ran.

    Precedence: triage (ADR-020, when wildcard or optimisation is on) > explicit
    ``models`` > the tier's models (ADR-022) > the configured council.
    """
    if use_wildcard or optimize_prompts:
        triage_result = run_triage(
            user_query,
            tier_contract=tier_contract,
            include_wildcard=use_wildcard,
            optimize_prompts=optimize_prompts,
        )

        # ADR-024 (Observability): Record L2 -> L3 boundary
        cross_l2_to_l3(triage_result, tier_contract)

        return triage_result.resolved_models, triage_result.metadata
    if models is not None:
        return models, None
    if tier_contract is not None:
        return tier_contract.allowed_models, None
    return _get_council_models(), None


def _stream_callbacks(event_bridge: EventBridge, *, has_consumer: bool, stream_synthesis: bool):
    """The per-model stream callbacks (ADR-046 P1), or three ``None``s.

    Wired ONLY when a stream consumer exists (SSE ``on_event`` or webhooks):
    otherwise every stage takes its exact pre-P1 code path. Returns
    ``(on_model_complete, on_review_event, on_synthesis_delta)``. Each callback
    is best-effort: a failed emit never blocks deliberation.
    """
    if not has_consumer:
        return None, None, None

    on_synthesis_delta = None
    if stream_synthesis:

        async def on_synthesis_delta(text: str) -> None:
            try:
                await event_bridge.emit(
                    LayerEvent(
                        event_type=LayerEventType.L3_SYNTHESIS_DELTA,
                        data={"text": text},
                    )
                )
            except Exception:
                pass

    async def on_model_complete(model: str, model_result: Dict[str, Any]) -> None:
        try:
            await event_bridge.emit(
                LayerEvent(
                    event_type=LayerEventType.L3_STAGE1_RESPONSE,
                    data={
                        "model": model,
                        "response": model_result.get("content"),
                        "status": model_result.get("status"),
                        "latency_ms": model_result.get("latency_ms"),
                        "usage": model_result.get("usage"),
                    },
                )
            )
        except Exception:
            pass  # streaming is best-effort, never blocks deliberation

    async def on_review_event(kind: str, data: Dict[str, Any]) -> None:
        try:
            event_type = (
                LayerEventType.L3_EARLY_CONSENSUS_TERMINATION
                if kind == "early_termination"
                else LayerEventType.L3_STAGE2_REVIEW
            )
            await event_bridge.emit(LayerEvent(event_type=event_type, data=data))
        except Exception:
            pass

    return on_model_complete, on_review_event, on_synthesis_delta


def _statuses_at_deadline(
    shared_raw_responses: Dict[str, Dict[str, Any]],
    council_models: List[str],
    synthesis_deadline: float,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """Per-model status when the overall deadline fired, and the usable answers.

    Built from the responses stage 1 recorded as they arrived, which survive the
    pipeline's cancellation. A model with no record is marked as timed out.
    """
    model_statuses: Dict[str, Dict[str, Any]] = {}
    successful_responses: Dict[str, str] = {}

    for model, response in shared_raw_responses.items():
        model_statuses[model] = {
            "status": response.get("status", MODEL_STATUS_ERROR),
            "latency_ms": response.get("latency_ms", 0),
        }
        if response.get("error"):
            model_statuses[model]["error"] = response["error"]
        if response.get("status") == STATUS_OK and response.get("content"):
            model_statuses[model]["response"] = response.get("content", "")
            successful_responses[model] = response.get("content", "")

    for model in council_models:
        if model not in model_statuses:
            model_statuses[model] = {
                "status": MODEL_STATUS_TIMEOUT,
                "latency_ms": int(synthesis_deadline * 1000),
                "error": f"Global timeout after {synthesis_deadline}s",
            }

    return model_statuses, successful_responses


def _escalate_on_deadlock(
    verdict_type: VerdictType, aggregate_rankings: List[Dict[str, Any]]
) -> Tuple[VerdictType, bool]:
    """ADR-025b: a BINARY verdict whose rankings are deadlocked becomes a
    TIE_BREAKER. Returns the verdict type to synthesise with, and whether it was
    escalated."""
    if verdict_type == VerdictType.BINARY and aggregate_rankings:
        borda_scores = list(borda_scores_of(aggregate_rankings).values())  # #858
        if detect_deadlock(borda_scores, threshold=0.1):
            logger.info("Deadlock detected. Escalating from BINARY to TIE_BREAKER.")
            return VerdictType.TIE_BREAKER, True
    return verdict_type, False


def _attach_dissent(
    metadata: Dict[str, Any], stage2_results: List[Dict[str, Any]], verdict_result: Any
) -> None:
    """ADR-025b: put the minority opinion from stage 2, if there is one, on the
    verdict (BINARY/TIE_BREAKER) or directly in the metadata (SYNTHESIS)."""
    if not stage2_results:
        return
    dissent_text = extract_dissent_from_stage2(stage2_results)
    if not dissent_text:
        return
    if verdict_result is not None:
        verdict_result.dissent = dissent_text
        metadata["verdict"] = verdict_result.to_dict()
    else:
        metadata["dissent"] = dissent_text


def _completion_telemetry_event(
    session_id: str,
    council_models: List[str],
    stage1_results: List[Dict[str, Any]],
    aggregate_rankings: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """The opt-in ``council_completed`` telemetry event."""
    return {
        "type": "council_completed",
        "session_id": session_id,  # Shared with bias persistence
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "council_size": len(council_models),
        "responses_received": len(stage1_results),
        "synthesis_mode": _get_synthesis_mode(),
        "rankings": [
            {
                "model": r["model"],
                "borda_score": r.get("borda_score"),
                "vote_count": r.get("vote_count", 0),
            }
            for r in aggregate_rankings
        ],
        "config": {
            "exclude_self_votes": _get_exclude_self_votes(),
            "style_normalization": _get_style_normalization(),
            "max_reviewers": _get_max_reviewers(),
        },
    }


async def _emit_best_effort(
    event_bridge: EventBridge, event_type: LayerEventType, data: Dict[str, Any]
) -> None:
    """Send one event to the webhook/stream bridge (ADR-025a). A failure there
    never blocks or fails the council."""
    try:
        await event_bridge.emit(LayerEvent(event_type=event_type, data=data))
    except Exception:
        pass


def _completion_event_data(
    result: Dict[str, Any], tier_contract: Optional[TierContract], **extra: Any
) -> Dict[str, Any]:
    """Payload of the L3 "council complete" event (ADR-024), for every way a
    run ends. ``extra`` carries what is specific to one ending (``timeout``,
    ``error``)."""
    return {
        "status": result["metadata"].get("status"),
        "synthesis_type": result["metadata"].get("synthesis_type"),
        "model_count": len(result.get("model_responses", {})),
        "tier": tier_contract.tier if tier_contract else None,
        **extra,
    }


async def _finish_at_deadline(
    result: Dict[str, Any],
    *,
    user_query: str,
    shared_raw_responses: Dict[str, Dict[str, Any]],
    council_models: List[str],
    synthesis_deadline: float,
    per_model_timeout: float,
    announce_synthesis: Callable[[], Awaitable[None]],
) -> None:
    """Fill ``result`` once the overall deadline has fired (ADR-012).

    Uses the answers stage 1 recorded as they arrived, which survive the
    pipeline's cancellation. With at least one answer it makes a quick
    synthesis; with none it reports failure, keeping the per-model diagnostics.
    """
    result["metadata"]["status"] = "partial"

    model_statuses, successful_responses = _statuses_at_deadline(
        shared_raw_responses, council_models, synthesis_deadline
    )
    result["model_responses"] = model_statuses
    result["metadata"]["completed_models"] = len(successful_responses)

    if successful_responses:
        await announce_synthesis()

        # #660: pass the tier's per-model budget explicitly. The default is
        # 15s, which a heavyweight chairman cannot meet — and this is the
        # only synthesis attempt left, so failing it costs the verdict.
        fallback_outcome: Dict[str, Any] = {}
        synthesis, _usage = await quick_synthesis(
            user_query,
            result["model_responses"],
            timeout=per_model_timeout,
            outcome=fallback_outcome,
        )
        result["synthesis"] = synthesis
        if fallback_outcome.get("chairman") == "failed":
            # Not a synthesis at all — one member's raw text. Labelling it
            # "partial" let the consult surface present it as deliberation.
            result["metadata"]["synthesis_type"] = "single_model_raw"
            result["metadata"]["fallback_source_model"] = fallback_outcome.get("source_model")
        else:
            result["metadata"]["synthesis_type"] = (
                "partial" if len(successful_responses) > 1 else "stage1_only"
            )
    else:
        result["metadata"]["status"] = "failed"
        result["metadata"]["synthesis_type"] = "none"
        result["synthesis"] = TIMED_OUT_BEFORE_ANY_ANSWER

    result["metadata"]["warning"] = generate_partial_warning(
        result["model_responses"], len(council_models)
    )


def _progress_reporter(
    on_progress: Optional[Callable[[int, int, str], Awaitable[None]]],
) -> Callable[[int, int, str], Awaitable[None]]:
    """A progress function that is always safe to await: a no-op without a
    consumer, and a consumer that raises never disturbs the council."""

    async def report_progress(step: int, total: int, message: str) -> None:
        if on_progress:
            try:
                await on_progress(step, total, message)
            except Exception:
                pass  # Progress reporting is best-effort

    return report_progress


async def _announce_synthesis_start(event_bridge: EventBridge, *, has_consumer: bool) -> None:
    """ADR-046 P1: tell stream consumers that synthesis is starting, and who the
    chairman is. The chairman is read inside the ``try``: a failure to resolve it
    here must not stop the synthesis that follows."""
    if not has_consumer:
        return
    try:
        await event_bridge.emit(
            LayerEvent(
                event_type=LayerEventType.L3_STAGE3_START,
                data={"chairman": _get_chairman_model()},
            )
        )
    except Exception:
        pass


async def _shutdown_quietly(event_bridge: EventBridge) -> None:
    """ADR-025a: always shut the EventBridge down; a failure there never raises."""
    try:
        await event_bridge.shutdown()
    except Exception:
        pass


def _send_completion_telemetry(
    session_id: str,
    council_models: List[str],
    stage1_results: List[Dict[str, Any]],
    aggregate_rankings: List[Dict[str, Any]],
) -> None:
    """Send the opt-in ``council_completed`` event, fire-and-forget: the send is
    scheduled, never awaited."""
    telemetry = get_telemetry()
    if telemetry.is_enabled():
        telemetry_event = _completion_telemetry_event(
            session_id, council_models, stage1_results, aggregate_rankings
        )
        asyncio.create_task(telemetry.send_event(telemetry_event))


def _rank_reviews(
    stage2_results: List[Dict[str, Any]],
    label_to_model: Dict[str, Any],
    tier_contract: Optional[TierContract],
) -> List[Dict[str, Any]]:
    """Aggregate the peer reviews into rankings. For a tier in shadow mode
    (ADR-027, frontier) it also reports the shadow votes for observability."""
    track_shadows = should_track_shadow_votes(tier_contract)
    aggregate_rankings = calculate_aggregate_rankings(
        stage2_results, label_to_model, return_shadow_votes=track_shadows
    )
    if track_shadows and aggregate_rankings:
        shadow_votes = aggregate_rankings[0].get("shadow_votes", [])
        consensus_winner = aggregate_rankings[0].get("model") if aggregate_rankings else None
        emit_shadow_vote_events(shadow_votes, consensus_winner)
    return aggregate_rankings
