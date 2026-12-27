"""A verdict needs reviewers.

When every stage-1 reviewer fails (no credit, provider outage, timeouts), the
pipeline still reaches the chairman, who then judges the change alone. That is
one model's opinion, not a council review, and must not be reported as a
verdict. Such a run is `unclear` with `unclear_reason: "infra_failure"`, which
the gate reports as `not_run`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence, Tuple

NO_REVIEWERS_NOTE = (
    "No reviewer returned a response, so the council did not review this change. "
    "What follows is the chairman's reading alone and is not a verdict."
)


def count_reviewer_responses(stage1_results: Optional[Sequence[Any]]) -> int:
    """Stage-1 entries that carry response text."""
    count = 0
    for entry in stage1_results or ():
        if not isinstance(entry, dict):
            continue
        response = entry.get("response")
        # #834: a review that stopped at the output limit is not a whole review.
        if isinstance(response, str) and response.strip() and entry.get("truncated") is not True:
            count += 1
    return count


def rationale_without_reviewers(rationale: Any) -> str:
    """The note above, followed by whatever the chairman wrote."""
    text = rationale if isinstance(rationale, str) else ""
    return NO_REVIEWERS_NOTE + ("\n\n" + text if text else "")


def require_reviewers(
    responded: int,
    verdict: str,
    unclear_reason: Optional[str],
    verification_output: Dict[str, Any],
) -> Tuple[str, Optional[str]]:
    """`(verdict, unclear_reason)` after the rule above.

    With at least one reviewer nothing changes. With none, the verdict is
    `unclear` / `infra_failure` whichever way the chairman leaned, and the
    rationale in `verification_output` says so.
    """
    if responded > 0:
        return verdict, unclear_reason
    verification_output["rationale"] = rationale_without_reviewers(
        verification_output.get("rationale")
    )
    return "unclear", "infra_failure"
