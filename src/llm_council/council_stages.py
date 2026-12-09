"""Council stage functions (ADR-046 P0 split from council.py, #408).

Verbatim moves of the 3-stage deliberation functions. The orchestrators
(run_council_with_fallback, run_full_council) remain in council.py and import
these names, so existing test patches on ``llm_council.council.<stage_fn>``
keep intercepting the orchestrators' lookups unchanged.

Config helpers are looked up through the council module at call time (never at
import time) so ``llm_council.council`` patched-attribute semantics —
``patch("llm_council.council.CHAIRMAN_MODEL", ...)`` — keep working.
"""

import asyncio
import html
import logging
import random
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from llm_council.unified_config import get_config
from llm_council.gateway_adapter import (
    STATUS_ERROR,
    STATUS_OK,
    query_model,
    query_model_stream_with_status,
    query_model_with_status,
    query_models_parallel,
    query_models_with_progress,
)
from llm_council.cache import get_cache_key, get_cached_response, save_to_cache
from llm_council.early_consensus import (
    borda_update,
    early_consensus_enabled,
    estimate_reviewers_cost,
    unassailable_leader,
)
from llm_council.layer_contracts import LayerEventType, emit_layer_event
from llm_council.rubric import (
    calculate_weighted_score,
    calculate_weighted_score_with_accuracy_ceiling,
    parse_rubric_evaluation,
)
from llm_council.safety_gate import apply_safety_gate_to_score, check_response_safety
from llm_council.verdict import (
    VerdictResult,
    VerdictType,
    calculate_borda_spread,
    get_chairman_prompt,
    parse_binary_verdict,
    parse_tie_breaker_verdict,
)

from llm_council.council_usage import (
    MODEL_STATUS_ERROR,
    TIMEOUT_PER_MODEL_HARD,
    TIMEOUT_QUICK_SYNTHESIS,
    ProgressCallback,
    _add_cost_to_usage,
)
from llm_council.council_rankings import parse_ranking_from_text

logger = logging.getLogger(__name__)

# #720: stage 2 and stage 3 live in their own modules so each file fits a council
# review. They are re-exported here because this module is the import and patch
# surface; the moved code resolves the gateway calls and config helpers through
# this module at call time (see ``_late`` in either file).
from llm_council.council_stage2 import (  # noqa: E402,F401
    _RUBRIC_DIMENSIONS,
    _render_rubric_criteria,
    _render_rubric_score_keys,
    _rubric_dimension_order,
    stage2_collect_rankings,
)
from llm_council.council_stage3 import (  # noqa: E402,F401
    _record_verdict_parse_error,
    stage3_synthesize_final,
)


def _get_chairman_model():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_chairman_model()


def _get_chairman_disabled():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_chairman_disabled()


def _get_council_models():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_council_models()


def _get_max_reviewers():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_max_reviewers()


def _get_normalizer_model():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_normalizer_model()


def _get_style_normalization():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_style_normalization()


def _get_synthesis_mode():
    """Call-time lookup through council so patched-attr semantics hold."""
    import llm_council.council as council_module

    return council_module._get_synthesis_mode()


