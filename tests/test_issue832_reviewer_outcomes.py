"""Each reviewer's outcome is recorded, by model, for every stage (#832), and a
provider refusal for payment is its own status with its reason kept (#828).

Before: `stage1.json` listed only the answers that arrived, stage 2 reduced
every failure to None, and an HTTP 402 surfaced as a bare status line. A run
with one reviewer out of four could not say whether the other three timed out,
were refused, or errored.
"""

import asyncio
import dataclasses
import time
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.call_outcomes import begin_call, end_call, mark_stage, record_calls
from llm_council.verification.reviewer_outcomes import (
    DETAIL_MAX_CHARS,
    public_outcomes,
    recorded_outcomes,
    stage1_outcomes,
)

P = "llm_council.verification.pipeline."


class TestPaymentRequiredIsItsOwnStatus:
    @pytest.mark.asyncio
    async def test_402_keeps_a_bounded_excerpt_of_the_body(self):
        from llm_council.openrouter import STATUS_PAYMENT_REQUIRED, query_model_with_status

        body = '{"error":{"message":"This request requires more credits","code":402}}'
        response = MagicMock()
        response.status_code = 402
        response.text = body + "x" * 5000
        with (
            patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
            patch("httpx.AsyncClient") as client,
        ):
            client.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
            result = await query_model_with_status(
                "vendor/model", [{"role": "user", "content": "q"}]
            )
        assert result["status"] == STATUS_PAYMENT_REQUIRED == "payment_required"
        # The provider's words are kept, bounded, apart from `error`...
        assert "requires more credits" in result["error_body"]
        assert len(result["error_body"]) <= 300
        # ...because `error` is forwarded to results, HTTP responses and CI
        # artifacts, and the body describes the caller's account.
        assert "requires more credits" not in result["error"]
        assert "402" in result["error"] and "credit" in result["error"]
        assert result["latency_ms"] >= 0

    def test_the_recording_joins_the_body_to_the_detail(self):
        with record_calls() as rec:
            end_call(
                begin_call("v/a"),
                {"status": "payment_required", "error": "Payment required", "error_body": "BODY"},
            )
        assert rec.calls[0]["detail"] == "Payment required: BODY"

    @pytest.mark.asyncio
    async def test_a_refused_call_is_still_no_answer_to_the_simple_wrapper(self):
        from llm_council.openrouter import query_model

        response = MagicMock()
        response.status_code = 402
        response.text = "no credit"
        with (
            patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
            patch("httpx.AsyncClient") as client,
        ):
            client.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
            assert await query_model("vendor/model", [{"role": "user", "content": "q"}]) is None


class TestTheRecorder:
    def test_nothing_is_recorded_outside_a_recording(self):
        assert begin_call("m") is None
        end_call(None, {"status": "ok"})  # must not raise
        mark_stage("stage1")  # must not raise

    def test_calls_are_recorded_with_their_stage(self):
        with record_calls() as rec:
            mark_stage("stage2")
            entry = begin_call("vendor/a")
            end_call(
                entry, {"status": "timeout", "latency_ms": 90000, "error": "Timeout after 90s"}
            )
        assert rec.calls == [
            {
                "stage": "stage2",
                "model": "vendor/a",
                "status": "timeout",
                "latency_ms": 90000,
                "detail": "Timeout after 90s",
                "output_tokens": None,  # #834: nothing came back to count
            }
        ]

    def test_an_empty_completion_is_recorded_as_empty(self):
        with record_calls() as rec:
            end_call(begin_call("v/a"), {"status": "ok", "content": "", "latency_ms": 5})
            end_call(begin_call("v/b"), {"status": "ok", "content": "text", "latency_ms": 5})
        assert [c["status"] for c in rec.calls] == ["empty", "ok"]

    def test_the_recording_ends_with_the_block(self):
        with record_calls():
            pass
        assert begin_call("m") is None

    @pytest.mark.asyncio
    async def test_every_real_call_is_recorded_including_a_cancelled_one(self):
        from llm_council.openrouter import query_model, query_model_with_status

        async def impl(model, *a, **k):
            if model == "vendor/slow":
                await asyncio.sleep(30)
            return {
                "status": "ok" if model == "vendor/ok" else "rate_limited",
                "latency_ms": 12,
                "content": "x",
            }

        with patch("llm_council.openrouter._query_model_with_status", side_effect=impl):
            with record_calls() as rec:
                mark_stage("stage2")
                await query_model_with_status("vendor/ok", [])
                assert await query_model("vendor/limited", []) is None
                slow = asyncio.ensure_future(query_model("vendor/slow", []))
                await asyncio.sleep(0.01)
                slow.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await slow
        got = {c["model"]: (c["stage"], c["status"]) for c in rec.calls}
        assert got == {
            "vendor/ok": ("stage2", "ok"),
            "vendor/limited": ("stage2", "rate_limited"),
            "vendor/slow": ("stage2", "cancelled"),
        }


