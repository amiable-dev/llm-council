"""#720: the decisions and wording of the health check, apart from its I/O.

`mcp_server.council_health_check` reads configuration and makes the model calls;
`health_report` decides what those results mean and how to say so. The recorded
scenarios in `test_characterise_council_health_check.py` pin the tool end to
end; these pin each rule on its own, with no patching.
"""

from llm_council import health_report as report


class TestConfigUnreadable:
    def test_it_is_not_ready_and_names_the_error(self):
        answer = report.config_unreadable("1.2.3", ValueError("bad yaml"))
        assert answer == {
            "version": "1.2.3",
            "ready": False,
            "message": "Configuration could not be loaded (ValueError: bad yaml).",
            "config_warnings": [
                "Reading council configuration failed (ValueError: bad yaml); "
                "consult_council would fail on this configuration."
            ],
        }


class TestTierConfigWarnings:
    def test_agreement_in_any_order_is_silent(self):
        assert report.tier_config_warnings("high", ["a", "b"], ["b", "a"], None) == []

    def test_disagreement_names_both_sets_and_the_fix(self):
        (warning,) = report.tier_config_warnings("quick", ["a", "b"], ["t/1"], None)
        assert "at the 'quick' tier uses ['t/1'], not ['a', 'b']" in warning
        assert "tiers.pools.quick.models" in warning

    def test_an_unresolvable_tier_is_the_only_warning(self):
        (warning,) = report.tier_config_warnings("high", ["a"], [], "KeyError: 'high'")
        assert warning.startswith("Tier 'high' could not be resolved (KeyError: 'high').")
        assert "a real run would fail" in warning


class TestConnectivityEntry:
    def test_it_says_what_the_probe_does_not_cover(self):
        entry = report.connectivity_entry("ok", 42, "probe/lite")
        assert list(entry) == ["status", "latency_ms", "test_model", "probe_scope", "caveat"]
        assert (entry["status"], entry["latency_ms"], entry["test_model"]) == (
            "ok",
            42,
            "probe/lite",
        )
        assert entry["probe_scope"] == "connectivity_only"
        assert "does not exercise the chairman" in entry["caveat"]


class TestReadiness:
    def _ready(self, **overrides):
        args = {
            "probe": {"status": "ok"},
            "tier_error": None,
            "effective_models": ["a", "b"],
            "default_tier": "high",
            "deep": True,
        }
        args.update(overrides)
        return report.readiness(**args)

    def test_ready_when_reachable_and_the_tier_has_models(self):
        assert self._ready() == (True, "Council is ready. Use consult_council to ask questions.")

    def test_without_the_chairman_probe_ready_says_what_it_did_not_check(self):
        ready, message = self._ready(deep=False)
        assert ready is True
        assert "does NOT probe the chairman" in message

    def test_an_unresolvable_tier_is_not_ready_even_when_reachable(self):
        ready, message = self._ready(tier_error="KeyError: 'x'", effective_models=[])
        assert ready is False
        assert message.startswith("Tier 'high' could not be resolved (KeyError: 'x').")

    def test_a_tier_with_no_models_is_not_ready(self):
        ready, message = self._ready(effective_models=[])
        assert ready is False
        assert "resolved to no models" in message and "tiers.pools.high.models" in message

    def test_an_unreachable_api_is_not_ready_and_wins_over_tier_problems(self):
        assert self._ready(probe={"status": "error", "error": "401"}, tier_error="E: x") == (
            False,
            "API connectivity issue: 401",
        )
        assert self._ready(probe={"status": "timeout"}) == (
            False,
            "API connectivity issue: Unknown error",
        )


class TestChairmanEntry:
    def test_an_answering_chairman_changes_nothing(self):
        assert report.chairman_entry({"status": "ok"}, 80, "chair/1") == (
            {"status": "ok", "latency_ms": 80, "model": "chair/1"},
            None,
        )

    def test_a_failing_chairman_carries_the_detail_and_a_message(self):
        entry, message = report.chairman_entry(
            {"status": "timeout", "error": "slow"}, 80, "chair/1"
        )
        assert entry == {"status": "timeout", "latency_ms": 80, "model": "chair/1", "error": "slow"}
        assert message == (
            "Chairman model chair/1 is not answering (timeout: slow). Stage-3 synthesis "
            "would fail, so the council cannot produce a verdict."
        )

    def test_a_failure_without_detail_says_so(self):
        entry, message = report.chairman_entry({"status": "error"}, 5, "chair/1")
        assert entry["error"] == "no detail returned"
        assert "(error: no detail returned)" in message


class TestChairmanProbeRaised:
    def test_the_exception_is_reported_by_type_and_text(self):
        assert report.chairman_probe_raised(RuntimeError("boom"), "chair/1") == (
            {"status": "error", "model": "chair/1", "error": "RuntimeError: boom"},
            "Chairman probe failed: RuntimeError: boom",
        )


class TestEstimatedDurations:
    def test_each_tier_quotes_its_own_budget(self):
        budgets = {"quick": 30, "balanced": 90, "high": 180, "reasoning": 600}
        assert report.estimated_durations(4, lambda tier: {"total": budgets[tier]}) == {
            "quick": "up to 30s server budget (fastest models)",
            "balanced": "up to 90s server budget (most models)",
            "high": "up to 180s server budget (all 4 models)",
            "reasoning": "up to 600s server budget (extended thinking; raise MCP_TIMEOUT)",
        }

    def test_an_unreadable_budget_is_admitted_not_raised(self):
        def read(tier):
            if tier == "high":
                raise KeyError(tier)
            return {"total": 10.9}

        estimates = report.estimated_durations(2, read)
        assert estimates["high"] == "unknown (all 2 models)"
        assert estimates["quick"] == "up to 10s server budget (fastest models)"
