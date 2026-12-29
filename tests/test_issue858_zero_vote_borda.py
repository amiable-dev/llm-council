"""#858: one peer reviewer left a response with no votes, and verify crashed.

Seen 2026-12-29 at the high tier: two reviewers answered stage 1, and only one
of those two answered stage 2. A reviewer's vote for its own response is
excluded, so that response had no votes and its `borda_score` was `None`.
Stage 3 read it as `r.get("borda_score", 0.0)`; the default does not fire for a
stored None, and `max()` over `[1.0, None]` raised
"'>' not supported between instances of 'NoneType' and 'float'". The MCP tool
returned that text as an unexpected error, with no verdict.

Also here: a chairman verdict whose `confidence` is null raised `TypeError`
from `float(None)`, which stage 3 did not catch either.
"""

import pathlib
import re
from unittest.mock import patch

import pytest

from llm_council.council_rankings import (
    borda_score_text,
    borda_scores_of,
    calculate_aggregate_rankings,
)
from llm_council.verdict import (
    VerdictType,
    calculate_borda_spread,
    detect_deadlock,
    parse_binary_verdict,
    parse_tie_breaker_verdict,
)

SRC = pathlib.Path(__file__).parent.parent / "src" / "llm_council"

LABELS = {
    "Response A": {"model": "v/self", "display_index": 0},
    "Response B": {"model": "v/other", "display_index": 1},
}
#: The only peer review that arrived, written by the author of Response A.
ONE_REVIEW = [
    {
        "model": "v/self",
        "ranking": "…",
        "parsed_ranking": {
            "ranking": ["Response B", "Response A"],
            "scores": {"Response B": 9, "Response A": 7},
        },
    }
]


def _aggregate():
    return calculate_aggregate_rankings(ONE_REVIEW, LABELS)


class TestTheScores:
    def test_the_shape_that_crashed(self):
        by_model = {r["model"]: r for r in _aggregate()}
        assert by_model["v/self"]["vote_count"] == 0
        assert by_model["v/self"]["borda_score"] is None

    def test_a_response_with_no_votes_has_no_score_to_compare(self):
        assert borda_scores_of(_aggregate()) == {"v/other": 1.0}

    @pytest.mark.parametrize("junk", [None, "high", float("nan"), float("inf"), True, [1]])
    def test_anything_that_is_not_a_finite_number_is_left_out(self, junk):
        rows = [{"model": "a", "borda_score": 0.5}, {"model": "b", "borda_score": junk}]
        assert borda_scores_of(rows) == {"a": 0.5}

    def test_for_display_a_missing_score_reads_n_a_not_none(self):
        by_model = {r["model"]: r for r in _aggregate()}
        assert borda_score_text(by_model["v/self"]) == "N/A"
        assert borda_score_text(by_model["v/other"]) == "1.0"
        assert borda_score_text({}) == "N/A" and borda_score_text(None) == "N/A"

    def test_malformed_input_gives_nothing(self):
        assert borda_scores_of(None) == {}
        assert borda_scores_of(["x", {"borda_score": 1.0}, {"model": "a"}]) == {}

    def test_the_spread_and_the_deadlock_check_take_what_is_left(self):
        scores = borda_scores_of(_aggregate())
        assert calculate_borda_spread(scores) == 0.0
        assert detect_deadlock(list(scores.values()), threshold=0.1) in (True, False)


VERDICT = '```json\n{"verdict": "rejected", "confidence": 0.8, "rationale": "x"}\n```'


async def _stage3(content, verdict_type):
    from llm_council.council_stage3 import stage3_synthesize_final

    async def answer(*_a, **_k):
        return {"status": "ok", "content": content, "finish_reason": "stop"}

    with (
        patch("llm_council.council_stage3.query_model_with_status", new=answer),
        patch("llm_council.council_stage3._get_chairman_model", return_value="v/chair"),
    ):
        return await stage3_synthesize_final(
            "q",
            [{"model": "v/self", "response": "a"}, {"model": "v/other", "response": "b"}],
            ONE_REVIEW,
            aggregate_rankings=_aggregate(),
            verdict_type=verdict_type,
            timeout=30.0,
        )


class TestTheChairmanStage:
    @pytest.mark.asyncio
    async def test_a_binary_verdict_survives_a_response_with_no_votes(self):
        _result, _usage, verdict = await _stage3(VERDICT, VerdictType.BINARY)
        assert verdict is not None and verdict.verdict == "rejected"
        assert verdict.borda_spread == 0.0

    @pytest.mark.asyncio
    async def test_so_does_a_tie_breaker(self):
        content = '```json\n{"verdict": "approved", "confidence": 0.6, "rationale": "x"}\n```'
        _result, _usage, verdict = await _stage3(content, VerdictType.TIE_BREAKER)
        assert verdict is not None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("verdict_type", [VerdictType.BINARY, VerdictType.TIE_BREAKER])
    async def test_a_null_confidence_is_a_parse_error_not_a_crash(self, verdict_type):
        content = '```json\n{"verdict": "approved", "confidence": null, "rationale": "x"}\n```'
        result, _usage, verdict = await _stage3(content, verdict_type)
        assert verdict is None
        assert result["verdict_parse_error"].startswith("ValueError")


class TestTheParsers:
    @pytest.mark.parametrize("bad", ["null", '"high"', "[0.9]", "{}", "true"])
    def test_binary_rejects_a_confidence_that_is_not_a_number(self, bad):
        text = f'{{"verdict": "approved", "confidence": {bad}, "rationale": "x"}}'
        with pytest.raises(ValueError, match="confidence"):
            parse_binary_verdict(text)

    @pytest.mark.parametrize("bad", ["null", '"high"', "[0.9]"])
    def test_tie_breaker_rejects_it_too(self, bad):
        text = f'{{"verdict": "approved", "confidence": {bad}, "rationale": "x"}}'
        with pytest.raises(ValueError, match="confidence"):
            parse_tie_breaker_verdict(text)

    def test_a_number_written_as_a_string_is_still_read(self):
        text = '{"verdict": "approved", "confidence": "0.9", "rationale": "x"}'
        assert parse_binary_verdict(text).confidence == 0.9


class TestNoCallSiteReadsTheScoreWithADefault:
    def test_the_default_form_is_gone(self):
        # `.get("borda_score", 0.0)` returns a stored None. Use borda_scores_of.
        pattern = re.compile(r"""\.get\(\s*["']borda_score["']\s*,""")
        offenders = [
            f"{p.relative_to(SRC)}:{n}"
            for p in SRC.rglob("*.py")
            for n, line in enumerate(p.read_text().splitlines(), 1)
            if pattern.search(line) and "``" not in line
        ]
        assert not offenders, offenders