async def stage1_collect_responses(user_query: str) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Stage 1: Collect individual responses from all council models.

    Args:
        user_query: The user's question

    Returns:
        Tuple of (results list, usage dict with token counts)
    """
    messages = [{"role": "user", "content": user_query}]

    # Query all models in parallel
    responses = await query_models_parallel(_get_council_models(), messages)

    # Format results and aggregate usage
    stage1_results = []
    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    for model, response in responses.items():
        if response is not None:  # Only include successful responses
            stage1_results.append({"model": model, "response": (response.get("content") or "")})
            # Aggregate usage
            usage = response.get("usage", {})
            total_usage["prompt_tokens"] += usage.get("prompt_tokens", 0)
            total_usage["completion_tokens"] += usage.get("completion_tokens", 0)
            total_usage["total_tokens"] += usage.get("total_tokens", 0)
            _add_cost_to_usage(total_usage, usage, model=model)

    return stage1_results, total_usage


async def stage1_collect_responses_with_status(
    user_query: str,
    timeout: float = TIMEOUT_PER_MODEL_HARD,
    on_progress: Optional[ProgressCallback] = None,
    shared_raw_responses: Optional[Dict[str, Dict[str, Any]]] = None,
    models: Optional[List[str]] = None,
    on_model_complete: Optional[Callable[[str, Dict[str, Any]], Awaitable[None]]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[str, Dict[str, Any]]]:
    """
    Stage 1: Collect individual responses with per-model status tracking (ADR-012).

    This is the reliability-enhanced version of stage1_collect_responses that:
    - Returns structured status for each model (ok, timeout, error, rate_limited)
    - Supports progress callbacks for real-time updates
    - Uses tiered timeouts per ADR-012

    Args:
        user_query: The user's question
        timeout: Per-model timeout in seconds (default: TIMEOUT_PER_MODEL_HARD)
        on_progress: Optional async callback(completed, total, message) for progress
        shared_raw_responses: Optional dict that gets populated incrementally as models
            respond. Used for preserving diagnostic state when outer timeout cancels
            this function before it returns.
        models: Optional list of models to query (defaults to _get_council_models())

    Returns:
        Tuple of:
        - results list: Successful responses only
        - usage dict: Aggregated token counts
        - model_statuses dict: Per-model status information
    """
    council_models = models if models is not None else _get_council_models()
    messages = [{"role": "user", "content": user_query}]

    # Query all models with progress tracking
    # Pass shared_raw_responses so results are preserved even if we're cancelled
    responses = await query_models_with_progress(
        council_models,
        messages,
        on_progress=on_progress,
        timeout=timeout,
        shared_results=shared_raw_responses,
        on_model_complete=on_model_complete,  # ADR-046 P1: per-model stream event
    )

    # Format results and aggregate usage
    stage1_results = []
    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    model_statuses: Dict[str, Dict[str, Any]] = {}

    for model, response in responses.items():
        # Store status for every model
        model_statuses[model] = {
            "status": response.get("status", MODEL_STATUS_ERROR),
            "latency_ms": response.get("latency_ms", 0),
        }

        if response.get("error"):
            model_statuses[model]["error"] = response["error"]

        if response.get("retry_after"):
            model_statuses[model]["retry_after"] = response["retry_after"]

        # Only include successful responses in results
        if response.get("status") == STATUS_OK:
            stage1_results.append({"model": model, "response": (response.get("content") or "")})
            model_statuses[model]["response"] = (response.get("content") or "")

            # Aggregate usage
            usage = response.get("usage", {})
            total_usage["prompt_tokens"] += usage.get("prompt_tokens", 0)
            total_usage["completion_tokens"] += usage.get("completion_tokens", 0)
            total_usage["total_tokens"] += usage.get("total_tokens", 0)
            _add_cost_to_usage(total_usage, usage, model=model)

    return stage1_results, total_usage, model_statuses


def generate_partial_warning(
    model_statuses: Dict[str, Dict[str, Any]], requested: int
) -> Optional[str]:
    """
    Generate a warning message for partial results (ADR-012).

    Args:
        model_statuses: Dict mapping model names to their status info
        requested: Number of models originally requested

    Returns:
        Warning string if partial results, None if all succeeded
    """
    ok_count = sum(1 for s in model_statuses.values() if s.get("status") == STATUS_OK)

    if ok_count == requested:
        return None

    failed_models = [
        model for model, status in model_statuses.items() if status.get("status") != STATUS_OK
    ]

    failed_reasons = []
    for model in failed_models:
        status = model_statuses[model].get("status", "unknown")
        model_short = model.split("/")[-1]  # e.g., "gpt-4" from "openai/gpt-4"
        failed_reasons.append(f"{model_short} ({status})")

    return (
        f"This answer is based on {ok_count} of {requested} intended models. "
        f"Did not respond: {', '.join(failed_reasons)}."
    )


async def quick_synthesis(
    user_query: str,
    model_responses: Dict[str, Dict[str, Any]],
    timeout: float = TIMEOUT_QUICK_SYNTHESIS,
    outcome: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, int]]:
    """
    Generate a quick synthesis from partial responses (ADR-012 fallback).

    Used when the full council pipeline times out but we have some responses.
    Synthesizes directly from Stage 1 responses without peer review.

    Args:
        user_query: The original user query
        model_responses: Dict mapping model names to their response info
        timeout: Budget for the chairman call. #660: this was a hard-coded 15.0
            and is the ONLY synthesis attempt on the global-timeout path, so a
            heavyweight chairman that had just exceeded a 90s stage-1 budget was
            asked again with 15s and near-certainly failed again — the fallback
            failed hardest in exactly the case it exists to rescue. Callers pass
            the tier's per-model budget; the default survives only for direct
            callers with no tier in hand.
        outcome: Optional dict the caller supplies to learn what happened —
            ``chairman`` (ok|failed|disabled) and ``source_model`` when the text
            is one member's raw response rather than a synthesis. Mirrors the
            ``shared_raw_responses`` pattern: this function cannot label its own
            output, so it hands the facts back to whoever can.

    Returns:
        Tuple of (synthesis text, usage dict)
    """

    def _record(**facts: Any) -> None:
        if outcome is not None:
            outcome.update(facts)

    # Filter to only successful responses
    successful = {
        model: info
        for model, info in model_responses.items()
        if info.get("status") == STATUS_OK and info.get("response")
    }

    if not successful:
        _record(chairman="unused", source_model=None)
        return "Error: No model responses available for synthesis.", {}

    # #660: this is the first surviving model in dict order — i.e. the order the
    # tier pool lists them — not a quality ranking. Stage 2 never ran on this
    # path, so no quality signal exists to rank by. It used to be called
    # `best_response`, which misrepresented an arbitrary pick; the survivor set
    # is already skewed toward the faster (generally weaker) members, so the
    # honest move is to name the model rather than imply it was chosen.
    first_survivor_model = next(iter(successful))
    first_survivor_text = successful[first_survivor_model].get("response", "")

    # If chairman is disabled, return the first successful response directly
    if _get_chairman_disabled():
        _record(chairman="disabled", source_model=first_survivor_model)
        return (
            first_survivor_text,
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        )

    # Build context from available responses
    responses_text = "\n\n".join(
        [f"**{model}**:\n{info['response']}" for model, info in successful.items()]
    )

    synthesis_prompt = f"""You are synthesizing multiple AI responses into a single coherent answer.