class TestStage1Outcomes:
    def test_every_asked_model_gets_a_row_with_its_cause(self):
        statuses = {
            "v/a": {"status": "ok", "latency_ms": 4200, "response": "the whole answer"},
            "v/b": {"status": "timeout", "latency_ms": 90000, "error": "Timeout after 90s"},
            "v/c": {
                "status": "payment_required",
                "latency_ms": 180,
                "error": "Payment required: " + "z" * 2000,
            },
            "v/d": {"status": "error", "latency_ms": 0, "error": "IndexError"},
        }
        rows = stage1_outcomes(["v/a", "v/b", "v/c", "v/d", "v/e"], statuses)
        assert [(r["model"], r["outcome"]) for r in rows] == [
            ("v/a", "ok"),
            ("v/b", "timeout"),
            ("v/c", "payment_required"),
            ("v/d", "error"),
            ("v/e", "unknown"),
        ]
        by = {r["model"]: r for r in rows}
        assert by["v/a"]["latency_ms"] == 4200
        # Null is not zero: an unmeasured latency is not a fast one.
        assert by["v/d"]["latency_ms"] is None and by["v/e"]["latency_ms"] is None
        assert len(by["v/c"]["detail"]) <= DETAIL_MAX_CHARS
        assert by["v/a"]["detail"] is None
        assert "the whole answer" not in repr(rows)

    def test_the_recording_supplies_the_fuller_reason(self):
        statuses = {"v/a": {"status": "payment_required", "error": "Payment required (HTTP 402)"}}
        calls = [
            {
                "stage": "stage1",
                "model": "v/a",
                "status": "payment_required",
                "detail": "Payment required (HTTP 402): BODY",
            }
        ]
        assert stage1_outcomes(["v/a"], statuses, calls)[0]["detail"].endswith("BODY")

    def test_an_unrecognised_status_is_reported_as_error_not_invented(self):
        rows = stage1_outcomes(["v/a"], {"v/a": {"status": "weird-new-thing"}})
        assert rows[0]["outcome"] == "error"

    def test_a_successful_call_with_no_text_is_empty_not_ok(self):
        # The client reports an empty completion as a success so that a billed
        # call keeps its usage. Counting it as an answer would let the `ok`
        # rows exceed `reviewers_responded` (#823).
        rows = stage1_outcomes(
            ["v/a", "v/b"],
            {"v/a": {"status": "ok", "response": "  "}, "v/b": {"status": "ok", "response": "x"}},
        )
        assert [r["outcome"] for r in rows] == ["empty", "ok"]

    def test_a_status_that_is_not_a_string_is_an_error_not_a_crash(self):
        rows = stage1_outcomes(
            ["v/a", "v/b"], {"v/a": {"status": ["ok"]}, "v/b": {"status": {"x": 1}}}
        )
        assert [r["outcome"] for r in rows] == ["error", "error"]

    def test_control_characters_do_not_reach_the_transcript(self):
        rows = stage1_outcomes(
            ["v/a"], {"v/a": {"status": "error", "error": "bad\x1b[2J\r\nFAKE LINE\x00"}}
        )
        assert rows[0]["detail"] == "bad [2J  FAKE LINE "

    def test_garbage_in_does_not_raise(self):
        assert stage1_outcomes(None, None) == []
        assert stage1_outcomes(["v/a"], {"v/a": None})[0]["outcome"] == "unknown"


