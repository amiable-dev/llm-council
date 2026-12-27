"""An output limit for the calls of one verify run (#834). Off unless asked for.

Why: the provider holds credit for each running call, namely its input plus
the tokens `max_tokens` allows, or a fixed ceiling when none is sent. A
council sends several calls at once, so with no limit each is held at the
ceiling and calls can be refused for credit that is there. A limit lowers
what each call holds.

Why opt-in: a limit can cut an answer short. `verification/cut_off.py` and
the `truncated` outcome make that visible, but a review that is cut off is
still a review lost.

Request-scoped, like `cache_context`: the verify run opens the scope, the
payload builder reads it, and nothing else changes. Outside a scope, and
with the switch off, a request is exactly what it was.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Dict, Iterator, Optional

from .call_outcomes import current_stage
from .unified_config import get_config

logger = logging.getLogger(__name__)

STAGES = ("stage1", "stage2", "stage3")

_caps: ContextVar[Optional[Dict[str, int]]] = ContextVar("llm_council_output_caps", default=None)


def caps_for(tier: Optional[str]) -> Dict[str, int]:
    """`{stage: tokens}` for the tier, or `{}`: switched off, a tier without
    measured numbers, or a configuration that cannot be read."""
    try:
        cap = get_config().verification.output_cap
        if not cap.enabled or tier not in cap.tiers:
            return {}
        return {stage: int(getattr(cap, stage)) for stage in STAGES}
    except Exception:
        logger.debug("output cap unavailable for %s", tier, exc_info=True)
        return {}


@contextmanager
def output_caps(tier: Optional[str]) -> Iterator[None]:
    """Apply the tier's limits to the calls made inside the block."""
    token = _caps.set(caps_for(tier) or None)
    try:
        yield
    finally:
        _caps.reset(token)


def current_cap() -> Optional[int]:
    """The limit for the stage now running, or None."""
    caps = _caps.get()
    if not caps:
        return None
    return caps.get(current_stage() or "")