Note: This is a PARTIAL synthesis - some models did not respond in time.

Original Question: {user_query}

Available Responses:
{responses_text}

Provide a concise synthesis of the available responses. Focus on areas of agreement
and highlight any important insights. Be clear that this is based on partial data."""

    messages = [{"role": "user", "content": synthesis_prompt}]

    # Use chairman model for synthesis
    response = await query_model(
        _get_chairman_model(), messages, timeout=timeout, disable_tools=True
    )

    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    if response is None:
        # Chairman failed — this is no longer a synthesis of any kind, just one
        # member's raw text. Report that upward so the caller can say so in the
        # heading instead of burying it in a prose marker (#660).
        _record(chairman="failed", source_model=first_survivor_model)
        return first_survivor_text, usage

    _record(chairman="ok", source_model=None)
    usage = response.get("usage", {})
    return (response.get("content") or ""), usage


def should_normalize_styles(responses: List[str]) -> bool:
    """Detect if responses are stylistically diverse enough to warrant normalization.

    Uses heuristics to detect stylistic variance:
    1. Format variance (markdown vs plain text)
    2. Length variance (coefficient of variation > 0.5)
    3. AI preamble inconsistency (some have, some don't)

    Args:
        responses: List of response text strings

    Returns:
        True if normalization would likely help reduce bias
    """
    import re
    import statistics

    if len(responses) < 2:
        return False

    # Heuristic 1: Format variance (markdown headers)
    has_markdown = [bool(re.search(r"^#+\s", r, re.MULTILINE)) for r in responses]
    if len(set(has_markdown)) > 1:  # Mix of markdown and plain
        return True

    # Heuristic 2: Length variance
    lengths = [len(r) for r in responses]
    mean_length = statistics.mean(lengths)
    if mean_length > 0:
        try:
            cv = statistics.stdev(lengths) / mean_length  # Coefficient of variation
            if cv > 0.5:  # High length variance
                return True
        except statistics.StatisticsError:
            pass  # Not enough data points

    # Heuristic 3: AI preamble detection
    preambles = [
        "as an ai",
        "as a language model",
        "i'd be happy to",
        "certainly!",
        "great question",
        "sure!",
        "absolutely!",
        "i don't have personal",
        "i'm an ai",
    ]
    preamble_counts = [
        sum(1 for p in preambles if p in r.lower()[:200])  # Check first 200 chars
        for r in responses
    ]
    if max(preamble_counts) > 0 and min(preamble_counts) == 0:
        return True  # Some have preambles, some don't

    # Heuristic 4: Code block variance
    has_code = [bool(re.search(r"```", r)) for r in responses]
    if len(set(has_code)) > 1:  # Mix of code blocks and no code blocks
        return True

    return False


async def stage1_5_normalize_styles(
    stage1_results: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """
    Stage 1.5: Normalize response styles to reduce stylistic fingerprinting.

    This optional stage rewrites all responses in a neutral style while
    preserving content, making it harder for reviewers to identify
    which model produced each response.

    Supports three modes:
    - False: Never normalize (skip this stage)
    - True: Always normalize all responses
    - "auto": Normalize only when stylistic variance is detected

    Args:
        stage1_results: Results from Stage 1

    Returns:
        Tuple of (normalized results, usage dict with token counts)
    """
    total_usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    # Handle different normalization modes
    if _get_style_normalization() == "auto":
        responses = [r["response"] for r in stage1_results]
        if not should_normalize_styles(responses):
            return stage1_results, total_usage
        # Proceed with normalization (auto-triggered)
    elif not _get_style_normalization():
        return stage1_results, total_usage
    # else: _get_style_normalization() is True, always normalize

    normalized_results = []

    for result in stage1_results:
        normalize_prompt = f"""Rewrite the following text to have a neutral, consistent style while preserving ALL content and meaning exactly.

Rules:
- Remove any AI-assistant preambles like "As an AI..." or "I'd be happy to help..."
- Use consistent markdown formatting (headers, lists, code blocks)
- Maintain a professional, neutral tone
- Do NOT add or remove any substantive content
- Do NOT add opinions or caveats not in the original
- Keep the same structure and organization

Original text:
{result["response"]}

Rewritten text:"""

        messages = [{"role": "user", "content": normalize_prompt}]
        response = await query_model(_get_normalizer_model(), messages, timeout=60.0)

        if response is not None:
            normalized_results.append(
                {
                    "model": result["model"],
                    "response": response.get("content") or result["response"],
                    "original_response": result["response"],
                }
            )
            # Aggregate usage
            usage = response.get("usage", {})
            total_usage["prompt_tokens"] += usage.get("prompt_tokens", 0)
            total_usage["completion_tokens"] += usage.get("completion_tokens", 0)
            total_usage["total_tokens"] += usage.get("total_tokens", 0)
            _add_cost_to_usage(total_usage, usage, model=result["model"])
        else:
            # If normalization fails, use original
            normalized_results.append(
                {
                    "model": result["model"],
                    "response": result["response"],
                    "original_response": result["response"],
                }
            )

    return normalized_results, total_usage


async def generate_conversation_title(user_query: str) -> str:
    """
    Generate a short title for a conversation based on the first user message.

    Args:
        user_query: The first user message

    Returns:
        A short title (3-5 words)
    """
    title_prompt = f"""Generate a very short title (3-5 words maximum) that summarizes the following question.
The title should be concise and descriptive. Do not use quotes or punctuation in the title.

Question: {user_query}

Title:"""

    messages = [{"role": "user", "content": title_prompt}]

    # Use gemini-2.5-flash for title generation (fast and cheap)
    response = await query_model("google/gemini-2.5-flash", messages, timeout=30.0)

    if response is None:
        # Fallback to a generic title
        return "New Conversation"

    title = response.get("content", "New Conversation").strip()

    # Clean up the title - remove quotes, limit length
    title = title.strip("\"'")

    # Truncate if too long
    if len(title) > 50:
        title = title[:47] + "..."

    return title
