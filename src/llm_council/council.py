"""3-stage LLM Council orchestration."""

import asyncio
import html
import random
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, List, Dict, Any, Tuple, Optional, Callable, Awaitable

from .council_rankings import parsed_ranking_of

# Core imports that don't cause circular dependencies
from llm_council.gateway_adapter import (
    query_models_parallel,
    query_model,
    query_model_with_status,
    query_models_with_progress,
    STATUS_OK,
    STATUS_TIMEOUT,
    STATUS_RATE_LIMITED,
    STATUS_AUTH_ERROR,
    STATUS_ERROR,
)
from llm_council.unified_config import get_config

# Type-only imports for type hints (no circular import issues)
if TYPE_CHECKING:
    from llm_council.tier_contract import TierContract
    from llm_council.webhooks import WebhookConfig


# =============================================================================
# ADR-032: Lazy-loaded config helpers
# =============================================================================
# IMPORTANT: Always use these helper functions instead of caching config values.
# Calling get_config() at each use ensures config changes are picked up without
# requiring a restart in long-running applications.
#
# The getters live in council_config.py (#720) so every council module can import
# them without importing this one. Re-exported here for existing callers.
from llm_council.council_config import (  # noqa: E402,F401
    _check_patched_attr,
    _get_cache_enabled,
    _get_chairman_disabled,
    _get_chairman_model,
    _get_council_config,
    _get_council_models,
    _get_exclude_self_votes,
    _get_max_reviewers,
    _get_normalizer_model,
    _get_style_normalization,
    _get_synthesis_mode,
)


# =============================================================================
# Deferred imports to avoid circular dependencies
# =============================================================================
# These modules import from layer_contracts, which imports from triage,
# which may import back to council. Placing them here ensures all config
# helpers are defined first.

from llm_council.bias_audit import (
    run_bias_audit,
    extract_scores_from_stage2,
    derive_position_mapping,
    BiasAuditResult,
)
from llm_council.bias_persistence import persist_session_bias_data
import logging

from llm_council.early_consensus import (
    borda_update,
    early_consensus_enabled,
    estimate_reviewers_cost,
    unassailable_leader,
)
from llm_council.observability.external_spend import emit_external_spend
from llm_council.observability.usage_metrics import emit_usage_metrics

logger = logging.getLogger(__name__)
from llm_council.cache import get_cache_key, get_cached_response, save_to_cache
from llm_council.dissent import extract_dissent_from_stage2
from llm_council.layer_contracts import (
    LayerEvent,
    LayerEventType,
    emit_layer_event,
    cross_l1_to_l2,
    cross_l2_to_l3,
)
from llm_council.quality import (
    calculate_quality_metrics,
    should_include_quality_metrics,
)
from .graduated_depth import (
    evaluate_and_log_shadow_depth,
)
from llm_council.rubric import (
    parse_rubric_evaluation,
    calculate_weighted_score,
    calculate_weighted_score_with_accuracy_ceiling,
)
from llm_council.safety_gate import (
    check_response_safety,
    apply_safety_gate_to_score,
    SafetyCheckResult,
)
from llm_council.telemetry import get_telemetry
from llm_council.tier_contract import TierContract
from llm_council.triage import run_triage
from llm_council.verdict import (
    VerdictType,
    VerdictResult,
    get_chairman_prompt,
    parse_binary_verdict,
    parse_tie_breaker_verdict,
    detect_deadlock,
    calculate_borda_spread,
)
from llm_council.voting import VotingAuthority, get_vote_weight
from llm_council.webhooks import (
    WebhookConfig,
    EventBridge,
    DispatchMode,
)
from llm_council.webhooks.run_session import deliver_council_webhooks


# =============================================================================
# Backwards compatibility: Dynamic attribute access for deprecated constants
# =============================================================================
# These were previously frozen at import time. Now they are looked up dynamically
# via __getattr__ to ensure fresh config values in long-running applications.

