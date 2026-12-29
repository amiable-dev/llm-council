"""#844: a default seat needs samples on the input the gate actually sends.

The seat test (`test_tier_pool_hygiene.py`) asks for smoke samples before a
model takes a default seat. Those come from short consult prompts. Two seats
passed it in 1.3.0 and then failed on review-sized prompts: `z-ai/glm-5.3`
took 130 s and more against a 90 s limit, and
`deepseek/deepseek-v4.1-flash-1214` took 50 to 124 s against 45 s.

So each seat in the tiers verify uses on large input also needs first-stage
samples on a prompt near the tier's input cap, at the effort the tier sends
today. Samples live in `tests/fixtures/seats/long_prompt_samples.json`, one row
per call, copied from gate results.

The rule is the worst sample, not the mean: a seat that answers in time in 3
of 8 reviews is not a working seat.
"""

import json
import pathlib
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import pytest
import yaml

from llm_council.config_models import UnifiedConfig
from llm_council.tier_contract import get_tier_timeout
from llm_council.verification.constants import TIER_MAX_CHARS
from llm_council.verification.reviewer_effort import stage1_reasoning

REPO = pathlib.Path(__file__).resolve().parent.parent
POOLS = REPO / "src" / "llm_council" / "models" / "default_pools.yaml"
SAMPLES = REPO / "tests" / "fixtures" / "seats" / "long_prompt_samples.json"

#: The tiers verify and gate run on large input. `quick` caps input at 15K.
TIERS = ("balanced", "high", "reasoning")
MIN_SAMPLES = 3
#: A sample counts when its prompt is at least this share of the tier's cap.
NEAR_CAP = 0.8

#: Seats that do not meet the rule today. Each names its ticket and must still
#: be a real gap: `test_an_exception_is_still_needed` fails when it is not, so
#: an entry cannot outlive its reason.
EXCEPTIONS: Dict[Tuple[str, str], Dict[str, str]] = {
    ("balanced", "deepseek/deepseek-v4.1-flash-1214"): {
        "issue": "#843",
        "date": "2026-12-29",
        "why": "answered in time in 4 of 7 reviews near the cap at effort `low`",
    },
    **{
        ("reasoning", model): {
            "issue": "#855",
            "date": "2026-12-29",
            "why": "no samples near the 50K cap; the tier's calls have not been bought",
        }
        for model in (
            "openai/gpt-6.2-sol-pro",
            "anthropic/claude-opus-5.6",
            "z-ai/glm-5.3",
            "deepseek/deepseek-v4-pro-0813",
        )
    },
}


def _shipped(fn):
    """Read tier settings as shipped, not through this checkout's config file."""
    with patch("llm_council.verification.reviewer_effort.get_config", return_value=UnifiedConfig()):
        return fn()


def tier_effort(tier: str) -> Optional[str]:
    params = _shipped(lambda: stage1_reasoning(tier)).get("reasoning_params")
    return getattr(params, "effort", None)


def tier_limit(tier: str) -> float:
    return float(get_tier_timeout(tier)["per_model"])


def seats() -> List[Tuple[str, str]]:
    pools = yaml.safe_load(POOLS.read_text())["pools"]
    return [(tier, model) for tier in TIERS for model in pools[tier]["models"]]


def load_samples() -> List[Dict[str, Any]]:
    return json.loads(SAMPLES.read_text())["samples"]


def gap(
    tier: str,
    model: str,
    samples: List[Dict[str, Any]],
    *,
    limit: float,
    effort: Optional[str],
    cap: int,
) -> Optional[str]:
    """Why the seat does not meet the rule, or None. Pure: the tier's limit,
    effort and cap are passed in, so a past state can be checked too."""
    mine = [
        s
        for s in samples
        if s["tier"] == tier
        and s["model"] == model
        and s.get("effort") == effort
        and s["prompt_chars"] >= NEAR_CAP * cap
    ]
    if len(mine) < MIN_SAMPLES:
        return (
            f"{len(mine)} sample(s) at effort {effort!r} on a prompt of "
            f"{int(NEAR_CAP * cap):,}+ characters; {MIN_SAMPLES} needed"
        )
    bad = [s for s in mine if s["outcome"] != "ok" or s["seconds"] > limit]
    if bad:
        worst = max(bad, key=lambda s: s["seconds"])
        return (
            f"{len(bad)} of {len(mine)} samples did not answer within {limit:g} s "
            f"(worst: {worst['outcome']} at {worst['seconds']:g} s, {worst['date']})"
        )
    return None


def _gap_today(tier: str, model: str) -> Optional[str]:
    return gap(
        tier,
        model,
        load_samples(),
        limit=tier_limit(tier),
        effort=tier_effort(tier),
        cap=TIER_MAX_CHARS[tier],
    )


