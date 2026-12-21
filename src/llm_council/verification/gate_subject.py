"""ADR-057 D2: what `gate` tells the verify pipeline about its subject.

Request-scoped ContextVar, the same pattern as `cache_context`. Only the
`gate` command publishes one. `verify` through MCP and HTTP publishes none,
and every reader treats "none" as "behave as before".
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class GateSubject:
    #: When set, the changed set is `diff_base..snapshot`. When None, discovery
    #: diffs the snapshot against its first parent (#704).
    diff_base: Optional[str] = None
    #: The commit the ignore file is read from. None means the snapshot.
    ignore_from: Optional[str] = None


_gate_subject: ContextVar[Optional[GateSubject]] = ContextVar(
    "llm_council_gate_subject", default=None
)


def set_gate_subject(subject: GateSubject) -> None:
    _gate_subject.set(subject)


def get_gate_subject() -> Optional[GateSubject]:
    return _gate_subject.get()


def clear_gate_subject() -> None:
    _gate_subject.set(None)