_DEPRECATED_CONFIG_ATTRS = {
    "COUNCIL_MODELS": _get_council_models,
    "CHAIRMAN_MODEL": _get_chairman_model,
    "CHAIRMAN_DISABLED": _get_chairman_disabled,
    "SYNTHESIS_MODE": _get_synthesis_mode,
    "EXCLUDE_SELF_VOTES": _get_exclude_self_votes,
    "STYLE_NORMALIZATION": _get_style_normalization,
    "NORMALIZER_MODEL": _get_normalizer_model,
    "MAX_REVIEWERS": _get_max_reviewers,
    "CACHE_ENABLED": _get_cache_enabled,
}


def __getattr__(name: str):
    """Provide lazy access to deprecated config constants.

    This allows:
    - from llm_council.council import COUNCIL_MODELS (for backwards compatibility)
    - Fresh config values on each access (not frozen at import time)

    Deprecated (#778): assigning one of these names on this module still
    overrides config, with a FutureWarning, until the next major release.
    Configure through llm_council.yaml or the environment.
    """
    if name in _DEPRECATED_CONFIG_ATTRS:
        return _DEPRECATED_CONFIG_ATTRS[name]()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# =============================================================================
# ADR-046 P0 (#408): council.py split — re-exports for back-compat
# =============================================================================
# Stage functions, ranking/aggregation, and shared constants moved to
# council_stages / council_rankings / council_usage. Names are re-imported
# here so `from llm_council.council import X` and test patches on
# `llm_council.council.X` keep working; the orchestrators below look these up
# as module globals, so patching them here still intercepts the calls.

from llm_council.council_usage import (  # noqa: E402
    MODEL_STATUS_AUTH_ERROR,
    MODEL_STATUS_ERROR,
    MODEL_STATUS_OK,
    MODEL_STATUS_RATE_LIMITED,
    MODEL_STATUS_TIMEOUT,
    TIMEOUT_PER_MODEL_HARD,
    TIMEOUT_PER_MODEL_SOFT,
    TIMEOUT_RESPONSE_DEADLINE,
    TIMEOUT_STAGE_FLOOR,
    TIMEOUT_SYNTHESIS_TRIGGER,
    ProgressCallback,
    _add_cost_to_usage,
    _build_usage_summary,
    persist_council_performance,
    resolve_stage_timeout,
)
from llm_council.council_rankings import (  # noqa: E402
    _coerce_score,
    _get_model_from_label_value,
    calculate_aggregate_rankings,
    detect_score_rank_mismatch,
    emit_shadow_vote_events,
    parse_ranking_from_text,
    rankings_to_position_tuples,
    should_track_shadow_votes,
)
from llm_council.chairman import resolve_chairman, reset_current_tier, set_current_tier  # noqa: E402
from llm_council.council_stages import (  # noqa: E402
    generate_conversation_title,
    generate_partial_warning,
    quick_synthesis,
    should_normalize_styles,
    stage1_5_normalize_styles,
    stage1_collect_responses,
    stage1_collect_responses_with_status,
    stage2_collect_rankings,
    stage3_synthesize_final,
)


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
        borda_scores = [r.get("borda_score", 0.0) for r in aggregate_rankings if "borda_score" in r]
        if detect_deadlock(borda_scores, threshold=0.1):
            import logging

            logging.getLogger(__name__).info(
                "Deadlock detected. Escalating from BINARY to TIE_BREAKER."
            )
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
        result["synthesis"] = "Error: Council timed out before any models responded."

    result["metadata"]["warning"] = generate_partial_warning(
        result["model_responses"], len(council_models)
    )


