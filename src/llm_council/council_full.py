"""The tier-agnostic council orchestrator (#720 split from council.py).

``run_full_council`` moved here so both orchestrator files fit a council review.
``council`` re-exports it and stays the import and patch surface: every stage
function, helper and config getter this code calls is looked up on
``llm_council.council`` each time it runs (``_late``), so
``patch("llm_council.council.stage2_collect_rankings", ...)`` still bites.

The move is verbatim except one line: a ``logging.getLogger(__name__)`` call now
names ``"llm_council.council"``, so the log record keeps its logger name.
"""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from llm_council.verdict import VerdictType
from llm_council.webhooks import WebhookConfig
from llm_council.webhooks.run_session import deliver_council_webhooks

# Same logger as before the move, so log filters and captures keep matching.
logger = logging.getLogger("llm_council.council")


def _late(name: str) -> Callable[..., Any]:
    """Resolve ``name`` on ``llm_council.council`` each time it is called.

    Tests and callers patch the stage functions and helpers on ``council``, the
    module this code used to live in, so those names are looked up there at call
    time, never bound at import. A patch on this module's own attribute also
    works: it replaces the forwarder.
    """

    def forward(*args: Any, **kwargs: Any) -> Any:
        from llm_council import council

        return getattr(council, name)(*args, **kwargs)

    forward.__name__ = name
    return forward


_build_usage_summary = _late("_build_usage_summary")
_get_cache_enabled = _late("_get_cache_enabled")
_get_chairman_model = _late("_get_chairman_model")
_get_council_models = _late("_get_council_models")
_get_exclude_self_votes = _late("_get_exclude_self_votes")
_get_max_reviewers = _late("_get_max_reviewers")
_get_style_normalization = _late("_get_style_normalization")
_get_synthesis_mode = _late("_get_synthesis_mode")
calculate_aggregate_rankings = _late("calculate_aggregate_rankings")
calculate_quality_metrics = _late("calculate_quality_metrics")
check_response_safety = _late("check_response_safety")
derive_position_mapping = _late("derive_position_mapping")
detect_deadlock = _late("detect_deadlock")
emit_external_spend = _late("emit_external_spend")
emit_usage_metrics = _late("emit_usage_metrics")
evaluate_and_log_shadow_depth = _late("evaluate_and_log_shadow_depth")
extract_dissent_from_stage2 = _late("extract_dissent_from_stage2")
extract_scores_from_stage2 = _late("extract_scores_from_stage2")
get_cache_key = _late("get_cache_key")
get_cached_response = _late("get_cached_response")
get_config = _late("get_config")
get_telemetry = _late("get_telemetry")
parsed_ranking_of = _late("parsed_ranking_of")
persist_council_performance = _late("persist_council_performance")
rankings_to_position_tuples = _late("rankings_to_position_tuples")
resolve_stage_timeout = _late("resolve_stage_timeout")
run_bias_audit = _late("run_bias_audit")
save_to_cache = _late("save_to_cache")
should_include_quality_metrics = _late("should_include_quality_metrics")
stage1_5_normalize_styles = _late("stage1_5_normalize_styles")
stage1_collect_responses = _late("stage1_collect_responses")
stage2_collect_rankings = _late("stage2_collect_rankings")
stage3_synthesize_final = _late("stage3_synthesize_final")