class TestRecordedOutcomes:
    def _calls(self):
        return [
            {"stage": "stage1", "model": "v/a", "status": "ok", "latency_ms": 1, "detail": None},
            {"stage": "stage2", "model": "v/a", "status": "ok", "latency_ms": 5100, "detail": None},
            {
                "stage": "stage2",
                "model": "v/b",
                "status": "timeout",
                "latency_ms": 90000,
                "detail": "Timeout after 90s",
            },
            {
                "stage": "stage2",
                "model": "v/c",
                "status": "cancelled",
                "latency_ms": None,
                "detail": None,
            },
        ]

    def test_stage_2_says_why_a_reviewer_is_missing(self):
        rows = recorded_outcomes(
            ["v/a", "v/b", "v/c", "v/d"], self._calls(), "stage2", answered={"v/a"}
        )
        assert [(r["model"], r["outcome"]) for r in rows] == [
            ("v/a", "ok"),
            ("v/b", "timeout"),
            # Stopped early (early consensus) or never started (reviewer cap):
            # neither is a failure, and a quorum must not count them as one.
            ("v/c", "cancelled"),
            ("v/d", "not_asked"),
        ]

    def test_without_a_recording_only_what_is_known_is_claimed(self):
        rows = recorded_outcomes(["v/a", "v/b"], [], "stage2", answered={"v/a"})
        assert [(r["model"], r["outcome"]) for r in rows] == [("v/a", "ok"), ("v/b", "unknown")]

    def test_a_failed_chairman_is_not_reported_as_ok(self):
        from llm_council.verification.reviewer_outcomes import failed_models, result_models

        failed = [{"model": "v/chair", "response": "Error: ...", "error_status": "timeout"}]
        rows = recorded_outcomes(
            ["v/chair"], [], "stage3", result_models(failed), failed_models(failed)
        )
        assert rows[0]["outcome"] == "error"

    def test_the_report_for_the_result_tolerates_a_run_that_recorded_nothing(self):
        from llm_council.verification.reviewer_outcomes import public_report

        assert public_report(None) == {}
        assert public_report(
            {"stage1": [{"model": "m", "outcome": "ok", "latency_ms": 1, "detail": "x"}]}
        ) == {"stage1": [{"model": "m", "outcome": "ok", "latency_ms": 1}]}

    def test_the_public_form_has_no_free_text(self):
        rows = recorded_outcomes(["v/a", "v/b"], self._calls(), "stage2", answered={"v/a"})
        public = public_outcomes(rows)
        assert all(set(r) == {"model", "outcome", "latency_ms"} for r in public)
        assert "Timeout after" not in repr(public)


async def _run(
    statuses: Dict[str, Any], stage1: List[Dict[str, Any]], store: MagicMock
) -> Dict[str, Any]:
    from llm_council.tier_contract import create_tier_contract, get_tier_timeout
    from llm_council.verification.api import VerifyRequest, _run_verification_pipeline

    built = {
        "verdict": "pass",
        "confidence": 0.8,
        "rubric_scores": {},
        "blocking_issues": [],
        "findings": [],
        "diagnostics": {"verdict_source": "mechanical"},
        "rationale": "fine",
    }
    # A copy: the contract's list is the shared default pool.
    contract = dataclasses.replace(
        create_tier_contract("quick"), allowed_models=["v/a", "v/b", "v/c"]
    )
    with (
        patch(
            P + "stage1_collect_responses_with_status",
            new_callable=AsyncMock,
            return_value=(stage1, {}, statuses),
        ),
        patch(
            P + "stage2_collect_rankings",
            new_callable=AsyncMock,
            return_value=([{"model": "v/a", "ranking": "x", "parsed_ranking": {}}], {}, {}),
        ),
        patch(
            P + "stage3_synthesize_final",
            new_callable=AsyncMock,
            return_value=({"model": "v/chair", "response": "s"}, {}, None),
        ),
        patch(P + "calculate_aggregate_rankings", return_value=[]),
        patch(P + "build_verification_result", return_value=built),
    ):
        return await _run_verification_pipeline(
            request=VerifyRequest(snapshot_id="abc1234", tier="quick"),
            store=store,
            on_progress=None,
            verification_id="test-id",
            transcript_dir="/tmp/test",
            verification_query="test query",
            tier_contract=contract,
            tier_timeout=get_tier_timeout("quick"),
            ctx=MagicMock(),
            partial_state={"completed_stages": []},
            deadline_at=time.monotonic() + 60,
        )


class TestThePipeline:
    STATUSES = {
        "v/a": {"status": "ok", "latency_ms": 3000, "response": "SECRET-ANSWER"},
        "v/b": {"status": "timeout", "latency_ms": 20000, "error": "Timeout after 20s"},
        "v/c": {
            "status": "payment_required",
            "latency_ms": 150,
            "error": "Payment required: BODY-TEXT",
        },
    }

    @pytest.mark.asyncio
    async def test_the_result_names_each_reviewer_and_its_outcome(self):
        result = await _run(
            self.STATUSES, [{"model": "v/a", "response": "SECRET-ANSWER"}], MagicMock()
        )
        outcomes = result["input_metrics"]["reviewer_outcomes"]
        assert outcomes["stage1"] == [
            {"model": "v/a", "outcome": "ok", "latency_ms": 3000},
            {"model": "v/b", "outcome": "timeout", "latency_ms": 20000},
            {"model": "v/c", "outcome": "payment_required", "latency_ms": 150},
        ]
        assert [r["model"] for r in outcomes["stage2"]] == ["v/a", "v/b", "v/c"]
        assert outcomes["stage2"][0]["outcome"] == "ok"
        # The result is uploaded as a CI artifact: classes only, no free text.
        assert "BODY-TEXT" not in repr(outcomes) and "SECRET-ANSWER" not in repr(outcomes)
        # Nothing else about the run changes.
        assert result["verdict"] == "pass" and result["exit_code"] == 0
        assert result["input_metrics"]["reviewers_responded"] == 1

    @pytest.mark.asyncio
    async def test_the_transcript_keeps_the_reason(self):
        store = MagicMock()
        await _run(self.STATUSES, [{"model": "v/a", "response": "SECRET-ANSWER"}], store)
        written = {c.args[1]: c.args[2] for c in store.write_stage.call_args_list}
        stage1 = {r["model"]: r for r in written["stage1"]["outcomes"]}
        assert stage1["v/c"]["outcome"] == "payment_required"
        assert "BODY-TEXT" in stage1["v/c"]["detail"]
        assert "outcomes" in written["stage2"]
        assert "outcomes" in written["stage3"]


