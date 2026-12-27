"""What a provider said when it refused a call for payment (HTTP 402).

Pure. The text built here describes the caller's account, so it goes to the
local transcript only (`error_body`, #828), never into a call's `error`.

A 402 is not one thing (OpenRouter limits reference, read 2026-12-26):
`metadata.reason` is `in_flight_budget_exhausted` when credit is held for
calls still running, which passes and may carry `Retry-After`, or
`weight_exceeds_budget` when this one request is too large for the budget,
which a retry cannot fix. The reason sits after the message in the body, and
the 300-character cut used to remove it.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

BODY_MAX_CHARS = 300
_WORD = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _word(value: Any) -> Optional[str]:
    return value if isinstance(value, str) and _WORD.fullmatch(value) else None


def describe(body: Any, retry_after: Any) -> str:
    """The reason fields, when the body has them, then the body cut to length.

    Fields are copied only when they are a single plain word, so provider text
    cannot forge one. Anything else leaves the body as it was.
    """
    text = body if isinstance(body, str) else ""
    try:
        error = json.loads(text).get("error")
        metadata = error.get("metadata") if isinstance(error, dict) else None
    except Exception:
        metadata = None
    if not isinstance(metadata, dict):
        return text[:BODY_MAX_CHARS]
    fields = {
        "reason": _word(metadata.get("reason")),
        "limit_source": _word(metadata.get("limit_source")),
        "retry_after": _word(retry_after),
    }
    shown = " ".join(f"{k}={v}" for k, v in fields.items() if v)
    return (f"[{shown}] " if shown else "") + text[:BODY_MAX_CHARS]
