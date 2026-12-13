"""#720: the jobs lifted out of `run_council_with_fallback` into
`council_fallback.py`, each tested alone.

The recorded scenarios in `test_characterise_fallback_orchestrator.py` pin the
orchestrator end to end. These pin each helper's own rule, so a failure names
the job that broke.
"""

from types import SimpleNamespace
from unittest.mock import patch

from llm_council import council_fallback as fallback
from llm_council.verdict import VerdictType


class TestSelectCouncilModels:
    TIER = SimpleNamespace(allowed_models=["tier/a", "tier/b"])

    def test_explicit_models_beat_the_tier(self):
        assert fallback._select_council_models("q", ["x/1"], self.TIER, False, False) == (
            ["x/1"],
            None,
        )

    def test_the_tier_beats_the_configured_council(self):
        assert fallback._select_council_models("q", None, self.TIER, False, False) == (
            ["tier/a", "tier/b"],
            None,
        )

    def test_the_configured_council_is_the_last_resort(self):
        with patch.object(fallback, "_get_council_models", return_value=["cfg/1"]):
            assert fallback._select_council_models("q", None, None, False, False) == (
                ["cfg/1"],
                None,
            )

    def test_triage_beats_explicit_models(self):
        triage = SimpleNamespace(resolved_models=["t/1"], metadata={"domain": "d"})
        with (
            patch.object(fallback, "run_triage", return_value=triage) as run,
            patch.object(fallback, "cross_l2_to_l3") as crossed,
        ):
            got = fallback._select_council_models("q", ["x/1"], self.TIER, True, False)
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
        statuses, answers = fallback._statuses_at_deadline(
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
        got = fallback._stream_callbacks(object(), has_consumer=False, stream_synthesis=True)
        assert got == (None, None, None)

    def test_the_delta_callback_is_opt_in(self):
        on_model, on_review, on_delta = fallback._stream_callbacks(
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
        on_model, on_review, on_delta = fallback._stream_callbacks(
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
        assert fallback._escalate_on_deadlock(VerdictType.BINARY, self.TIED) == (
            VerdictType.TIE_BREAKER,
            True,
        )

    def test_a_clear_binary_verdict_stays_binary(self):
        assert fallback._escalate_on_deadlock(VerdictType.BINARY, self.CLEAR) == (
            VerdictType.BINARY,
            False,
        )

    def test_only_binary_escalates(self):
        assert fallback._escalate_on_deadlock(VerdictType.SYNTHESIS, self.TIED) == (
            VerdictType.SYNTHESIS,
            False,
        )

    def test_no_rankings_no_escalation(self):
        assert fallback._escalate_on_deadlock(VerdictType.BINARY, []) == (VerdictType.BINARY, False)


class TestAttachDissent:
    def test_without_a_verdict_dissent_goes_in_the_metadata(self):
        metadata = {}
        with patch.object(fallback, "extract_dissent_from_stage2", return_value="minority view"):
            fallback._attach_dissent(metadata, [{"model": "a"}], None)
        assert metadata == {"dissent": "minority view"}

    def test_with_a_verdict_dissent_goes_on_the_verdict(self):
        verdict = SimpleNamespace(dissent=None)
        verdict.to_dict = lambda: {"dissent": verdict.dissent}
        metadata = {}
        with patch.object(fallback, "extract_dissent_from_stage2", return_value="minority view"):
            fallback._attach_dissent(metadata, [{"model": "a"}], verdict)
        assert metadata == {"verdict": {"dissent": "minority view"}}

    def test_no_dissent_or_no_reviews_changes_nothing(self):
        metadata = {}
        with patch.object(fallback, "extract_dissent_from_stage2", return_value=None):
            fallback._attach_dissent(metadata, [{"model": "a"}], None)
        fallback._attach_dissent(metadata, [], None)
        assert metadata == {}


class TestCompletionEventData:
    TIER = SimpleNamespace(tier="high")

    def _result(self, status="complete", synthesis_type="full"):
        return {
            "model_responses": {"a": {}, "b": {}},
            "metadata": {"status": status, "synthesis_type": synthesis_type},
        }

    def test_it_reports_the_result_and_the_tier(self):
        assert fallback._completion_event_data(self._result(), self.TIER) == {
            "status": "complete",
            "synthesis_type": "full",
            "model_count": 2,
            "tier": "high",
        }

    def test_no_tier_is_reported_as_none(self):
        assert fallback._completion_event_data(self._result(), None)["tier"] is None

    def test_extra_fields_follow_the_common_ones(self):
        data = fallback._completion_event_data(
            self._result("partial", "partial"), None, timeout=True
        )
        assert list(data) == ["status", "synthesis_type", "model_count", "tier", "timeout"]
        assert data["timeout"] is True and data["status"] == "partial"


class TestEmitBestEffort:
    async def test_it_emits_one_layer_event(self):
        from llm_council.layer_contracts import LayerEventType

        seen = []

        class Bridge:
            async def emit(self, event):
                seen.append((event.event_type, event.data))

        await fallback._emit_best_effort(Bridge(), LayerEventType.L3_STAGE_COMPLETE, {"stage": 1})
        assert seen == [(LayerEventType.L3_STAGE_COMPLETE, {"stage": 1})]

    async def test_a_failing_bridge_never_raises(self):
        from llm_council.layer_contracts import LayerEventType

        class Bridge:
            async def emit(self, event):
                raise RuntimeError("bridge down")

        await fallback._emit_best_effort(Bridge(), LayerEventType.L3_STAGE_COMPLETE, {})


class TestFinishAtDeadline:
    """What the result holds once the overall deadline has fired."""

    def _blank(self):
        return {
            "synthesis": "",
            "model_responses": {},
            "metadata": {"status": "complete", "synthesis_type": "full", "warning": None},
        }

    async def _finish(self, shared, models, quick=None):
        result = self._blank()
        progress = []

        async def report(step, total, message):
            progress.append(message)

        async def fake_quick(query, responses, timeout, outcome):
            self.quick_args = (query, dict(responses), timeout)
            outcome.update((quick or {}).get("outcome", {}))
            return (quick or {}).get("text", "quick text"), {}

        with patch.object(fallback, "quick_synthesis", fake_quick):
            await fallback._finish_at_deadline(
                result,
                user_query="q",
                shared_raw_responses=shared,
                council_models=models,
                synthesis_deadline=2.0,
                per_model_timeout=33.0,
                announce_synthesis=lambda: report(0, 0, "announce"),
            )
        return result, progress

    OK = {"status": "ok", "content": "answer", "latency_ms": 1}

    async def test_several_answers_give_a_partial_synthesis(self):
        result, progress = await self._finish({"a": self.OK, "b": self.OK}, ["a", "b", "c"])
        md = result["metadata"]
        assert (md["status"], md["synthesis_type"], md["completed_models"]) == (
            "partial",
            "partial",
            2,
        )
        assert result["synthesis"] == "quick text"
        assert result["model_responses"]["c"]["status"] == "timeout"
        assert md["warning"]
        assert progress == ["announce"]
        # #660: the tier's per-model budget reaches the only synthesis left.
        assert self.quick_args[0] == "q" and self.quick_args[2] == 33.0
        assert set(self.quick_args[1]) == {"a", "b", "c"}

    async def test_one_answer_is_stage1_only(self):
        result, _ = await self._finish({"a": self.OK}, ["a", "b"])
        assert result["metadata"]["synthesis_type"] == "stage1_only"
        assert result["metadata"]["status"] == "partial"

    async def test_a_failed_chairman_is_labelled_as_one_models_raw_text(self):
        result, _ = await self._finish(
            {"a": self.OK, "b": self.OK},
            ["a", "b"],
            quick={"text": "raw", "outcome": {"chairman": "failed", "source_model": "a"}},
        )
        md = result["metadata"]
        assert md["synthesis_type"] == "single_model_raw"
        assert md["fallback_source_model"] == "a"
        assert result["synthesis"] == "raw"

    async def test_no_answers_is_a_failure_and_no_synthesis_is_attempted(self):
        self.quick_args = None
        result, progress = await self._finish({}, ["a", "b"])
        md = result["metadata"]
        assert (md["status"], md["synthesis_type"], md["completed_models"]) == ("failed", "none", 0)
        assert result["synthesis"] == "Error: Council timed out before any models responded."
        assert md["warning"]
        assert progress == [] and self.quick_args is None


class TestProgressReporter:
    async def test_it_forwards_to_the_consumer(self):
        seen = []

        async def consumer(step, total, message):
            seen.append((step, total, message))

        await fallback._progress_reporter(consumer)(1, 5, "msg")
        assert seen == [(1, 5, "msg")]

    async def test_no_consumer_is_a_no_op(self):
        await fallback._progress_reporter(None)(1, 5, "msg")

    async def test_a_failing_consumer_never_raises(self):
        async def consumer(step, total, message):
            raise RuntimeError("client gone")

        await fallback._progress_reporter(consumer)(1, 5, "msg")


class _Bridge:
    def __init__(self, fail=False):
        self.fail = fail
        self.emitted = []
        self.shut = 0

    async def emit(self, event):
        if self.fail:
            raise RuntimeError("bridge down")
        self.emitted.append((event.event_type.name, event.data))

    async def shutdown(self):
        self.shut += 1
        if self.fail:
            raise RuntimeError("bridge down")


class TestAnnounceSynthesisStart:
    async def test_it_names_the_chairman_to_a_consumer(self):
        bridge = _Bridge()
        with patch.object(fallback, "_get_chairman_model", return_value="chair/1"):
            await fallback._announce_synthesis_start(bridge, has_consumer=True)
        assert bridge.emitted == [("L3_STAGE3_START", {"chairman": "chair/1"})]

    async def test_no_consumer_no_event_and_the_chairman_is_not_read(self):
        bridge = _Bridge()
        with patch.object(fallback, "_get_chairman_model", side_effect=AssertionError):
            await fallback._announce_synthesis_start(bridge, has_consumer=False)
        assert bridge.emitted == []

    async def test_a_failure_reading_the_chairman_or_emitting_never_raises(self):
        with patch.object(fallback, "_get_chairman_model", side_effect=RuntimeError):
            await fallback._announce_synthesis_start(_Bridge(), has_consumer=True)
        with patch.object(fallback, "_get_chairman_model", return_value="c"):
            await fallback._announce_synthesis_start(_Bridge(fail=True), has_consumer=True)


class TestShutdownQuietly:
    async def test_it_shuts_the_bridge_down_and_never_raises(self):
        for fail in (False, True):
            bridge = _Bridge(fail=fail)
            await fallback._shutdown_quietly(bridge)
            assert bridge.shut == 1


class TestSendCompletionTelemetry:
    def _telemetry(self, enabled):
        sent = []

        async def send_event(event):
            sent.append(event)

        return SimpleNamespace(is_enabled=lambda: enabled, send_event=send_event), sent

    async def test_enabled_telemetry_gets_one_event_without_being_awaited(self):
        import asyncio

        telemetry, sent = self._telemetry(True)
        with patch.object(fallback, "get_telemetry", return_value=telemetry):
            fallback._send_completion_telemetry("sid", ["a", "b"], [{"model": "a"}], [])
            assert sent == []  # fire-and-forget: nothing has run yet
            await asyncio.sleep(0)
        assert [(e["type"], e["session_id"], e["council_size"]) for e in sent] == [
            ("council_completed", "sid", 2)
        ]

    async def test_disabled_telemetry_gets_nothing(self):
        import asyncio

        telemetry, sent = self._telemetry(False)
        with patch.object(fallback, "get_telemetry", return_value=telemetry):
            fallback._send_completion_telemetry("sid", ["a"], [], [])
            await asyncio.sleep(0)
        assert sent == []


class TestRankReviews:
    RANKED = [{"model": "a", "shadow_votes": [{"reviewer": "f/1"}]}, {"model": "b"}]

    def _rank(self, track, ranked):
        with (
            patch.object(fallback, "should_track_shadow_votes", return_value=track),
            patch.object(fallback, "calculate_aggregate_rankings", return_value=ranked) as agg,
            patch.object(fallback, "emit_shadow_vote_events") as shadow,
        ):
            got = fallback._rank_reviews(["s2"], {"Response A": {}}, "tier")
        return got, agg, shadow

    def test_without_shadow_tracking_it_only_ranks(self):
        got, agg, shadow = self._rank(False, self.RANKED)
        assert got is self.RANKED
        agg.assert_called_once_with(["s2"], {"Response A": {}}, return_shadow_votes=False)
        shadow.assert_not_called()

    def test_with_shadow_tracking_it_reports_the_shadow_votes_and_the_winner(self):
        got, agg, shadow = self._rank(True, self.RANKED)
        assert got is self.RANKED
        agg.assert_called_once_with(["s2"], {"Response A": {}}, return_shadow_votes=True)
        shadow.assert_called_once_with([{"reviewer": "f/1"}], "a")

    def test_with_shadow_tracking_but_no_rankings_nothing_is_reported(self):
        _, _, shadow = self._rank(True, [])
        shadow.assert_not_called()