class TestAChairmanRefusedForPayment:
    """The 402 body describes the caller's account. The synthesis text becomes
    the result's rationale, which travels (HTTP response, CI artifact)."""

    @pytest.mark.asyncio
    async def test_the_body_never_reaches_the_synthesis_result(self):
        from llm_council.council_stage3 import stage3_synthesize_final
        from llm_council.openrouter import query_model_with_status

        response = MagicMock()
        response.status_code = 402
        response.text = "ACCOUNT-BALANCE-TEXT"
        with (
            patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
            patch("httpx.AsyncClient") as client,
            patch(
                "llm_council.council_stage3.query_model_with_status", new=query_model_with_status
            ),
            patch("llm_council.council_stage3._get_chairman_model", return_value="v/chair"),
            record_calls() as rec,
        ):
            client.return_value.__aenter__.return_value.post = AsyncMock(return_value=response)
            mark_stage("stage3")
            result, _usage, _verdict = await stage3_synthesize_final(
                "q", [{"model": "v/a", "response": "r"}], [], timeout=30.0
            )
        assert result["error_status"] == "payment_required"
        assert "ACCOUNT-BALANCE-TEXT" not in repr(result)
        assert "HTTP 402" in result["response"]
        # The transcript's source still has it.
        assert "ACCOUNT-BALANCE-TEXT" in rec.calls[-1]["detail"]


class TestARunCutShortByTheDeadline:
    """The partial result is returned and uploaded like any other, and it is
    built on a different path from the normal one."""

    @pytest.mark.asyncio
    async def test_it_reports_the_finished_stage_without_any_provider_text(self):
        from llm_council.verification.api import VerifyRequest, run_verification

        from llm_council.tier_contract import create_tier_contract

        first, second = create_tier_contract("quick").allowed_models[:2]
        statuses = {
            first: {"status": "ok", "latency_ms": 900, "response": "REVIEW-TEXT"},
            second: {
                "status": "payment_required",
                "latency_ms": 120,
                "error": "DISTINCT-PROVIDER-TEXT",
            },
        }
        ctx = MagicMock()
        ctx.context_id = "test-ctx"
        store = MagicMock()
        store.create_verification_directory.return_value = "/tmp/test"
        with (
            patch(
                P + "stage1_collect_responses_with_status",
                new_callable=AsyncMock,
                return_value=([{"model": "v/a", "response": "REVIEW-TEXT"}], {}, statuses),
            ),
            # The overall deadline fires while peer review is running.
            patch(
                P + "stage2_collect_rankings",
                new_callable=AsyncMock,
                side_effect=asyncio.TimeoutError(),
            ),
            patch("llm_council.verification.api.VerificationContextManager") as manager,
            patch(
                "llm_council.verification.api._build_verification_prompt",
                new_callable=AsyncMock,
                return_value=(
                    "test prompt",
                    {"kept": [], "warnings": [], "chars_rendered": 0, "chars_submitted": 0},
                ),
            ),
        ):
            manager.return_value.__enter__ = MagicMock(return_value=ctx)
            manager.return_value.__exit__ = MagicMock(return_value=False)
            result = await run_verification(
                VerifyRequest(snapshot_id="abc1234", tier="quick"), store
            )

        assert result["timeout_fired"] is True and result["verdict"] == "unclear"
        stage1 = {r["model"]: r for r in result["input_metrics"]["reviewer_outcomes"]["stage1"]}
        assert stage1[first]["outcome"] == "ok"
        assert stage1[second] == {"model": second, "outcome": "payment_required", "latency_ms": 120}
        assert "stage2" not in result["input_metrics"]["reviewer_outcomes"]
        assert "DISTINCT-PROVIDER-TEXT" not in repr(result)