async def run_council_with_fallback(
    user_query: str,
    bypass_cache: bool = False,
    on_progress: Optional[ProgressCallback] = None,
    synthesis_deadline: float = TIMEOUT_SYNTHESIS_TRIGGER,
    per_model_timeout: float = TIMEOUT_PER_MODEL_HARD,
    models: Optional[List[str]] = None,
    tier_contract: Optional[TierContract] = None,
    use_wildcard: bool = False,
    optimize_prompts: bool = False,
    *,
    webhook_config: Optional[WebhookConfig] = None,
    on_event: Optional[Callable] = None,
    request_id: Optional[str] = None,
    verdict_type: VerdictType = VerdictType.SYNTHESIS,
    include_dissent: bool = False,
    stream_synthesis: bool = False,
) -> Dict[str, Any]:
    """
    Run the council with timeout handling and fallback synthesis (ADR-012).

    This is the reliability-enhanced version of run_full_council that:
    - Returns structured results per ADR-012 schema
    - Handles timeouts gracefully with partial results
    - Provides fallback synthesis when full pipeline can't complete
    - Tracks per-model status throughout
    - Supports tier-sovereign timeouts (ADR-012 Section 5)
    - Supports tier-appropriate model selection (ADR-022)
    - Supports triage layer with wildcard and optimization (ADR-020)
    - Supports webhook notifications via EventBridge (ADR-025a)
    - Supports Jury Mode verdict types (ADR-025b)

    Args:
        user_query: The user's question
        bypass_cache: If True, skip cache lookup
        on_progress: Optional async callback for progress updates
        synthesis_deadline: Time limit before triggering fallback synthesis
        per_model_timeout: Time limit per individual model query (default: 25s, reasoning: 150s)
        models: Optional list of model identifiers to use (overrides tier_contract and _get_council_models())
        tier_contract: Optional TierContract for tier-appropriate execution (ADR-022)
        use_wildcard: If True, add domain specialist via triage (ADR-020)
        optimize_prompts: If True, apply per-model prompt optimization (ADR-020)
        webhook_config: Optional WebhookConfig for real-time event notifications (ADR-025a)
        on_event: Optional callback for local event capture (e.g., SSE streaming).
                  Called for each event as it happens, enabling real-time streaming.
        request_id: Optional request ID for trace continuity. If not provided,
                    EventBridge generates one. Pass this for SSE streaming to
                    correlate events with the original request.
        verdict_type: Type of verdict to render (ADR-025b Jury Mode):
            - SYNTHESIS: Default behavior, unstructured natural language synthesis
            - BINARY: Go/no-go decision (approved/rejected)
            - TIE_BREAKER: Chairman resolves deadlocked decisions
        include_dissent: If True, extract minority opinions from Stage 2 (ADR-025b)

    Returns:
        Dict with ADR-012 structured schema:
        {
            "synthesis": str,
            "model_responses": {model: {status, latency_ms, response?, error?}},
            "metadata": {
                "status": "complete" | "partial" | "failed",
                "completed_models": int,
                "requested_models": int,
                "synthesis_type": "full" | "partial" | "stage1_only"
                                  | "single_model_raw" | "none",
                "warning": str | None,
                "tier": str | None (when tier_contract provided),
                "triage": dict | None (when triage used),
                "webhooks_enabled": bool (when webhook_config provided),
                "verdict": dict | None (when verdict_type is BINARY/TIE_BREAKER),
                ...
            }
        }
    """
    # ADR-025a: Initialize EventBridge for webhook notifications
    event_bridge = EventBridge(
        webhook_config=webhook_config,
        mode=DispatchMode.SYNC,  # Use sync mode for deterministic event ordering
        on_event=on_event,
        request_id=request_id,  # Pass caller's request_id for trace continuity
    )

    # ADR-024 (Observability): Record L1 -> L2 boundary
    if tier_contract:
        cross_l1_to_l2(tier_contract, user_query)

    council_models, triage_metadata = _select_council_models(
        user_query, models, tier_contract, use_wildcard, optimize_prompts
    )

    requested_models = len(council_models)

    # #648: stage 2/3 budgets from the tier's per-model timeout, floored at 120s.
    stage_timeout = resolve_stage_timeout(per_model_timeout)

    # Initialize result structure per ADR-012 schema
    result: Dict[str, Any] = {
        "synthesis": "",
        "model_responses": {},
        "metadata": {
            "status": "complete",
            "completed_models": 0,
            "requested_models": requested_models,
            "synthesis_type": "full",
            "warning": None,
            "tier": tier_contract.tier if tier_contract else None,
            "triage": triage_metadata,
            "webhooks_enabled": webhook_config is not None,
            "include_dissent": include_dissent,  # ADR-025b: Dissent extraction enabled
        },
    }

    # #725: the tier picks the chairman; reset in the finally below.
    tier_token = set_current_tier(tier_contract)
    try:
        await event_bridge.start()

        # ADR-024: Emit L3 Start Event
        start_event = LayerEvent(
            event_type=LayerEventType.L3_COUNCIL_START,
            data={
                "model_count": requested_models,
                "models": council_models,
                "tier": tier_contract.tier if tier_contract else None,
                "triage_metadata": triage_metadata,
            },
        )
        emit_layer_event(
            LayerEventType.L3_COUNCIL_START,
            start_event.data,
            layer_from="L2",
            layer_to="L3",
        )
        # ADR-025a: Also emit to webhook bridge
        await event_bridge.emit(start_event)
    except Exception:
        pass  # Bridge start/emit failure shouldn't block council execution

    # Shared dict for incremental model responses - survives timeout cancellation
    # This fixes ADR-012 diagnostic loss: even if the pipeline is cancelled by
    # asyncio.wait_for timeout, we'll have per-model status from completed queries
    shared_raw_responses: Dict[str, Dict[str, Any]] = {}

    # Helper for progress reporting
    async def report_progress(step: int, total: int, message: str):
        if on_progress:
            try:
                await on_progress(step, total, message)
            except Exception:
                pass  # Progress reporting is best-effort

    total_steps = requested_models * 2 + 3  # stage1 + stage2 + synthesis + finalize
    await report_progress(0, total_steps, "Starting council...")

    # ADR-046 P1: rich per-model stream events. Wired ONLY when a stream
    # consumer exists (SSE on_event or webhooks) — otherwise the callbacks
    # stay None and every stage takes its exact pre-P1 code path.
    on_model_complete, on_review_event, on_synthesis_delta = _stream_callbacks(
        event_bridge,
        has_consumer=on_event is not None or webhook_config is not None,
        stream_synthesis=stream_synthesis,
    )

    # Generate session_id early to share between bias persistence and telemetry
    session_id = str(uuid.uuid4())

    # Inner coroutine for the main council work (allows timeout wrapping)
    async def run_council_pipeline() -> Dict[str, Any]:
        nonlocal result

        # Stage 1 with status tracking
        async def stage1_progress(completed, total, msg):
            await report_progress(completed, total_steps, f"Stage 1: {msg}")

        stage1_results, stage1_usage, model_statuses = await stage1_collect_responses_with_status(
            user_query,
            timeout=per_model_timeout,  # ADR-012 Section 5: Tier-sovereign timeout
            on_progress=stage1_progress,
            on_model_complete=on_model_complete,  # ADR-046 P1
            shared_raw_responses=shared_raw_responses,  # Preserve state on timeout
            models=council_models,  # ADR-022: Use tier-appropriate models
        )

        result["model_responses"] = model_statuses
        result["metadata"]["completed_models"] = len(stage1_results)

        # Check if we have any responses
        if not stage1_results:
            result["metadata"]["status"] = "failed"
            result["metadata"]["synthesis_type"] = "none"
            result["synthesis"] = "Error: All models failed to respond. Please try again."
            result["metadata"]["warning"] = generate_partial_warning(
                model_statuses, requested_models
            )
            await report_progress(total_steps, total_steps, "Failed - no responses")
            return result

        await report_progress(
            requested_models, total_steps, "Stage 1 complete, starting peer review..."
        )

        # ADR-025a: Emit Stage 1 complete webhook event
        await _emit_best_effort(
            event_bridge,
            LayerEventType.L3_STAGE_COMPLETE,
            {"stage": 1, "responses": len(stage1_results)},
        )

        # Stage 1.5: Style normalization (if enabled)
        responses_for_review, stage1_5_usage = await stage1_5_normalize_styles(stage1_results)

        # Stage 2: Peer review
        await report_progress(requested_models + 1, total_steps, "Stage 2: Peer review...")
        # ADR-046 P3: per-reviewer progress ("<model> reviewed (2/4)") reaches
        # MCP ctx.report_progress / HTTP progress ONLY when a consumer exists —
        # a progress wrapper passed unconditionally would flip stage 2 onto
        # the incremental path for every run.
        stage2_progress = None
        if on_progress is not None:

            async def stage2_progress(completed, total, msg):
                await report_progress(requested_models + completed, total_steps, f"Stage 2: {msg}")

        stage2_results, label_to_model, stage2_usage = await stage2_collect_rankings(
            user_query,
            responses_for_review,
            timeout=stage_timeout,  # #648: tier-aware, was the 120s default
            on_progress=stage2_progress,
            on_review_event=on_review_event,
        )

        # ADR-027: Track shadow votes for frontier tier
        track_shadows = should_track_shadow_votes(tier_contract)
        aggregate_rankings = calculate_aggregate_rankings(
            stage2_results, label_to_model, return_shadow_votes=track_shadows
        )

        # ADR-027: Emit shadow vote events for observability
        if track_shadows and aggregate_rankings:
            shadow_votes = aggregate_rankings[0].get("shadow_votes", [])
            consensus_winner = aggregate_rankings[0].get("model") if aggregate_rankings else None
            emit_shadow_vote_events(shadow_votes, consensus_winner)

        # ADR-018: Persist bias data for cross-session analysis
        # Only if enabled in config (checked inside function)
        # Use the session_id generated at start of outer scope (now nonlocal)
        # Run in thread to avoid blocking the event loop with file I/O
        await asyncio.to_thread(
            persist_session_bias_data,
            session_id=session_id,
            stage1_results=stage1_results,
            stage2_results=stage2_results,
            label_to_model=label_to_model,
            query=user_query,
        )

        await report_progress(
            requested_models * 2, total_steps, "Stage 2 complete, synthesizing..."
        )

        # ADR-025a: Emit Stage 2 complete webhook event
        await _emit_best_effort(
            event_bridge,
            LayerEventType.L3_STAGE_COMPLETE,
            {"stage": 2, "rankings": len(stage2_results)},
        )

        # ADR-025b: Detect deadlock and escalate to TIE_BREAKER if needed
        effective_verdict_type, deadlock_detected = _escalate_on_deadlock(
            verdict_type, aggregate_rankings
        )

        # ADR-046 P1: announce synthesis start to stream consumers
        if on_event is not None or webhook_config is not None:
            try:
                await event_bridge.emit(
                    LayerEvent(
                        event_type=LayerEventType.L3_STAGE3_START,
                        data={"chairman": _get_chairman_model()},
                    )
                )
            except Exception:
                pass

        # Stage 3: Full synthesis (with verdict type support)
        stage3_result, stage3_usage, verdict_result = await stage3_synthesize_final(
            user_query,
            stage1_results,
            stage2_results,
            aggregate_rankings,
            verdict_type=effective_verdict_type,
            timeout=stage_timeout,  # #648: tier-aware, was the 120s default
            on_synthesis_delta=on_synthesis_delta,  # ADR-046 P2 (None unless opted in)
        )

        # If we escalated due to deadlock, update the verdict result
        if deadlock_detected and verdict_result is not None:
            verdict_result.deadlocked = True

        result["synthesis"] = stage3_result.get("response", "")
        result["metadata"]["status"] = "complete"
        result["metadata"]["synthesis_type"] = "full"
        result["metadata"]["aggregate_rankings"] = aggregate_rankings
        result["metadata"]["label_to_model"] = label_to_model

        # ADR-044 P3 (#618): shadow depth telemetry — internally soft-fail,
        # writes .council/depth/decisions.jsonl, response payload unchanged.
        evaluate_and_log_shadow_depth(
            entry_point="run_council_with_fallback",
            stage2_results=stage2_results,
            label_to_model=label_to_model,
            aggregate_rankings=aggregate_rankings,
            council_models=council_models,
        )
        result["metadata"]["verdict_type"] = verdict_type.value
        result["metadata"]["effective_verdict_type"] = effective_verdict_type.value
        result["metadata"]["deadlock_detected"] = deadlock_detected

        # ADR-011: aggregate usage into metadata so the MCP path reports cost +
        # tokens (previously absent on this fallback path — parity with
        # run_full_council).
        result["metadata"]["usage"] = _build_usage_summary(
            {
                "stage1": stage1_usage,
                "stage1_5": stage1_5_usage,
                "stage2": stage2_usage,
                "stage3": stage3_usage,
            }
        )
        # ADR-011 Phase 2: emit OTel GenAI token/cost metrics (soft-fail).
        emit_usage_metrics(result["metadata"]["usage"])

        # ADR-011 / #692: write the local cost trail. Placed here, after the
        # usage summary exists, because that summary is the only place the
        # per-model cost lives. Soft-fail inside the helper — telemetry never
        # fails a deliberation that has already completed and already billed.
        persist_council_performance(
            session_id=session_id,
            model_statuses=model_statuses,
            aggregate_rankings=aggregate_rankings,
            stage2_results=stage2_results,
            usage_summary=result["metadata"]["usage"],
        )

        # ADR-056 / #695: report the same figure externally. Placed beside the
        # local persist deliberately — one source, two destinations, so a
        # discrepancy between the store and the warehouse is a bug in one
        # transport rather than two different measurements.
        emit_external_spend(
            operation="consult",
            usage_summary=result["metadata"]["usage"],
            model=_get_chairman_model(),
        )

        # ADR-025b: Add verdict result for BINARY/TIE_BREAKER modes
        if verdict_result is not None:
            result["metadata"]["verdict"] = verdict_result.to_dict()

        # ADR-025b: Extract constructive dissent from Stage 2 if requested
        if include_dissent:
            _attach_dissent(result["metadata"], stage2_results, verdict_result)

        # Add warning if some models failed
        warning = generate_partial_warning(model_statuses, requested_models)
        if warning:
            result["metadata"]["warning"] = warning
            result["metadata"]["status"] = "partial"

        # Emit telemetry event (fire-and-forget)
        telemetry = get_telemetry()
        if telemetry.is_enabled():
            telemetry_event = _completion_telemetry_event(
                session_id, council_models, stage1_results, aggregate_rankings
            )
            # Fire-and-forget
            asyncio.create_task(telemetry.send_event(telemetry_event))

        # ADR-024: Emit L3 Complete Event
        complete_event_data = _completion_event_data(result, tier_contract)
        emit_layer_event(
            LayerEventType.L3_COUNCIL_COMPLETE,
            complete_event_data,
            layer_from="L3",
            layer_to="L2",
        )

        # ADR-025a: Emit council complete webhook event
        await _emit_best_effort(
            event_bridge, LayerEventType.L3_COUNCIL_COMPLETE, complete_event_data
        )

        await report_progress(total_steps, total_steps, "Complete")
        return result

    try:
        # Run with timeout (Python 3.10 compatible)
        return await asyncio.wait_for(run_council_pipeline(), timeout=synthesis_deadline)

    except asyncio.TimeoutError:
        # Global timeout - synthesize from what we have
        await _finish_at_deadline(
            result,
            user_query=user_query,
            shared_raw_responses=shared_raw_responses,
            council_models=council_models,
            synthesis_deadline=synthesis_deadline,
            per_model_timeout=per_model_timeout,
            announce_synthesis=lambda: report_progress(
                total_steps - 1, total_steps, "Timeout - quick synthesis..."
            ),
        )

        # ADR-024: Emit L3 Complete Event (timeout/partial)
        emit_layer_event(
            LayerEventType.L3_COUNCIL_COMPLETE,
            _completion_event_data(result, tier_contract, timeout=True),
            layer_from="L3",
            layer_to="L2",
        )

        await report_progress(total_steps, total_steps, "Complete (partial)")
        return result

    except Exception as e:
        # Unexpected error
        result["metadata"]["status"] = "failed"
        result["metadata"]["synthesis_type"] = "none"
        result["synthesis"] = f"Error: Unexpected failure - {str(e)}"

        # ADR-024: Emit L3 Complete Event (error)
        emit_layer_event(
            LayerEventType.L3_COUNCIL_COMPLETE,
            _completion_event_data(result, tier_contract, error=str(e)),
            layer_from="L3",
            layer_to="L2",
        )

        await report_progress(total_steps, total_steps, f"Failed: {e}")
        return result

    finally:
        reset_current_tier(tier_token)
        try:  # ADR-025a: always shut the EventBridge down
            await event_bridge.shutdown()
        except Exception:
            pass  # Shutdown failure shouldn't raise


# #720: run_full_council lives in council_full.py so both orchestrator files fit
# a council review. Re-exported here for existing callers. council_full does not
# import this module: to replace a name it calls, patch llm_council.council_full.
from llm_council.council_full import run_full_council  # noqa: E402,F401
