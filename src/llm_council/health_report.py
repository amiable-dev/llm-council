"""What a health check's findings mean, and how to say so (#720).

`mcp_server.council_health_check` does the reading and the calling: the
configuration, the tier, the connectivity probe, the chairman probe. This module
decides what those results mean for `ready` and words the answer. Pure
functions, no I/O, nothing to patch; it must not import `mcp_server`
(`tests/test_issue720_split_boundaries.py`).
"""

from typing import Any, Callable, Dict, List, Optional, Tuple

from llm_council.openrouter import STATUS_OK

__all__ = [
    "config_unreadable",
    "tier_config_warnings",
    "connectivity_entry",
    "readiness",
    "chairman_entry",
    "chairman_probe_raised",
    "estimated_durations",
]


def config_unreadable(council_version: str, error: Exception) -> Dict[str, Any]:
    """The whole answer when the configuration itself cannot be read.

    A health check that throws is strictly worse than one reporting not-ready,
    so a malformed config degrades into the same structured answer.
    """
    config_error = f"{type(error).__name__}: {error}"
    return {
        "version": council_version,
        "ready": False,
        "message": f"Configuration could not be loaded ({config_error}).",
        "config_warnings": [
            f"Reading council configuration failed ({config_error}); "
            "consult_council would fail on this configuration."
        ],
    }


def tier_config_warnings(
    default_tier: str,
    configured_models: List[str],
    effective_models: List[str],
    tier_error: Optional[str],
) -> List[str]:
    """Warnings about the tier a real run would use (#591, #608).

    `consult_council` resolves the tier contract with no fallback, so a tier
    that cannot be resolved breaks a real run and is never papered over. When it
    does resolve, a `council.models` list that differs from the tier's pool is
    reported, because the tier's pool is what runs.
    """
    if tier_error is not None:
        return [
            f"Tier '{default_tier}' could not be resolved ({tier_error}). "
            "consult_council resolves the same contract with no fallback, so a "
            "real run would fail."
        ]
    if sorted(configured_models) != sorted(effective_models):
        return [
            "council.models and the resolved tier pool disagree: a real "
            f"consult_council run at the '{default_tier}' tier uses "
            f"{effective_models}, not {configured_models}. Set "
            f"tiers.pools.{default_tier}.models to match, or rely on the tier pool."
        ]
    return []


def connectivity_entry(status: str, latency_ms: int, test_model: str) -> Dict[str, Any]:
    """The `api_connectivity` block.

    #596: it says what the probe does and does not cover. It pings a cheap lite
    model, so it answers "is the API reachable", not "will the council
    complete"; during a chairman outage those diverge.
    """
    return {
        "status": status,
        "latency_ms": latency_ms,
        "test_model": test_model,
        "probe_scope": "connectivity_only",
        "caveat": (
            "This probe covers a lite model only; it does not exercise the "
            "chairman or the council models. See the top-level ready_scope "
            "for whether the chairman was probed separately."
        ),
    }


def readiness(
    *,
    probe: Dict[str, Any],
    tier_error: Optional[str],
    effective_models: List[str],
    default_tier: str,
    deep: bool,
) -> Tuple[bool, str]:
    """`ready` and its message, once the connectivity probe has answered.

    Connectivity is necessary but not sufficient: a council with no resolvable
    models cannot deliberate however healthy the API is (#608). A chairman
    probe, when one runs, can still turn a True here into False.
    """
    if probe["status"] != STATUS_OK:
        return False, f"API connectivity issue: {probe.get('error', 'Unknown error')}"
    if tier_error is not None:
        return False, (
            f"Tier '{default_tier}' could not be resolved ({tier_error}). "
            "consult_council would fail on this configuration."
        )
    if not effective_models:
        return False, (
            f"Tier '{default_tier}' resolved to no models, so the council "
            "has nothing to deliberate with. Configure "
            f"tiers.pools.{default_tier}.models or council.models."
        )
    if deep:
        return True, "Council is ready. Use consult_council to ask questions."
    # #660 (F5): `ready` is read as a go/no-go gate before an expensive run.
    return True, (
        "API is reachable and the tier resolves to models. This does "
        "NOT probe the chairman, whose stage-3 synthesis is the single "
        "point of failure that turns an otherwise-successful run into "
        "a verdict-less one — omit deep=false to include it."
    )


def chairman_entry(
    chair_response: Dict[str, Any], latency_ms: int, chairman_model: str
) -> Tuple[Dict[str, Any], Optional[str]]:
    """The `chairman_connectivity` block, and the not-ready message if the
    chairman did not answer (#596/#660), else None."""
    entry: Dict[str, Any] = {
        "status": chair_response["status"],
        "latency_ms": latency_ms,
        "model": chairman_model,
    }
    if chair_response["status"] == STATUS_OK:
        return entry, None
    detail = chair_response.get("error") or "no detail returned"
    entry["error"] = detail
    return entry, (
        f"Chairman model {chairman_model} is not answering "
        f"({chair_response['status']}: {detail}). Stage-3 synthesis "
        "would fail, so the council cannot produce a verdict."
    )


def chairman_probe_raised(error: Exception, chairman_model: str) -> Tuple[Dict[str, Any], str]:
    """The `chairman_connectivity` block and message when the probe itself raised."""
    described = f"{type(error).__name__}: {error}"
    return (
        {"status": "error", "model": chairman_model, "error": described},
        f"Chairman probe failed: {described}",
    )


def estimated_durations(
    council_size: int, read_tier_timeout: Callable[[str], Dict[str, Any]]
) -> Dict[str, str]:
    """Per-tier duration estimates taken from the tier's own timeout budget.

    A council run is bounded by its tier's total budget, so that number, not a
    hand-written range that drifts from the config beside it, is the honest
    thing to quote (#660 F6). `read_tier_timeout` is the caller's reader, so
    environment overrides (ADR-012 Section 5) are reflected.
    """
    notes = {
        "quick": "fastest models",
        "balanced": "most models",
        "high": f"all {council_size} models",
        "reasoning": "extended thinking; raise MCP_TIMEOUT",
    }
    estimates = {}
    for tier_name, note in notes.items():
        try:
            budget = int(read_tier_timeout(tier_name)["total"])
        except Exception:
            # A health check that throws is strictly worse than one that admits
            # it could not read a budget.
            estimates[tier_name] = f"unknown ({note})"
            continue
        estimates[tier_name] = f"up to {budget}s server budget ({note})"
    return estimates
