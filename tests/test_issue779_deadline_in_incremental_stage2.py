"""#779: the overall deadline must be able to stop peer review.

Stage 2 watches its reviewers one at a time whenever a progress or stream
consumer is attached. That loop caught `CancelledError` to skip a reviewer it
had itself cancelled after early consensus, and so also swallowed the
cancellation of the whole run: `asyncio.wait_for(..., synthesis_deadline)` fired,
nothing stopped, and the consult ran on until every reviewer's own timeout.
"""

import asyncio
from unittest.mock import patch

import pytest

STAGE1 = [
    {"model": "m/one", "response": "Answer one."},
    {"model": "m/two", "response": "Answer two."},
]
REVIEWERS = ["r/one", "r/two", "r/three"]


class _Reviewers:
    """Fake reviewers: each waits until cancelled, and notes that it was."""

    def __init__(self):
        self.started = []
        self.cancelled = []

    async def __call__(self, model, messages, **kwargs):
        self.started.append(model)
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled.append(model)
            raise
        raise AssertionError("a reviewer outlived the deadline")


async def _noop_progress(done, total, message):
    return None


async def _run_stage2(reviewers, **kwargs):
    from llm_council.council_stage2 import stage2_collect_rankings

    with patch("llm_council.council_stage2.query_model", reviewers):
        return await stage2_collect_rankings(
            "q", STAGE1, timeout=30.0, models=REVIEWERS, on_progress=_noop_progress, **kwargs
        )


async def test_a_deadline_stops_the_incremental_review_promptly():
    reviewers = _Reviewers()
    loop = asyncio.get_running_loop()
    started = loop.time()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_run_stage2(reviewers), timeout=0.2)
    assert loop.time() - started < 2.0, "the deadline was ignored"
    assert sorted(reviewers.started) == sorted(REVIEWERS)


async def test_outstanding_reviewers_are_cancelled_not_left_running():
    """Each abandoned call is a model request still being paid for."""
    reviewers = _Reviewers()
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(_run_stage2(reviewers), timeout=0.2)
    await asyncio.sleep(0)  # let the cancellations land
    assert sorted(reviewers.cancelled) == sorted(REVIEWERS)


async def test_cancelling_the_caller_propagates():
    reviewers = _Reviewers()
    task = asyncio.ensure_future(_run_stage2(reviewers))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_a_deadline_during_a_progress_callback_still_stops_the_reviewers():
    """The cancellation can land on any await in the loop, not only on a
    reviewer. One reviewer answers at once; its progress callback is then slow,
    and the deadline fires while that callback is being awaited."""
    reviewers = _Reviewers()

    async def one_answers(model, messages, **kwargs):
        if model == REVIEWERS[0]:
            return {"content": "FINAL RANKING:\n1. Response A\n2. Response B", "usage": {}}
        return await reviewers(model, messages, **kwargs)

    in_callback = asyncio.Event()

    async def slow_progress(done, total, message):
        in_callback.set()
        await asyncio.sleep(30)

    from llm_council.council_stage2 import stage2_collect_rankings

    with patch("llm_council.council_stage2.query_model", one_answers):
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(
                stage2_collect_rankings(
                    "q", STAGE1, timeout=30.0, models=REVIEWERS, on_progress=slow_progress
                ),
                timeout=0.2,
            )
    assert in_callback.is_set(), "the deadline did not land inside the callback"
    await asyncio.sleep(0)
    assert sorted(reviewers.cancelled) == sorted(REVIEWERS[1:])


async def test_the_sse_runner_passes_the_high_tier_deadline():
    """The stream endpoint always attaches a consumer, so it is the caller this
    fix reaches hardest. It must pass an overall deadline it can live with: an
    omitted kwarg means the orchestrator's 40 s default (the shape of #648)."""
    from llm_council.council_usage import TIMEOUT_SYNTHESIS_TRIGGER
    from llm_council.tier_contract import create_tier_contract
    from llm_council.webhooks import _council_runner

    seen = {}

    async def fake_council(prompt, **kwargs):
        seen.update(kwargs)
        return {"synthesis": "s", "model_responses": {}, "metadata": {"status": "complete"}}

    with patch.object(_council_runner, "run_council_with_fallback", side_effect=fake_council):
        events = [event async for event in _council_runner.run_council("q")]

    assert events[-1]["event"] == "council.complete"
    expected = create_tier_contract("high").deadline_ms / 1000
    assert seen["synthesis_deadline"] == expected
    assert expected > TIMEOUT_SYNTHESIS_TRIGGER
    # Only the deadline: the tier itself would change the models and chairman,
    # and a per-model timeout would change which models make stage 1.
    assert "tier_contract" not in seen
    assert "per_model_timeout" not in seen
