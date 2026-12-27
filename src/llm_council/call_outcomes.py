"""A request-scoped record of how each model call ended (#832).

`query_model` reduces every failure to None, so a stage that uses it (peer
review does) cannot say why a reviewer is missing. This is the one place every
direct call passes through, so the outcome is noted here and read back by the
caller that opened the recording. With no recording open, nothing is kept and
nothing changes.

Same pattern as `cache_context`: a ContextVar, set by the entry point, read at
the chokepoint. Tasks started inside the recording inherit it.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, List, Optional

CANCELLED = "cancelled"
EMPTY = "empty"
#: The call returned text that stopped at the output limit (#834).
TRUNCATED = "truncated"


class CallRecorder:
    """The calls made while a recording was open, in start order."""

    def __init__(self) -> None:
        self.stage: Optional[str] = None
        self.calls: List[Dict[str, Any]] = []


_recorder: ContextVar[Optional[CallRecorder]] = ContextVar(
    "llm_council_call_recorder", default=None
)


@contextmanager
def record_calls() -> Iterator[CallRecorder]:
    """Record every direct model call made inside the block."""
    recorder = CallRecorder()
    token = _recorder.set(recorder)
    try:
        yield recorder
    finally:
        _recorder.reset(token)


def current_calls() -> List[Dict[str, Any]]:
    """The calls recorded so far; empty when no recording is open."""
    recorder = _recorder.get()
    return list(recorder.calls) if recorder is not None else []


def current_stage() -> Optional[str]:
    """The stage the calls being made now belong to; None with no recording."""
    recorder = _recorder.get()
    return recorder.stage if recorder is not None else None


def mark_stage(stage: str) -> None:
    """Label the calls that follow with `stage`."""
    recorder = _recorder.get()
    if recorder is not None:
        recorder.stage = stage


def begin_call(model: str) -> Optional[Dict[str, Any]]:
    """Note that a call to `model` started. Returns its entry, or None."""
    recorder = _recorder.get()
    if recorder is None:
        return None
    entry: Dict[str, Any] = {
        "stage": recorder.stage,
        "model": model,
        # A call that never reports back was cancelled: its task was stopped
        # (early consensus, an outer deadline) before the provider answered.
        "status": CANCELLED,
        "latency_ms": None,
        "detail": None,
        "output_tokens": None,
    }
    recorder.calls.append(entry)
    return entry


def cut_off_marker(result: Any) -> Dict[str, Any]:
    """`{"truncated": True}` for an answer that stopped at the output limit, else `{}`.

    Spread into a stage's result so a complete answer keeps the shape it had.
    """
    cut = isinstance(result, dict) and result.get("finish_reason") == "length"
    return {"truncated": True} if cut else {}


def end_call(entry: Optional[Dict[str, Any]], result: Any) -> None:
    """Fill in how the call ended. Never raises."""
    if entry is None or not isinstance(result, dict):
        return
    status = result.get("status") or "error"
    # The client reports an empty completion as a success, so that a billed
    # call keeps its usage. For "who answered" it is not an answer.
    if status == "ok" and not str(result.get("content") or "").strip():
        status = EMPTY
    elif status == "ok" and cut_off_marker(result):
        status = TRUNCATED
    entry["status"] = status
    entry["latency_ms"] = result.get("latency_ms")
    # #834: what the answer cost in output, reasoning included. The data an
    # output limit has to be sized from.
    usage = result.get("usage")
    tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    counted = isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0
    entry["output_tokens"] = tokens if counted else None
    # `error_body` is provider-written text that the client keeps out of
    # `error` (#828). It belongs here, in what becomes the local transcript.
    parts = [str(p) for p in (result.get("error"), result.get("error_body")) if p]
    entry["detail"] = ": ".join(parts) or None
