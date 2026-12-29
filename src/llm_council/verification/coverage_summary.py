"""How much of the subject the council read, as numbers and one line (#838).

A verdict over one file of eleven looked like any other: `coverage_status`
read "acknowledged" (the unread files did not fit, a reason the clamp accepts
by default) and the file list sat below the scores. This says it first.

It reports; it decides nothing. The verdict, the clamp and `coverage_status`
are untouched. Pure, and safe on a malformed receipt.
"""

from typing import Any, Dict, List, Optional

#: The one omission reason that means "selected for review, but the input had
#: no room". The other reasons are a mixed set: some deliberate (binary,
#: ignored), some not (not_found, denied_secret), so they are counted together
#: as "left out for another reason" and never described as deliberate.
DID_NOT_FIT = "too_large"


def _strings(value: Any) -> List[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def counts(coverage: Any) -> Optional[Dict[str, Any]]:
    """Counts from a coverage receipt; None when there is no receipt.

    None, never zeros: "nothing was counted" is not "zero files".

    - `reviewed_in_part`: files cut to fit the input. The receipt lists them
      under `reviewed`, because some of each was read.
    - `did_not_fit` is part of `omitted`, not beside it.
    - `list_capped`: directory expansion reached its file limit. Any files
      past the limit are in NEITHER list, so `total` may be a lower bound.
      (The flag is also set when the list is exactly the limit long, so this
      says "may", not "is".)
    """
    # A receipt has at least one of its two lists. Anything else is not a
    # receipt, and counting it would report zero files for a count never made.
    if not isinstance(coverage, dict) or not ({"reviewed", "omitted"} & coverage.keys()):
        return None
    reviewed = _strings(coverage.get("reviewed"))
    partial = set(_strings(coverage.get("partially_reviewed"))) & set(reviewed)
    raw = coverage.get("omitted")
    reasons = [o.get("reason") for o in raw if isinstance(o, dict)] if isinstance(raw, list) else []
    return {
        "total": len(reviewed) + len(reasons),
        "reviewed": len(reviewed),
        "reviewed_in_full": len(reviewed) - len(partial),
        "reviewed_in_part": len(partial),
        "omitted": len(reasons),
        "did_not_fit": sum(1 for r in reasons if r == DID_NOT_FIT),
        "list_capped": coverage.get("truncated") is True,
    }


def _files(n: int) -> str:
    return f"{n} file" if n == 1 else f"{n} files"


def summary_line(coverage: Any) -> Optional[str]:
    """One sentence for a reader who will not scroll to the file list."""
    c = counts(coverage)
    if c is None:
        return None
    label = "**Read by the council**: "
    capped = " The file list reached its limit, so there may be more files that were not read."
    if c["total"] == 0:
        return label + "no files." + (capped if c["list_capped"] else "")
    if c["total"] == c["reviewed_in_full"] and not c["list_capped"]:
        return label + ("the 1 file." if c["total"] == 1 else f"all {c['total']} files.")
    text = f"{c['reviewed']} of {_files(c['total'])}"
    if c["reviewed_in_part"]:
        text += f" ({c['reviewed_in_full']} in full, {c['reviewed_in_part']} only in part)"
    tail = []
    if c["did_not_fit"]:
        tail.append(f"{c['did_not_fit']} did not fit the input limit")
    other = c["omitted"] - c["did_not_fit"]
    if other:
        tail.append(f"{other} left out for another reason (listed below)")
    if tail:
        text += "; not read: " + ", ".join(tail)
    return label + text + "." + (capped if c["list_capped"] else "")
