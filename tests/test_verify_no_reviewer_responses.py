"""A verify run in which no reviewer answered is not a review.

Seen on 2026-12-22 (core 1.1.0, tier high): stage 1 returned zero responses,
the pipeline carried on, the chairman judged the change alone, and the result
was a mechanical `pass` (and, on other runs, `fail`). A verdict needs at least
one reviewer; without one the run is `unclear` / `infra_failure`.
"""

import time
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.verification.gate_contract import derive_outcome
from llm_council.verification.reviewer_quorum import count_reviewer_responses

P = "llm_council.verification.pipeline."


class TestCounting:
    def test_counts_only_entries_with_text(self):
        results = [
            {"model": "a", "response": "looks fine"},
            {"model": "b", "response": ""},
            {"model": "c", "response": "   "},
            {"model": "d", "response": None},
            {"model": "e"},
            "not a dict",
        ]
        assert count_reviewer_responses(results) == 1

    def test_empty_and_none(self):
        assert count_reviewer_responses([]) == 0
        assert count_reviewer_responses(None) == 0


async def _run(stage1: List[Dict[str, Any]], built_verdict: str) -> Dict[str, Any]:
    from llm_council.tier_contract import create_tier_contract, get_tier_timeout
    from llm_council.verification.api import VerifyRequest, _run_verification_pipeline

    built = {
        "verdict": built_verdict,
        "confidence": 0.8,
        "rubric_scores": {},
        "blocking_issues": [],
        "findings": [],
        "diagnostics": {"verdict_source": "mechanical"},
        "rationale": "The chairman's own reading.",
    }
    with (
        patch(
            P + "stage1_collect_responses_with_status",
            new_callable=AsyncMock,
            return_value=(stage1, {}, {}),
        ),
        patch(P + "stage2_collect_rankings", new_callable=AsyncMock, return_value=([], {}, {})),
        patch(
            P + "stage3_synthesize_final",
            new_callable=AsyncMock,
            return_value=({"model": "m", "response": "s"}, {}, None),
        ),
        patch(P + "calculate_aggregate_rankings", return_value=[]),
        patch(P + "build_verification_result", return_value=built),
    ):
        return await _run_verification_pipeline(
            request=VerifyRequest(snapshot_id="abc1234", tier="quick"),
            store=MagicMock(),
            on_progress=None,
            verification_id="test-id",
            transcript_dir="/tmp/test",
            verification_query="test query",
            tier_contract=create_tier_contract("quick"),
            tier_timeout=get_tier_timeout("quick"),
            ctx=MagicMock(),
            partial_state={"completed_stages": []},
            deadline_at=time.monotonic() + 60,
        )


class TestThePipeline:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("built_verdict", ["pass", "fail"])
    async def test_no_reviewer_response_is_unclear_infra_failure(self, built_verdict):
        result = await _run([], built_verdict)
        assert result["verdict"] == "unclear"
        assert result["unclear_reason"] == "infra_failure"
        assert result["exit_code"] == 2
        assert result["input_metrics"]["reviewers_responded"] == 0
        assert "No reviewer" in result["rationale"]
        # The chairman's solo reading is kept, marked as such.
        assert "The chairman's own reading." in result["rationale"]

    @pytest.mark.asyncio
    async def test_blank_responses_do_not_count(self):
        result = await _run([{"model": "a", "response": "  "}], "pass")
        assert result["verdict"] == "unclear"
        assert result["input_metrics"]["reviewers_responded"] == 0

    @pytest.mark.asyncio
    async def test_the_gate_reports_it_as_not_run(self):
        result = await _run([], "pass")
        assert derive_outcome(result, None) == ("not_run", "infra_failure")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("built_verdict", ["pass", "fail"])
    async def test_a_run_with_a_reviewer_keeps_its_verdict_and_reports_the_count(
        self, built_verdict
    ):
        result = await _run(
            [{"model": "a", "response": "ok"}, {"model": "b", "response": "ok"}], built_verdict
        )
        assert result["verdict"] == built_verdict
        assert result["unclear_reason"] is None
        assert result["input_metrics"]["reviewers_responded"] == 2
        assert result["rationale"] == "The chairman's own reading."