@deliver_council_webhooks
async def run_full_council(
    user_query: str,
    bypass_cache: bool = False,
    models: Optional[List[str]] = None,
    *,
    per_model_timeout: Optional[float] = None,
    webhook_config: Optional[WebhookConfig] = None,
    webhook_delivery: str = "await",
    verdict_type: VerdictType = VerdictType.SYNTHESIS,
    include_dissent: bool = False,
) -> Tuple[List, List, Dict, Dict]:
    """
    Run the complete 3-stage council process.

    Pipeline:
    1. Stage 1: Collect individual responses from all council models
    2. Stage 1.5 (optional): Normalize response styles if _get_style_normalization() is enabled
    3. Stage 2: Anonymous peer review with JSON-based rankings
    4. Stage 3: Chairman synthesis (consensus, debate, or verdict mode)

    Args:
        user_query: The user's question
        bypass_cache: If True, skip cache lookup and force fresh query
        models: Optional list of model identifiers to use (overrides _get_council_models())
        per_model_timeout: #648 — the caller's per-model budget in seconds, used
            to derive the Stage 2 / Stage 3 budgets via resolve_stage_timeout()
            (tier value, floored at 120s). This orchestrator is tier-agnostic,
            so callers that have a tier pass its per_model_timeout_ms; None keeps
            the historical 120s. NOTE: it deliberately does NOT re-budget Stage 1,
            which retains stage1_collect_responses' own default — widening that is
            a separate change, outside #648.
        webhook_config, webhook_delivery: consumed by @deliver_council_webhooks
            (webhooks/run_session.py), which owns the whole event lifecycle
        verdict_type: Type of verdict to render (ADR-025b Jury Mode):
            - SYNTHESIS: Default behavior, unstructured natural language synthesis
            - BINARY: Go/no-go decision (approved/rejected)
            - TIE_BREAKER: Chairman resolves deadlocked decisions
        include_dissent: If True, extract minority opinions from Stage 2 (ADR-025b)

    Returns:
        Tuple of (stage1_results, stage2_results, stage3_result, metadata)
        For BINARY/TIE_BREAKER modes, metadata includes 'verdict' with VerdictResult
    """
    # #648: Stage 2/3 budgets (see resolve_stage_timeout). None ⇒ the 120s floor,
    # i.e. byte-identical to the pre-#648 behaviour for callers that don't pass one.
    stage_timeout = resolve_stage_timeout(per_model_timeout)

    # Check cache first (unless bypassed)
    cache_key = get_cache_key(user_query)
    if _get_cache_enabled() and not bypass_cache:
        cached = get_cached_response(cache_key)
        if cached:
            # Add cache hit indicator to metadata
            metadata = cached.get("metadata", {})
            metadata["cache_hit"] = True
            metadata["cache_key"] = cache_key
            return (
                cached.get("stage1_results", []),
                cached.get("stage2_results", []),
                cached.get("stage3_result", {}),
                metadata,
            )

    # Initialize usage tracking
    total_usage = {
        "stage1": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "stage1_5": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "stage2": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "stage3": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }

    # Stage 1: Collect individual responses
    stage1_results, stage1_usage = await stage1_collect_responses(user_query)
    total_usage["stage1"] = stage1_usage
    num_responses = len(stage1_results)

    # ADR-016: Safety Gate - check responses for harmful content
    # ADR-031: Get evaluation config from unified_config
    eval_config = get_config().evaluation
    safety_results = {}
    if eval_config.safety.enabled:
        for result in stage1_results:
            model = result.get("model", "unknown")
            response = result.get("response", "")
            safety_check = check_response_safety(response)
            safety_results[model] = {
                "passed": safety_check.passed,
                "reason": safety_check.reason,
                "flagged_patterns": safety_check.flagged_patterns,
            }
            # Add safety result to the stage1 result
            result["safety_check"] = safety_results[model]

    # If no models responded successfully, return error
    if num_responses == 0:
        return (
            [],
            [],
            {"model": "error", "response": "All models failed to respond. Please try again."},
            {"usage": total_usage},
        )

    # Handle small councils (N ≤ 2) - peer review is unstable or meaningless
    degraded_mode = None
    stage2_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    stage1_5_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    if num_responses == 1:
        # Single model: skip peer review entirely
        degraded_mode = "single_model"
        stage2_results: List[Dict[str, Any]] = []
        # Enhanced format (v0.3.0+) with explicit display_index
        label_to_model = {"Response A": {"model": stage1_results[0]["model"], "display_index": 0}}
        aggregate_rankings = [
            {
                "model": stage1_results[0]["model"],
                "rank": 1,
                "average_score": None,
                "average_position": None,
                "vote_count": 0,
                "note": "Single model - no peer review",
            }
        ]
    elif num_responses == 2:
        # Two models: peer review gives only 1 vote each (unstable)
        # Proceed but mark as degraded
        degraded_mode = "two_models"
        responses_for_review, stage1_5_usage = await stage1_5_normalize_styles(stage1_results)
        stage2_results, label_to_model, stage2_usage = await stage2_collect_rankings(
            user_query,
            responses_for_review,
            timeout=stage_timeout,  # #648: was the 120s default
        )
        aggregate_rankings = calculate_aggregate_rankings(stage2_results, label_to_model)
        # Add warning to each ranking
        for r in aggregate_rankings:
            r["note"] = "Two-model council - rankings based on single vote"
    else:
        # Normal flow (N ≥ 3)
        responses_for_review, stage1_5_usage = await stage1_5_normalize_styles(stage1_results)
        stage2_results, label_to_model, stage2_usage = await stage2_collect_rankings(
            user_query,
            responses_for_review,
            timeout=stage_timeout,  # #648: was the 120s default
        )
        aggregate_rankings = calculate_aggregate_rankings(stage2_results, label_to_model)

    total_usage["stage1_5"] = stage1_5_usage
    total_usage["stage2"] = stage2_usage

    # ADR-025b: Detect deadlock and escalate to TIE_BREAKER if needed
    effective_verdict_type = verdict_type
    deadlock_detected = False
    if verdict_type == VerdictType.BINARY and aggregate_rankings:
        # Extract Borda scores for deadlock detection
        borda_scores = [r.get("borda_score", 0.0) for r in aggregate_rankings if "borda_score" in r]
        if detect_deadlock(borda_scores, threshold=0.1):
            deadlock_detected = True
            effective_verdict_type = VerdictType.TIE_BREAKER
            import logging

            logging.getLogger("llm_council.council").info(
                f"Deadlock detected (top 2 within threshold). "
                f"Escalating from BINARY to TIE_BREAKER mode."
            )

    # ADR-015: Run bias audit if enabled
    bias_audit_result = None
    if eval_config.bias.audit_enabled and len(stage2_results) > 0:
        # Extract scores from Stage 2 results
        stage2_scores = extract_scores_from_stage2(stage2_results, label_to_model)
        # Derive position mapping from label_to_model (Response A → 0, Response B → 1, etc.)
        position_mapping = derive_position_mapping(label_to_model)
        # Run bias audit with position data for position bias detection
        bias_audit_result = run_bias_audit(
            stage1_results, stage2_scores, position_mapping=position_mapping
        )

    # Stage 3: Synthesize final answer (with mode and verdict type support)
    stage3_result, stage3_usage, verdict_result = await stage3_synthesize_final(
        user_query,
        stage1_results,  # Use original responses for synthesis context
        stage2_results,
        aggregate_rankings,
        verdict_type=effective_verdict_type,  # May be escalated to TIE_BREAKER
        timeout=stage_timeout,  # #648: was the 120s default
    )
    total_usage["stage3"] = stage3_usage

    # If we escalated due to deadlock, update the verdict result
    if deadlock_detected and verdict_result is not None:
        verdict_result.deadlocked = True

    # ADR-025b: Extract constructive dissent from Stage 2 if requested
    dissent_text = None
    if include_dissent and stage2_results:
        dissent_text = extract_dissent_from_stage2(stage2_results)
        if dissent_text and verdict_result is not None:
            verdict_result.dissent = dissent_text

    # ADR-011: assemble the usage summary (tokens + cost + per-model).
    usage_summary = _build_usage_summary(total_usage)
    # ADR-011 Phase 2: emit OTel GenAI token/cost metrics (soft-fail).
    emit_usage_metrics(usage_summary)

    # ADR-011 / #692: write the local cost trail for this entry point too.
    # `run_full_council` is tier-agnostic and backs POST /v1/council/run, so
    # leaving it out would have made HTTP spend invisible in exactly the way
    # consult spend was. Its own session id is a fresh UUID: council ids are
    # not the harness's and join to nothing outside this file (see #695).
    # `run_full_council` does not measure per-model latency — its stage 1
    # helper returns only {model, response} — so the statuses carry no
    # `latency_ms` and the record stores None rather than a fabricated 0 ms.
    # A zero would enter the p50/p95 percentiles that decide whether a model
    # fits its tier's time budget, which is a measurement claim this entry
    # point is not entitled to make.
    persist_council_performance(
        session_id=str(uuid.uuid4()),
        model_statuses={
            r["model"]: {"status": "ok"}
            for r in stage1_results
            if isinstance(r, dict) and isinstance(r.get("model"), str)
        },
        aggregate_rankings=aggregate_rankings,
        stage2_results=stage2_results,
        usage_summary=usage_summary,
    )

    # ADR-056 / #695: same figure, external destination.
    emit_external_spend(
        operation="consult",
        usage_summary=usage_summary,
        model=_get_chairman_model(),
    )

    # Collect abstention info and score/rank mismatches from Stage 2
    abstentions = []
    score_rank_mismatches = []
    for r in stage2_results:
        parsed = parsed_ranking_of(r)
        if parsed.get("abstained"):
            abstentions.append(
                {"model": r["model"], "reason": parsed.get("abstention_reason", "Unknown")}
            )
        if parsed.get("score_rank_mismatch"):
            score_rank_mismatches.append(
                {
                    "model": r["model"],
                    "note": "Ranking order used (scores ignored per council recommendation)",
                }
            )

    # Prepare metadata with configuration info
    metadata = {
        "label_to_model": label_to_model,
        "aggregate_rankings": aggregate_rankings,
        "config": {
            "synthesis_mode": _get_synthesis_mode(),
            "exclude_self_votes": _get_exclude_self_votes(),
            "style_normalization": _get_style_normalization(),
            "max_reviewers": _get_max_reviewers(),
            "council_size": len(_get_council_models()),
            "responses_received": num_responses,
            "chairman": _get_chairman_model(),
            "verdict_type": verdict_type.value,  # ADR-025b: Requested verdict type
            "effective_verdict_type": effective_verdict_type.value,  # ADR-025b: Actual type used
            "deadlock_detected": deadlock_detected,  # ADR-025b: True if escalated to TIE_BREAKER
            "include_dissent": include_dissent,  # ADR-025b: Dissent extraction enabled
        },
        "usage": usage_summary,
    }

    # ADR-025b: Add verdict result for BINARY/TIE_BREAKER modes
    if verdict_result is not None:
        metadata["verdict"] = verdict_result.to_dict()

    # ADR-025b: Add dissent to metadata if extracted (even without verdict)
    if dissent_text and verdict_result is None:
        metadata["dissent"] = dissent_text

    # Add abstention info if any reviewers abstained
    if abstentions:
        metadata["abstentions"] = abstentions

    # Add score/rank mismatch warnings if any detected
    if score_rank_mismatches:
        metadata["score_rank_mismatches"] = score_rank_mismatches

    # Add degraded mode info if applicable
    if degraded_mode:
        metadata["degraded_mode"] = degraded_mode

    # ADR-015: Add bias audit results if enabled and computed
    if bias_audit_result is not None:
        from dataclasses import asdict

        metadata["bias_audit"] = asdict(bias_audit_result)

    # ADR-016: Add safety gate results if enabled
    if eval_config.safety.enabled and safety_results:
        metadata["safety_gate"] = {
            "enabled": True,
            "results": safety_results,
            "failed_models": [
                model for model, result in safety_results.items() if not result["passed"]
            ],
            "score_cap": eval_config.safety.score_cap,
        }

    # ADR-036: Add quality metrics if enabled.
    #
    # #677: this was the one telemetry path with no guard at either end. A model
    # that received no position votes carries `average_position=None` (ADR-027
    # keeps 0-vote candidates), the old coalesce returned that stored None, and
    # CSS raised TypeError — failing an otherwise COMPLETED deliberation on the
    # HTTP path, where metrics default ON. Annotation never fails a run (same
    # contract as cost accounting, PostHog emission and shadow depth).
    if should_include_quality_metrics() and len(stage1_results) > 0:
        try:
            # Convert stage1_results list to dict format expected by quality metrics
            stage1_dict = {
                r["model"]: {"content": r.get("response", "")} for r in stage1_results
            }

            # (model_id, avg_position) tuples; unranked candidates are dropped.
            rankings_tuples = rankings_to_position_tuples(aggregate_rankings)

            if len(rankings_tuples) >= 2:
                quality_metrics = calculate_quality_metrics(
                    stage1_responses=stage1_dict,
                    stage2_rankings=stage2_results,
                    stage3_synthesis=stage3_result,
                    aggregate_rankings=rankings_tuples,
                    label_to_model=label_to_model,
                )
                metadata["quality_metrics"] = quality_metrics.to_dict()
            else:
                # One ranked candidate cannot evidence consensus; CSS would
                # report a trivial 1.0. Report nothing rather than a fiction.
                logger.debug(
                    "quality metrics skipped: %d ranked candidate(s)",
                    len(rankings_tuples),
                )
        except Exception as exc:
            logger.warning("quality metrics failed (ignored): %s", exc, exc_info=True)

    # ADR-044 P3 (#618): shadow depth telemetry — internally soft-fail,
    # writes .council/depth/decisions.jsonl, response payload unchanged.
    # Deliberately outside the quality-metrics block: that flag governs
    # response annotation, not internal signals (#618 design review).
    evaluate_and_log_shadow_depth(
        entry_point="run_full_council",
        stage2_results=stage2_results,
        label_to_model=label_to_model,
        aggregate_rankings=aggregate_rankings,
        council_models=models or _get_council_models(),
    )

    # Emit telemetry event (non-blocking, fire-and-forget)
    telemetry = get_telemetry()
    if telemetry.is_enabled():
        telemetry_event = {
            "type": "council_completed",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "council_size": len(_get_council_models()),
            "responses_received": num_responses,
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
        # Fire-and-forget - don't await to avoid blocking response
        import asyncio

        asyncio.create_task(telemetry.send_event(telemetry_event))

    # Save to cache if caching is enabled
    if _get_cache_enabled():
        metadata["cache_hit"] = False
        metadata["cache_key"] = cache_key
        save_to_cache(cache_key, stage1_results, stage2_results, stage3_result, metadata)

    return stage1_results, stage2_results, stage3_result, metadata
