"""What verify asks of its first-stage reviewers: a reasoning effort (#833).

Measured on review prompts of 27K to 47K characters (2026-12-24): left at
their provider's default effort, some seats reason for minutes — one wrote
24,000 to 35,000 output tokens for a review the others write in 1,000 to
6,000 — and the tier's per-model limit drops them from every large review.
ADR-026 Phase 2 always gave each tier an effort for stage 1; no stage sent it.

Pure decisions, no model calls. Only the verify pipeline uses this module
(test-pinned): the consult path is unchanged.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from ..gateway.types import ReasoningParams
from ..unified_config import get_config

logger = logging.getLogger(__name__)

#: The tiers whose effort was measured on review-sized input. Quick and
#: reasoning send nothing until someone measures them.
EFFORT_TIERS = ("balanced", "high")

#: The effort words the provider accepts.
EFFORTS = frozenset({"minimal", "low", "medium", "high", "xhigh"})


def stage1_reasoning(tier: Optional[str]) -> Dict[str, Any]:
    """Keyword arguments for the stage-1 call: `{"reasoning_params": …}` or `{}`.

    `{}` leaves the request exactly as it was. It is the answer when the
    operator switched reasoning off (`model_intelligence.reasoning.enabled`,
    `LLM_COUNCIL_REASONING_ENABLED=false`) or switched it off for stage 1, for
    a tier that was not measured, for an effort the provider does not know,
    and when the configuration cannot be read: a setting must never be the
    reason a review fails.
    """
    if tier not in EFFORT_TIERS:
        return {}
    try:
        reasoning = get_config().model_intelligence.reasoning
        if not (reasoning.enabled and reasoning.stages.stage1):
            return {}
        effort = getattr(reasoning.effort_by_tier, tier, None)
    except Exception:
        logger.debug("reasoning effort unavailable for %s", tier, exc_info=True)
        return {}
    if not isinstance(effort, str) or effort not in EFFORTS:
        return {}
    # The provider takes an effort or a budget, never both (#833); the budget
    # field is required by the type and is not sent.
    return {"reasoning_params": ReasoningParams(effort=effort, max_tokens=0)}
