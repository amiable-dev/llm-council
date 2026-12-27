"""Who answered, who did not, and why: one row per model per stage (#832).

Two forms. The transcript form keeps a bounded `detail` (the provider's error
text) for the operator reading `.council/logs`. The public form, which goes
into the result and from there into CI artifacts, carries only an enumerated
outcome and a latency.

Outcomes: `ok`, `empty` (the call succeeded and returned no text), `timeout`,
`rate_limited`, `payment_required`, `auth_error`, `error` are how a call ended. `cancelled` (stopped before the provider
answered) and `not_asked` (never called, for example trimmed by the reviewer
cap) are not failures. `unknown` means nothing was recorded for that model.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

DETAIL_MAX_CHARS = 300

OK = "ok"
EMPTY = "empty"
TRUNCATED = "truncated"
ERROR = "error"
CANCELLED = "cancelled"
NOT_ASKED = "not_asked"
UNKNOWN = "unknown"
_CALL_OUTCOMES = frozenset(
    {
        OK,
        EMPTY,
        TRUNCATED,
        "timeout",
        "rate_limited",
        "payment_required",
        "auth_error",
        ERROR,
        CANCELLED,
    }
)


def _clean(detail: Any) -> str:
    """Provider-written text with control characters replaced by spaces.

    The transcript is read in terminals and log viewers; an error body must
    not be able to move the cursor or forge a line.
    """
    return "".join(ch if ch.isprintable() else " " for ch in str(detail))


def _row(
    model: str, outcome: str, latency_ms: Any = None, detail: Any = None, output_tokens: Any = None
) -> Dict[str, Any]:
    latency = latency_ms if isinstance(latency_ms, (int, float)) and latency_ms > 0 else None
    text = _clean(detail)[:DETAIL_MAX_CHARS] if detail else None
    return {
        "model": model,
        "outcome": outcome,
        "latency_ms": latency,
        "detail": text,
        # Transcript only, like `detail`. None when the call was not recorded.
        "output_tokens": output_tokens if isinstance(output_tokens, int) else None,
    }


def _from_status(
    model: str, status: Any, latency_ms: Any, detail: Any, output_tokens: Any = None
) -> Dict[str, Any]:
    # A status is provider-shaped data: anything that is not one of the known
    # strings (a list, a dict, a new word) is reported as `error`, not raised.
    outcome = status if isinstance(status, str) and status in _CALL_OUTCOMES else ERROR
    return _row(model, outcome, latency_ms, None if outcome == OK else detail, output_tokens)


def stage1_outcomes(
    asked: Optional[Iterable[str]],
    model_statuses: Optional[Dict[str, Any]],
    calls: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Rows for stage 1, from the per-model statuses the stage returns.

    `calls` is the recording, when there is one: its detail is fuller than the
    status's own error text (it includes a provider's refusal message).
    """
    statuses = model_statuses if isinstance(model_statuses, dict) else {}
    mine = [c for c in calls or [] if isinstance(c, dict) and c.get("stage") == "stage1"]
    recorded = {c.get("model"): c.get("detail") for c in mine}
    tokens = {c.get("model"): c.get("output_tokens") for c in mine}
    # The stage's own status does not say an answer was cut off; the recording does.
    cut = {c.get("model") for c in mine if c.get("status") == TRUNCATED}
    rows = []
    for model in asked or []:
        info = statuses.get(model)
        if not isinstance(info, dict) or not info.get("status"):
            rows.append(_row(model, UNKNOWN))
            continue
        status = info["status"]
        if status == OK and not str(info.get("response") or "").strip():
            status = EMPTY
        elif status == OK and model in cut:
            status = TRUNCATED
        detail = recorded.get(model) or info.get("error")
        rows.append(_from_status(model, status, info.get("latency_ms"), detail, tokens.get(model)))
    return rows


def recorded_outcomes(
    asked: Optional[Iterable[str]],
    calls: Optional[List[Dict[str, Any]]],
    stage: str,
    answered: Optional[Set[str]] = None,
    failed: Optional[Set[str]] = None,
) -> List[Dict[str, Any]]:
    """Rows for a stage whose calls were recorded by `call_outcomes`.

    `answered` is the set of models the stage returned a result for. It decides
    the row when nothing was recorded (a gateway-layer run, or a test double);
    `failed` is the set the stage itself reported as failed.
    """
    answered = answered or set()
    failed = failed or set()
    mine = [c for c in calls or [] if isinstance(c, dict) and c.get("stage") == stage]
    last = {c.get("model"): c for c in mine}
    rows = []
    for model in asked or []:
        call = last.get(model)
        if call is not None:
            rows.append(
                _from_status(
                    model,
                    call.get("status"),
                    call.get("latency_ms"),
                    call.get("detail"),
                    call.get("output_tokens"),
                )
            )
        elif model in answered:
            rows.append(_row(model, OK))
        elif model in failed:
            rows.append(_row(model, ERROR))
        else:
            rows.append(_row(model, NOT_ASKED if mine else UNKNOWN))
    return rows


def public_outcomes(rows: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Rows without free text, for the result."""
    return [
        {"model": r["model"], "outcome": r["outcome"], "latency_ms": r["latency_ms"]}
        for r in rows or []
    ]


def result_models(results: Any) -> Set[str]:
    """The models named in a stage's result list."""
    return {
        r["model"]
        for r in results or []
        if isinstance(r, dict) and isinstance(r.get("model"), str) and not r.get("error_status")
    }


def failed_models(results: Any) -> Set[str]:
    """The models whose result the stage itself marked as failed."""
    return {
        r["model"]
        for r in results or []
        if isinstance(r, dict) and isinstance(r.get("model"), str) and r.get("error_status")
    }


def public_report(outcomes: Any) -> Dict[str, List[Dict[str, Any]]]:
    """`{stage: rows}` in the public form. Empty when there is nothing."""
    if not isinstance(outcomes, dict):
        return {}
    return {stage: public_outcomes(rows) for stage, rows in outcomes.items()}
