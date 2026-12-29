"""How much of the subject the council read, as numbers and one line (#838).

A verdict over one file of eleven looked like any other: `coverage_status`
read "acknowledged" (the unread files did not fit, a reason the clamp accepts
by default) and the file list sat below the scores. This says it first.

It reports; it decides nothing. The verdict, the clamp and `coverage_status`
are untouched. Pure, and safe on a malformed receipt.
"""

from typing import Any, Dict, List, Optional

#: The one omission reason that means "selected for review, but the input had
#: no room". Every other reason is a file left out on purpose.
DID_NOT_FIT = "too_large"


def _strings(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def counts(coverage: Any) -> Optional[Dict[str, int]]:
    """Counts from a coverage receipt; None when there is no receipt.

    None, never zeros: "nothing was counted" is not "zero files".
    `reviewed_in_part` counts files cut to fit the input, which the receipt
    lists under `reviewed` because some of each was read.
    """
    if not isinstance(coverage, dict) or not coverage:
        return None
    reviewed = _strings(coverage.get("reviewed"))
    partial = set(_strings(coverage.get("partially_reviewed"))) & set(reviewed)
    omitted = coverage.get("omitted")
    reasons = (
        [o.get("reason") for o in omitted if isinstance(o, dict)]
        if isinstance(omitted, list)
        else []
    )
    did_not_fit = sum(1 for r in reasons if r == DID_NOT_FIT)
    return {
        "total": len(reviewed) + len(reasons),
        "reviewed": len(reviewed),
        "reviewed_in_full": len(reviewed) - len(partial),
        "reviewed_in_part": len(partial),
        "did_not_fit": did_not_fit,
        "skipped": len(reasons) - did_not_fit,
    }


def summary_line(coverage: Any) -> Optional[str]:
    """One sentence for a reader who will not scroll to the file list."""
    c = counts(coverage)
    if c is None:
        return None
    if c["total"] == c["reviewed_in_full"]:
        return f"**Read by the council**: all {c['total']} files."
    parts = [f"**Read by the council**: {c['reviewed']} of {c['total']} files"]
    if c["reviewed_in_part"]:
        parts.append(f" ({c['reviewed_in_full']} in full, {c['reviewed_in_part']} only in part)")
    tail = []
    if c["did_not_fit"]:
        tail.append(f"{c['did_not_fit']} did not fit the input limit and were not read")
    if c["skipped"]:
        tail.append(f"{c['skipped']} skipped (binary, ignored or similar)")
    return "".join(parts) + ("; " + "; ".join(tail) if tail else "") + "."
