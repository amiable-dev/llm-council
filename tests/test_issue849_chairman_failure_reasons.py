"""#849 and #834: two chairman failures the result did not tell apart.

#849: stage 3 recorded a verdict that would not parse on a local dict and
returned a different one, so `diagnostics.verdict_parse` never said `error`.

#834: a chairman cut off at the output limit was `unclear` / `infra_failure`.
A consumer that retries infrastructure failures is cut off again at the same
limit, so the case has its own reason: `output_truncated`.
"""

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.verdict import VerdictType
from llm_council.verification.cut_off import chairman_cut_off
from llm_council.verification.escalation import retry_hint
from llm_council.verification.gate_contract import derive_outcome
from llm_council.verification.verdict_extractor import (
    build_verification_result,
    derive_unclear_reason,
)

STAGE1 = [{"model": "v/a", "response": "a review"}]


async def _synthesise(content, verdict_type):
    from llm_council.council_stage3 import stage3_synthesize_final

    async def answer(*_a, **_k):
        return {"status": "ok", "content": content, "finish_reason": "stop"}

    with (
        patch("llm_council.council_stage3.query_model_with_status", new=answer),
        patch("llm_council.council_stage3._get_chairman_model", return_value="v/chair"),
    ):
        return await stage3_synthesize_final(
            "q", STAGE1, [], timeout=30.0, verdict_type=verdict_type
        )


class TestTheParseErrorReachesTheCaller:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("verdict_type", [VerdictType.BINARY, VerdictType.TIE_BREAKER])
    async def test_a_verdict_that_does_not_parse_is_on_the_returned_result(self, verdict_type):
        result, _usage, verdict = await _synthesise("I approve of this change.", verdict_type)
        assert verdict is None
        assert result["verdict_parse_error"].startswith("ValueError")
        assert result["response"] == "I approve of this change."

    @pytest.mark.asyncio
    async def test_a_verdict_that_parses_adds_nothing(self):
        content = '```json\n{"verdict": "approved", "confidence": 0.9, "rationale": "fine"}\n```'
        result, _usage, verdict = await _synthesise(content, VerdictType.BINARY)
        assert verdict is not None
        assert "verdict_parse_error" not in result

    @pytest.mark.asyncio
    async def test_a_synthesis_run_adds_nothing(self):
        result, _usage, _verdict = await _synthesise("prose", VerdictType.SYNTHESIS)
        assert "verdict_parse_error" not in result

    @pytest.mark.asyncio
    async def test_the_result_then_says_error(self):
        stage3, _usage, verdict = await _synthesise("I approve of this change.", VerdictType.BINARY)
        result = build_verification_result(
            STAGE1, [], stage3, confidence_threshold=0.7, verdict_result=verdict
        )
        assert result["diagnostics"]["verdict_parse"] == "error"
        assert result["diagnostics"]["verdict_parse_error"].startswith("ValueError")


class TestACutOffChairmanHasItsOwnReason:
    CUT = {"model": "v/chair", "response": '{"verdict": "pass", "conf', "truncated": True}

    def test_the_reason(self):
        stage3, _ = chairman_cut_off(self.CUT, None)
        assert derive_unclear_reason("unclear", stage3) == "output_truncated"

    def test_any_other_chairman_error_is_still_an_infrastructure_failure(self):
        for status in ("timeout", "payment_required", "error", "rate_limited", "something_new"):
            assert derive_unclear_reason("unclear", {"error_status": status}) == "infra_failure"

    def test_a_deadline_still_comes_first(self):
        stage3, _ = chairman_cut_off(self.CUT, None)
        assert derive_unclear_reason("unclear", stage3, timeout_fired=True) == "timeout"

    def test_the_whole_result(self):
        stage3, verdict = chairman_cut_off(self.CUT, None)
        result = build_verification_result(
            STAGE1, [], stage3, confidence_threshold=0.7, verdict_result=verdict
        )
        # The pipeline attaches the reason with exactly this call.
        reason = derive_unclear_reason(
            result["verdict"], stage3, diagnostics=result.get("diagnostics")
        )
        assert (result["verdict"], reason) == ("unclear", "output_truncated")

    def test_the_gate_does_not_count_it_as_reviewed(self):
        outcome = derive_outcome({"verdict": "unclear", "unclear_reason": "output_truncated"})
        assert outcome[0] == "not_run"

    def test_no_advice_to_move_up_a_tier(self):
        # A higher tier has the same limit. The answer is a larger limit.
        assert (
            retry_hint(
                "balanced",
                unclear_reason="output_truncated",
                completed_stages=["stage1", "stage2"],
                stage3_error_status="truncated",
            )
            is None
        )

    def test_the_human_readable_line_says_what_to_do(self):
        from llm_council.verification.formatting import format_verification_result

        text = format_verification_result(
            {"verdict": "unclear", "unclear_reason": "output_truncated", "confidence": 0.0}
        )
        assert "output_truncated" in text and "output limit" in text


class TestThroughTheWholePipeline:
    """The reason on a finished result, with only the three model stages faked."""

    async def _run(self, synthesis):
        from llm_council.tier_contract import create_tier_contract, get_tier_timeout
        from llm_council.verification.api import VerifyRequest, _run_verification_pipeline

        P = "llm_council.verification.pipeline."
        stage1 = [{"model": "v/a", "response": "a review"}]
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
                return_value=(synthesis, {}, None),
            ),
            patch(P + "calculate_aggregate_rankings", return_value=[]),
        ):
            return await _run_verification_pipeline(
                request=VerifyRequest(snapshot_id="abc1234", tier="balanced"),
                store=MagicMock(),
                on_progress=None,
                verification_id="test-id",
                transcript_dir="/tmp/test",
                verification_query="test query",
                tier_contract=create_tier_contract("balanced"),
                tier_timeout=get_tier_timeout("balanced"),
                ctx=MagicMock(),
                partial_state={"completed_stages": []},
                deadline_at=time.monotonic() + 60,
            )

    @pytest.mark.asyncio
    async def test_a_cut_off_chairman(self):
        jsonschema = pytest.importorskip("jsonschema")
        from llm_council.verification.gate_contract import (
            exit_code_for,
            gate_document,
            load_schema,
        )

        cut = {"model": "v/chair", "response": '{"verdict": "pass", "conf', "truncated": True}
        result = await self._run(cut)
        assert result["verdict"] == "unclear"
        assert result["unclear_reason"] == "output_truncated"
        assert result.get("retry_hint") is None
        assert result["exit_code"] == 2

        doc = gate_document(
            result,
            snapshot="abc1234",
            tier="balanced",
            file_paths=None,
            exit_code=exit_code_for(result),
        )
        jsonschema.validate(doc, load_schema())
        assert (doc["gate"]["outcome"], doc["gate"]["outcome_reason"]) == (
            "not_run",
            "output_truncated",
        )

    @pytest.mark.asyncio
    async def test_a_chairman_that_errored_is_still_an_infrastructure_failure(self):
        failed = {"model": "v/chair", "response": "Error: boom", "error_status": "error"}
        result = await self._run(failed)
        assert (result["verdict"], result["unclear_reason"]) == ("unclear", "infra_failure")
