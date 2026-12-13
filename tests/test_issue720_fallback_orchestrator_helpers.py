"""#720: the jobs lifted out of `run_council_with_fallback`, each tested alone.

The recorded scenarios in `test_characterise_fallback_orchestrator.py` pin the
orchestrator end to end. These pin each helper's own rule, so a failure names
the job that broke.
"""

from types import SimpleNamespace
from unittest.mock import patch

from llm_council import council
from llm_council.verdict import VerdictType


class TestSelectCouncilModels:
    TIER = SimpleNamespace(allowed_models=["tier/a", "tier/b"])

    def test_explicit_models_beat_the_tier(self):
        assert council._select_council_models("q", ["x/1"], self.TIER, False, False) == (
            ["x/1"],
            None,
        )

    def test_the_tier_beats_the_configured_council(self):
        assert council._select_council_models("q", None, self.TIER, False, False) == (
            ["tier/a", "tier/b"],
            None,
        )

    def test_the_configured_council_is_the_last_resort(self):
        with patch.object(council, "_get_council_models", return_value=["cfg/1"]):
            assert council._select_council_models("q", None, None, False, False) == (
                ["cfg/1"],
                None,
            )

    def test_triage_beats_explicit_models(self):
        triage = SimpleNamespace(resolved_models=["t/1"], metadata={"domain": "d"})
        with (
            patch.object(council, "run_triage", return_value=triage) as run,
            patch.object(council, "cross_l2_to_l3") as crossed,
        ):
            got = council._select_council_models("q", ["x/1"], self.TIER, True, False)
        assert got == (["t/1"], {"domain": "d"})
        assert run.call_args.kwargs == {
            "tier_contract": self.TIER,
            "include_wildcard": True,
            "optimize_prompts": False,
        }
        crossed.assert_called_once_with(triage, self.TIER)


class TestStatusesAtDeadline:
    def test_answers_errors_and_missing_models(self):
        shared = {
            "m/ok": {"status": "ok", "content": "answer", "latency_ms": 12},
            "m/err": {"status": "error", "error": "boom", "latency_ms": 5},
            "m/empty": {"status": "ok", "content": ""},
            "m/bare": {},
        }
        statuses, answers = council._statuses_at_deadline(
            shared, ["m/ok", "m/err", "m/empty", "m/bare", "m/late"], 1.5
        )
        assert answers == {"m/ok": "answer"}
        assert statuses == {
            "m/ok": {"status": "ok", "latency_ms": 12, "response": "answer"},
            "m/err": {"status": "error", "latency_ms": 5, "error": "boom"},
            "m/empty": {"status": "ok", "latency_ms": 0},
            "m/bare": {"status": "error", "latency_ms": 0},
            "m/late": {
                "status": "timeout",
                "latency_ms": 1500,
                "error": "Global timeout after 1.5s",
            },
        }


class TestStreamCallbacks:
    def test_no_consumer_means_no_callbacks(self):
        got = council._stream_callbacks(object(), has_consumer=False, stream_synthesis=True)
        assert got == (None, None, None)

    def test_the_delta_callback_is_opt_in(self):
        on_model, on_review, on_delta = council._stream_callbacks(
            object(), has_consumer=True, stream_synthesis=False
        )
        assert on_model is not None and on_review is not None and on_delta is None

    async def test_each_callback_emits_its_event_and_survives_a_failing_bridge(self):
        emitted = []

        class Bridge:
            fail = False

            async def emit(self, event):
                if self.fail:
                    raise RuntimeError("bridge down")
                emitted.append((event.event_type.name, event.data))

        bridge = Bridge()
        on_model, on_review, on_delta = council._stream_callbacks(
            bridge, has_consumer=True, stream_synthesis=True
        )
        await on_model("m/1", {"content": "c", "status": "ok", "latency_ms": 3, "usage": {}})
        await on_review("review", {"reviewer": "m/1"})
        await on_review("early_termination", {"leader": "m/1"})
        await on_delta("tok")
        assert emitted == [
            (
                "L3_STAGE1_RESPONSE",
                {"model": "m/1", "response": "c", "status": "ok", "latency_ms": 3, "usage": {}},
            ),
            ("L3_STAGE2_REVIEW", {"reviewer": "m/1"}),
            ("L3_EARLY_CONSENSUS_TERMINATION", {"leader": "m/1"}),
            ("L3_SYNTHESIS_DELTA", {"text": "tok"}),
        ]
        bridge.fail = True
        await on_model("m/1", {})
        await on_review("review", {})
        await on_delta("tok")


class TestEscalateOnDeadlock:
    TIED = [{"model": "a", "borda_score": 1.0}, {"model": "b", "borda_score": 1.0}]
    CLEAR = [{"model": "a", "borda_score": 2.0}, {"model": "b", "borda_score": 0.0}]

    def test_a_tied_binary_verdict_becomes_a_tie_breaker(self):
        assert council._escalate_on_deadlock(VerdictType.BINARY, self.TIED) == (
            VerdictType.TIE_BREAKER,
            True,
        )

    def test_a_clear_binary_verdict_stays_binary(self):
        assert council._escalate_on_deadlock(VerdictType.BINARY, self.CLEAR) == (
            VerdictType.BINARY,
            False,
        )

    def test_only_binary_escalates(self):
        assert council._escalate_on_deadlock(VerdictType.SYNTHESIS, self.TIED) == (
            VerdictType.SYNTHESIS,
            False,
        )

    def test_no_rankings_no_escalation(self):
        assert council._escalate_on_deadlock(VerdictType.BINARY, []) == (VerdictType.BINARY, False)


class TestAttachDissent:
    def test_without_a_verdict_dissent_goes_in_the_metadata(self):
        metadata = {}
        with patch.object(council, "extract_dissent_from_stage2", return_value="minority view"):
            council._attach_dissent(metadata, [{"model": "a"}], None)
        assert metadata == {"dissent": "minority view"}

    def test_with_a_verdict_dissent_goes_on_the_verdict(self):
        verdict = SimpleNamespace(dissent=None)
        verdict.to_dict = lambda: {"dissent": verdict.dissent}
        metadata = {}
        with patch.object(council, "extract_dissent_from_stage2", return_value="minority view"):
            council._attach_dissent(metadata, [{"model": "a"}], verdict)
        assert metadata == {"verdict": {"dissent": "minority view"}}

    def test_no_dissent_or_no_reviews_changes_nothing(self):
        metadata = {}
        with patch.object(council, "extract_dissent_from_stage2", return_value=None):
            council._attach_dissent(metadata, [{"model": "a"}], None)
        council._attach_dissent(metadata, [], None)
        assert metadata == {}
