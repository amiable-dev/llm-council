"""Why a verdict is `unclear` (ADR-047 P1, #413).

Split out of `verdict_extractor.py` for the #720 review cap; that module
re-exports `derive_unclear_reason`, so imports and patches there keep working.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from llm_council.verification.cut_off import CUT_OFF_STATUS

#: Chairman `error_status` values with a reason of their own; the rest are
#: `infra_failure`.
_CHAIRMAN_ERROR_REASONS = {CUT_OFF_STATUS: "output_truncated"}


def derive_unclear_reason(
    verdict: str,
    stage3_result: Any,
    timeout_fired: bool = False,
    diagnostics: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """ADR-047 P1: machine-readable cause for an UNCLEAR verdict (#413).

    Returns one of {"infra_failure", "output_truncated", "low_confidence",
    "timeout", "chairman_disabled", "incomplete_coverage"} when the verdict is "unclear",
    else None. (`incomplete_coverage` is set by the #556 coverage clamp in
    api.py, not derived here.) Lets
    automation apply distinct policies (retry infra, accept-and-audit low
    confidence, re-tier timeouts, or skip entirely) instead of treating every
    exit-code-2 identically.

    - timeout: the ADR-040 global deadline fired (checked first — a starved
      chairman is a scheduling problem, not an infra one)
    - chairman_disabled: chairman synthesis was skipped by config (PR #519);
      no verdict was ever computed, deliberate not incidental
    - output_truncated: the chairman's answer was cut off at the output limit
      (#834); raise the limit, a retry at the same one is cut again
    - infra_failure: the chairman call itself errored (#403 error_status —
      billing/auth/rate-limit/transport)
    - low_confidence: deliberation completed; confidence below threshold
    """
    if verdict != "unclear":
        return None
    if timeout_fired:
        return "timeout"
    if isinstance(stage3_result, dict) and stage3_result.get("chairman_disabled") is True:
        return "chairman_disabled"
    if isinstance(stage3_result, dict) and stage3_result.get("error_status"):
        # #834: a chairman cut off at the output limit is not a provider fault,
        # and a retry at the same limit is cut again.
        return _CHAIRMAN_ERROR_REASONS.get(str(stage3_result["error_status"]), "infra_failure")
    # #560: a mechanical `pass` blocked by the validity precondition or by the
    # chairman contradicting its own findings is NOT "the artifact is borderline".
    # Routing it as low_confidence tells automation "accept and audit" (ADR-047 P1)
    # for a run that should be retried or escalated.
    blocked = (diagnostics or {}).get("pass_blocked_by")
    if blocked == "deliberation_invalid":
        return "infra_failure"
    return "low_confidence"
