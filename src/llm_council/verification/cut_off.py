"""A chairman's answer that was cut off is not a verdict (#834).

The chairman writes its verdict as JSON. Cut at the output limit, the JSON is
incomplete: the structured parser gives up and the prose fallback reads
whatever fragment is left. So verify treats a cut-off synthesis as a chairman
call that failed: the verdict is `unclear`, with the reason
`output_truncated` so that a consumer which retries infrastructure failures
does not retry into the same limit.
"""

from __future__ import annotations

from typing import Any, Tuple

CUT_OFF_STATUS = "truncated"
_DETAIL = "the chairman's answer was cut off at the output limit"


def chairman_cut_off(stage3_result: Any, verdict_result: Any) -> Tuple[Any, Any]:
    """`(result, verdict)` unchanged, or the failed-chairman shape and None."""
    if not (isinstance(stage3_result, dict) and stage3_result.get("truncated") is True):
        return stage3_result, verdict_result
    return (
        {
            "model": stage3_result.get("model"),
            "response": f"Error: Unable to generate final synthesis ({CUT_OFF_STATUS}: {_DETAIL})",
            "error_status": CUT_OFF_STATUS,
            "error_detail": _DETAIL,
            # Kept for the local transcript: what arrived before the cut.
            "cut_off_response": stage3_result.get("response"),
        },
        None,
    )
