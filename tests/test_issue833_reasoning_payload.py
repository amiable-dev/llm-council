"""#833: the reasoning object must be one the provider accepts.

OpenRouter rejects a request that carries both `reasoning.effort` and
`reasoning.max_tokens` (HTTP 400, "Only one of ... can be specified"; observed
2026-12-24). The builder used to send both, so every call that passed
`reasoning_params` would have failed.
"""

from llm_council.gateway.openrouter import build_openrouter_payload
from llm_council.gateway.types import ReasoningParams

MESSAGES = [{"role": "user", "content": "test"}]


def _reasoning(**kw):
    params = ReasoningParams(effort="medium", max_tokens=16000, **kw)
    return build_openrouter_payload("openai/o1", MESSAGES, reasoning_params=params)["reasoning"]


def test_effort_and_a_token_budget_are_never_sent_together():
    sent = _reasoning()
    assert not ("effort" in sent and "max_tokens" in sent)


def test_effort_is_the_one_that_is_sent():
    # Effort is what the tiers are defined in (ADR-026), and the provider maps
    # it to a budget for models that take one.
    assert _reasoning() == {"effort": "medium", "exclude": False}


def test_exclude_is_still_passed_through():
    assert _reasoning(exclude=True)["exclude"] is True
