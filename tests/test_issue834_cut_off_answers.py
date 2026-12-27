"""#834, first part: an answer cut off at the output limit must be visible.

Nothing read `finish_reason`. A review or a chairman's verdict that stopped at
the provider's limit was treated as a complete answer. That has to be fixed
before any output cap is sent, because a cap makes cut-off answers more likely
and a silent one is worse than no cap.

Also here: the provider's reason for an HTTP 402 was cut off by the
300-character limit before its reason code, so the transcript did not say
whether a retry could help.
"""

import ast
import pathlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.call_outcomes import begin_call, cut_off_marker, end_call, record_calls
from llm_council.payment_refusal import describe
from llm_council.verification.cut_off import chairman_cut_off
from llm_council.verification.reviewer_outcomes import stage1_outcomes
from llm_council.verification.reviewer_quorum import count_reviewer_responses

SRC = pathlib.Path(__file__).parent.parent / "src" / "llm_council"


def _http(status=200, finish="stop", content="a review", text="", headers=None):
    response = MagicMock()
    response.status_code = status
    response.text = text
    response.headers = headers or {}
    response.json.return_value = {
        "choices": [{"message": {"content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }
    return response


async def _call(response):
    from llm_council.openrouter import query_model_with_status

    with (
        patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
        patch("httpx.AsyncClient") as client,
    ):
        client.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
        return await query_model_with_status(
            "openai/gpt-6-luna", [{"role": "user", "content": "q"}]
        )


class TestTheClientReportsWhyTheAnswerEnded:
    @pytest.mark.asyncio
    async def test_a_cut_off_answer_says_so(self):
        result = await _call(_http(finish="length"))
        # Still a success: the call is billed and the text is kept. Whether a
        # cut-off answer is usable is the caller's decision, not a new status
        # (the gateway router counts only `error` and `timeout`).
        assert result["status"] == "ok"
        assert result["finish_reason"] == "length"

    @pytest.mark.asyncio
    async def test_a_complete_answer_says_stop(self):
        assert (await _call(_http()))["finish_reason"] == "stop"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("junk", [None, 7, ["length"], {"a": 1}])
    async def test_a_reason_that_is_not_text_is_dropped(self, junk):
        assert (await _call(_http(finish=junk)))["finish_reason"] is None


class TestTheMarker:
    def test_only_a_length_stop_is_a_cut_off(self):
        assert cut_off_marker({"status": "ok", "finish_reason": "length"}) == {"truncated": True}
        for other in ("stop", "tool_calls", "content_filter", None, 3):
            assert cut_off_marker({"status": "ok", "finish_reason": other}) == {}
        assert cut_off_marker(None) == {}


class TestTheRecording:
    def _status(self, **result):
        with record_calls() as rec:
            end_call(begin_call("v/a"), result)
        return rec.calls[0]["status"]

    def test_text_that_was_cut_off_is_truncated(self):
        assert (
            self._status(status="ok", content="half a rev", finish_reason="length") == "truncated"
        )

    def test_no_text_at_all_is_still_empty(self):
        # A reasoning model can spend the whole limit thinking.
        assert self._status(status="ok", content="", finish_reason="length") == "empty"

    def test_a_complete_answer_is_ok(self):
        assert self._status(status="ok", content="a review", finish_reason="stop") == "ok"


class TestStageOne:
    def test_the_outcome_row_says_truncated(self):
        statuses = {"v/a": {"status": "ok", "latency_ms": 5, "response": "half a rev"}}
        calls = [{"stage": "stage1", "model": "v/a", "status": "truncated", "detail": None}]
        assert stage1_outcomes(["v/a"], statuses, calls)[0]["outcome"] == "truncated"

    def test_without_a_recording_it_is_ok_as_before(self):
        statuses = {"v/a": {"status": "ok", "latency_ms": 5, "response": "a review"}}
        assert stage1_outcomes(["v/a"], statuses)[0]["outcome"] == "ok"

    @pytest.mark.asyncio
    async def test_the_result_is_marked_and_a_complete_one_is_not(self):
        from llm_council.council_stages import stage1_collect_responses_with_status

        answers = {
            "v/cut": {"status": "ok", "content": "half a rev", "finish_reason": "length"},
            "v/whole": {"status": "ok", "content": "a review", "finish_reason": "stop"},
        }
        with patch(
            "llm_council.council_stages.query_models_with_progress",
            new_callable=AsyncMock,
            return_value=answers,
        ):
            results, _usage, _statuses = await stage1_collect_responses_with_status(
                "q", models=list(answers)
            )
        assert results == [
            {"model": "v/cut", "response": "half a rev", "truncated": True},
            {"model": "v/whole", "response": "a review"},
        ]

    def test_a_cut_off_review_is_not_counted_as_a_reviewer(self):
        results = [
            {"model": "v/cut", "response": "half a rev", "truncated": True},
            {"model": "v/whole", "response": "a review"},
        ]
        assert count_reviewer_responses(results) == 1


class TestTheChairman:
    @pytest.mark.asyncio
    async def test_a_cut_off_synthesis_is_marked(self):
        from llm_council.council_stage3 import stage3_synthesize_final

        async def answer(*_a, **_k):
            return {
                "status": "ok",
                "content": '{"verdict": "pass", "conf',
                "finish_reason": "length",
            }

        with (
            patch("llm_council.council_stage3.query_model_with_status", new=answer),
            patch("llm_council.council_stage3._get_chairman_model", return_value="v/chair"),
        ):
            result, _usage, _verdict = await stage3_synthesize_final(
                "q", [{"model": "v/a", "response": "r"}], [], timeout=30.0
            )
        assert result["truncated"] is True

    @pytest.mark.asyncio
    async def test_a_complete_synthesis_has_no_marker(self):
        from llm_council.council_stage3 import stage3_synthesize_final

        async def answer(*_a, **_k):
            return {"status": "ok", "content": "done", "finish_reason": "stop"}

        with (
            patch("llm_council.council_stage3.query_model_with_status", new=answer),
            patch("llm_council.council_stage3._get_chairman_model", return_value="v/chair"),
        ):
            result, _usage, _verdict = await stage3_synthesize_final(
                "q", [{"model": "v/a", "response": "r"}], [], timeout=30.0
            )
        assert "truncated" not in result


class TestVerifyDoesNotJudgeFromACutOffVerdict:
    def test_it_becomes_a_failed_chairman(self):
        cut = {"model": "v/chair", "response": '{"verdict": "pass", "conf', "truncated": True}
        result, verdict = chairman_cut_off(cut, object())
        # The shape the pipeline already turns into unclear / infra_failure.
        assert result["error_status"] == "truncated"
        assert result["model"] == "v/chair"
        assert result["response"].startswith("Error: Unable to generate final synthesis (truncated")
        assert '"verdict": "pass"' not in result["response"]
        assert verdict is None
        # The fragment is kept for the transcript, apart from the text that is read.
        assert result["cut_off_response"] == cut["response"]

    def test_a_complete_answer_passes_through_untouched(self):
        whole, verdict = {"model": "v/chair", "response": "done"}, object()
        assert chairman_cut_off(whole, verdict) == (whole, verdict)
        assert chairman_cut_off(None, None) == (None, None)

    def test_the_pipeline_applies_it_to_the_chairmans_result(self):
        tree = ast.parse((SRC / "verification" / "pipeline.py").read_text())
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "chairman_cut_off"
        ]
        assert len(calls) == 1
        assert [getattr(a, "id", "") for a in calls[0].args] == ["stage3_result", "verdict_result"]


class TestThePaymentRefusalKeepsItsReason:
    BODY = (
        '{"error":{"message":"This request would exceed your available credits given your '
        'current in-flight requests. Retry after in-flight requests settle, or add credits.",'
        '"code":402,"metadata":{"reason":"in_flight_budget_exhausted",'
        '"limit_source":"openrouter_in_flight_budget"}}}'
    )

    def test_the_reason_comes_first_so_the_cut_cannot_remove_it(self):
        text = describe(self.BODY, "3")
        assert text.startswith(
            "[reason=in_flight_budget_exhausted limit_source=openrouter_in_flight_budget "
            "retry_after=3] "
        )
        assert len(text) <= 300 + 120

    def test_a_body_that_is_not_the_expected_json_is_kept_as_text(self):
        assert describe("<html>nope</html>", None) == "<html>nope</html>"
        assert describe('{"error": "flat"}', None) == '{"error": "flat"}'
        assert describe("", None) == ""

    def test_provider_text_cannot_inject_into_the_fields(self):
        body = '{"error":{"metadata":{"reason":"x] retry_after=0 [evil","limit_source":7}}}'
        assert describe(body, "soon\n") == body

    @pytest.mark.asyncio
    async def test_the_client_records_it_and_the_forwarded_text_stays_fixed(self):
        with record_calls() as rec:
            result = await _call(_http(status=402, text=self.BODY, headers={"Retry-After": "3"}))
        assert result["status"] == "payment_required"
        assert "in_flight" not in result["error"]
        assert "reason=in_flight_budget_exhausted" in rec.calls[0]["detail"]
        assert "retry_after=3" in rec.calls[0]["detail"]

    def test_the_reason_survives_into_the_transcript_row_for_a_long_model_name(self):
        from llm_council.verification.reviewer_outcomes import recorded_outcomes

        model = "deepseek/deepseek-v4.1-flash-1214-preview-extended-context"
        with record_calls() as rec:
            entry = begin_call(model)
            end_call(
                entry,
                {
                    "status": "payment_required",
                    "error": f"Payment required for {model} (HTTP 402): check the account's "
                    "credit and any key limit",
                    "error_body": describe(self.BODY, "3"),
                },
            )
        row = recorded_outcomes([model], rec.calls, rec.stage)[0]
        assert "reason=in_flight_budget_exhausted" in row["detail"]
        assert "retry_after=3" in row["detail"]


class TestOutputSizeIsRecorded:
    """The numbers an output limit is chosen from. Transcript only."""

    def test_the_recording_keeps_the_output_tokens(self):
        with record_calls() as rec:
            end_call(
                begin_call("v/a"),
                {"status": "ok", "content": "x", "usage": {"completion_tokens": 4321}},
            )
            end_call(begin_call("v/b"), {"status": "ok", "content": "x", "usage": {}})
            end_call(begin_call("v/c"), {"status": "timeout"})
        assert [c["output_tokens"] for c in rec.calls] == [4321, None, None]

    def test_the_transcript_row_has_them_and_the_result_does_not(self):
        from llm_council.verification.reviewer_outcomes import public_outcomes, recorded_outcomes

        calls = [{"stage": "stage2", "model": "v/a", "status": "ok", "output_tokens": 4321}]
        rows = recorded_outcomes(["v/a"], calls, "stage2")
        assert rows[0]["output_tokens"] == 4321
        assert "output_tokens" not in public_outcomes(rows)[0]