class TestEverySeatHasLongPromptSamples:
    @pytest.mark.parametrize("tier,model", seats())
    def test_the_seat_answers_review_sized_prompts_in_time(self, tier, model):
        if (tier, model) in EXCEPTIONS:
            pytest.skip(f"tracked exception: {EXCEPTIONS[(tier, model)]['issue']}")
        problem = _gap_today(tier, model)
        assert problem is None, (
            f"{model} in `{tier}`: {problem}. Record first-stage results from "
            f"gates on a prompt near the tier's cap in {SAMPLES.name}, or add a "
            "dated exception that names its ticket."
        )

    @pytest.mark.parametrize("seat", sorted(EXCEPTIONS))
    def test_an_exception_is_still_needed(self, seat):
        assert seat in seats(), f"{seat} is no longer a seat; remove its exception"
        assert _gap_today(*seat) is not None, f"{seat} now meets the rule; remove its exception"

    @pytest.mark.parametrize("seat", sorted(EXCEPTIONS))
    def test_an_exception_names_a_ticket_and_a_date(self, seat):
        entry = EXCEPTIONS[seat]
        assert entry["issue"].startswith("#") and entry["issue"][1:].isdigit()
        assert len(entry["date"]) == 10 and entry["why"]


class TestTheSampleTable:
    def test_every_row_says_where_it_came_from(self):
        for s in load_samples():
            assert set(s) == {
                "tier",
                "model",
                "date",
                "prompt_chars",
                "effort",
                "outcome",
                "seconds",
                "source",
            }, s
            assert s["outcome"] in {"ok", "timeout", "empty", "truncated"}, s
            assert s["tier"] in TIERS and s["source"] and len(s["date"]) == 10, s

    def test_failures_are_kept(self):
        # The table is evidence. A file with only good rows has been cleaned.
        assert any(s["outcome"] != "ok" for s in load_samples())


class TestTheRule:
    """The checker itself, on the measurements that prompted it (2026-12-24)."""

    def _rows(self, tier, model, effort, chars, results):
        return [
            {
                "tier": tier,
                "model": model,
                "effort": effort,
                "prompt_chars": chars,
                "outcome": outcome,
                "seconds": seconds,
                "date": "2026-12-24",
            }
            for outcome, seconds in results
        ]

    def test_it_would_have_failed_glm_at_high(self):
        rows = self._rows(
            "high", "z-ai/glm-5.3", None, 46500, [("ok", 164.0), ("ok", 199.0), ("timeout", 240.0)]
        )
        problem = gap("high", "z-ai/glm-5.3", rows, limit=90.0, effort=None, cap=50000)
        assert problem and "3 of 3" in problem

    def test_it_would_have_failed_deepseek_at_balanced(self):
        rows = self._rows(
            "balanced",
            "deepseek/deepseek-v4.1-flash-1214",
            None,
            27100,
            [("ok", 87.0), ("ok", 91.0), ("ok", 124.0)],
        )
        problem = gap(
            "balanced",
            "deepseek/deepseek-v4.1-flash-1214",
            rows,
            limit=45.0,
            effort=None,
            cap=30000,
        )
        assert problem and "3 of 3" in problem

    def test_a_seat_with_no_samples_fails(self):
        assert "0 sample(s)" in gap("high", "v/new", [], limit=90.0, effort="medium", cap=50000)

    def test_short_prompts_do_not_count(self):
        rows = self._rows("high", "v/m", "medium", 2000, [("ok", 3.0)] * 5)
        assert "0 sample(s)" in gap("high", "v/m", rows, limit=90.0, effort="medium", cap=50000)

    def test_samples_at_another_effort_do_not_count(self):
        rows = self._rows("high", "v/m", None, 45000, [("ok", 30.0)] * 5)
        assert "0 sample(s)" in gap("high", "v/m", rows, limit=90.0, effort="medium", cap=50000)

    def test_one_slow_answer_among_good_ones_fails(self):
        rows = self._rows("high", "v/m", "medium", 45000, [("ok", 30.0)] * 4 + [("ok", 95.0)])
        assert "1 of 5" in gap("high", "v/m", rows, limit=90.0, effort="medium", cap=50000)

    def test_an_empty_answer_fails_even_when_fast(self):
        rows = self._rows("high", "v/m", "medium", 45000, [("ok", 30.0)] * 2 + [("empty", 9.0)])
        assert "1 of 3" in gap("high", "v/m", rows, limit=90.0, effort="medium", cap=50000)

    def test_a_seat_that_meets_it_passes(self):
        rows = self._rows("high", "v/m", "medium", 45000, [("ok", 30.0)] * 3)
        assert gap("high", "v/m", rows, limit=90.0, effort="medium", cap=50000) is None

    def test_the_tiers_send_what_the_samples_were_taken_at(self):
        assert (tier_effort("balanced"), tier_effort("high"), tier_effort("reasoning")) == (
            "low",
            "medium",
            None,
        )
