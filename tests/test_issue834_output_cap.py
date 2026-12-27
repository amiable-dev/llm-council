"""#834: an output limit on verify's calls, off unless asked for.

The provider holds credit for each running call: its input plus the tokens
`max_tokens` allows, or a fixed ceiling when none is sent (OpenRouter limits
reference). A council sends several calls at once with no limit, so each is
held at the ceiling, and calls are refused for credit that is there. A limit
lowers the hold. It can also cut an answer short, so it is opt-in and the
numbers come from measurement (2026-12-26): the largest answers seen were
about 17,700 tokens in stage 1, 12,600 in stage 2 and 4,400 in stage 3,
reasoning included.
"""

import pathlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.call_outcomes import mark_stage, record_calls
from llm_council.config_models import UnifiedConfig
from llm_council.gateway.openrouter import build_openrouter_payload
from llm_council.output_cap import caps_for, current_cap, output_caps

SRC = pathlib.Path(__file__).parent.parent / "src" / "llm_council"
MESSAGES = [{"role": "user", "content": "q"}]


def _on(**changes):
    cfg = UnifiedConfig()
    cfg.verification.output_cap.enabled = True
    for name, value in changes.items():
        setattr(cfg.verification.output_cap, name, value)
    return patch("llm_council.output_cap.get_config", return_value=cfg)


class TestTheNumbers:
    def test_it_is_off_as_shipped(self):
        assert UnifiedConfig().verification.output_cap.enabled is False
        with patch("llm_council.output_cap.get_config", return_value=UnifiedConfig()):
            assert caps_for("balanced") == {}

    def test_switched_on_each_stage_has_its_limit(self):
        with _on():
            assert caps_for("balanced") == {"stage1": 36000, "stage2": 26000, "stage3": 12000}
            assert caps_for("high") == caps_for("balanced")

    def test_every_limit_is_at_least_twice_the_largest_answer_measured(self):
        cap = UnifiedConfig().verification.output_cap
        assert cap.stage1 >= 2 * 17716 and cap.stage2 >= 2 * 12631 and cap.stage3 >= 2 * 4437

    @pytest.mark.parametrize("tier", ["quick", "reasoning", "frontier", "nonsense", None])
    def test_tiers_that_were_not_measured_get_none(self, tier):
        # The reasoning tier sends no effort; two of its seats wrote 24,000 to
        # 40,000 tokens. A limit sized for the others would cut them off.
        with _on():
            assert caps_for(tier) == {}

    def test_an_operator_can_change_a_number_and_the_tiers(self):
        with _on(stage1=30000, tiers=["high"]):
            assert caps_for("high")["stage1"] == 30000
            assert caps_for("balanced") == {}

    def test_a_broken_configuration_sends_no_limit(self):
        with patch("llm_council.output_cap.get_config", side_effect=RuntimeError("x")):
            assert caps_for("balanced") == {}


class TestTheScope:
    def test_no_scope_no_limit(self):
        with _on():
            assert current_cap() is None

    def test_the_limit_follows_the_stage(self):
        with _on(), record_calls(), output_caps("balanced"):
            seen = []
            for stage in ("stage1", "stage2", "stage3", "elsewhere"):
                mark_stage(stage)
                seen.append(current_cap())
        assert seen == [36000, 26000, 12000, None]

    def test_it_ends_with_the_run_even_when_the_run_fails(self):
        with _on(), record_calls():
            with pytest.raises(RuntimeError):
                with output_caps("balanced"):
                    mark_stage("stage1")
                    raise RuntimeError("the run died")
            mark_stage("stage1")
            assert current_cap() is None

    def test_switched_off_the_scope_holds_nothing(self):
        with patch("llm_council.output_cap.get_config", return_value=UnifiedConfig()):
            with record_calls(), output_caps("balanced"):
                mark_stage("stage1")
                assert current_cap() is None


class TestThePayload:
    def test_inside_a_run_the_limit_is_sent(self):
        with _on(), record_calls(), output_caps("high"):
            mark_stage("stage3")
            assert build_openrouter_payload("openai/gpt-6-luna", MESSAGES)["max_tokens"] == 12000

    def test_a_limit_the_caller_passed_wins(self):
        with _on(), record_calls(), output_caps("high"):
            mark_stage("stage3")
            payload = build_openrouter_payload("openai/gpt-6-luna", MESSAGES, max_tokens=500)
        assert payload["max_tokens"] == 500

    def test_switched_off_the_payload_is_what_it_was(self):
        plain = build_openrouter_payload("openai/gpt-6-luna", MESSAGES)
        with patch("llm_council.output_cap.get_config", return_value=UnifiedConfig()):
            with record_calls(), output_caps("high"):
                mark_stage("stage1")
                off = build_openrouter_payload("openai/gpt-6-luna", MESSAGES)
        assert off == plain and "max_tokens" not in plain

    def test_outside_a_verify_run_nothing_is_sent_even_when_switched_on(self):
        with _on():
            assert "max_tokens" not in build_openrouter_payload("openai/gpt-6-luna", MESSAGES)


class TestTheRequestThatIsPosted:
    """Through the real client and each real stage function, to the wire."""

    def _response(self):
        response = MagicMock()
        response.status_code = 200
        response.headers = {}
        response.json.return_value = {
            "choices": [
                {"message": {"content": "FINAL RANKING:\\n1. Response A"}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        return response

    async def _bodies(self, run):
        with (
            patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
            patch("llm_council.gateway_adapter.USE_GATEWAY_LAYER", False),
            patch("httpx.AsyncClient") as client,
            _on(),
            record_calls(),
            output_caps("balanced"),
        ):
            post = AsyncMock(return_value=self._response())
            client.return_value.__aenter__.return_value.post = post
            await run()
        return [c.kwargs["json"] for c in post.call_args_list]

    @pytest.mark.asyncio
    async def test_stage_one(self):
        from llm_council.council_stages import stage1_collect_responses_with_status

        async def run():
            mark_stage("stage1")
            await stage1_collect_responses_with_status(
                "q", timeout=30.0, models=["openai/gpt-6-luna"]
            )

        assert [b["max_tokens"] for b in await self._bodies(run)] == [36000]

    @pytest.mark.asyncio
    async def test_stage_two(self):
        from llm_council.council_stage2 import stage2_collect_rankings

        async def run():
            mark_stage("stage2")
            await stage2_collect_rankings(
                "q",
                [
                    {"model": "openai/gpt-6-luna", "response": "a"},
                    {"model": "v/b", "response": "b"},
                ],
                timeout=30.0,
                models=["openai/gpt-6-luna"],
            )

        bodies = await self._bodies(run)
        assert bodies and {b["max_tokens"] for b in bodies} == {26000}

    @pytest.mark.asyncio
    async def test_stage_three(self):
        from llm_council.council_stage3 import stage3_synthesize_final

        async def run():
            mark_stage("stage3")
            with patch(
                "llm_council.council_stage3._get_chairman_model", return_value="openai/gpt-6-luna"
            ):
                await stage3_synthesize_final(
                    "q", [{"model": "v/a", "response": "r"}], [], timeout=30.0
                )

        assert [b["max_tokens"] for b in await self._bodies(run)] == [12000]


class TestWhereItIsOpened:
    @pytest.mark.asyncio
    async def test_the_verify_entry_point_opens_it_for_the_requests_tier(self):
        """Through `_recorded_pipeline`, which `run_verification` awaits: no
        scope is opened by the test."""
        from llm_council.verification import api

        seen = {}

        async def pipeline(**kwargs):
            for stage in ("stage1", "stage2", "stage3"):
                mark_stage(stage)
                payload = build_openrouter_payload("openai/gpt-6-luna", MESSAGES)
                seen[stage] = payload.get("max_tokens")
            return {}

        request = MagicMock(tier="high")
        with _on(), patch.object(api, "_run_verification_pipeline", pipeline):
            await api._recorded_pipeline(request=request)
            assert seen == {"stage1": 36000, "stage2": 26000, "stage3": 12000}
            seen.clear()
            request.tier = "reasoning"
            await api._recorded_pipeline(request=request)
            assert seen == {"stage1": None, "stage2": None, "stage3": None}
        assert current_cap() is None

    def test_the_pipeline_marks_each_stage_before_it_runs(self):
        import ast

        tree = ast.parse((SRC / "verification" / "pipeline.py").read_text())
        stage_calls = (
            "stage1_collect_responses_with_status",
            "stage2_collect_rankings",
            "stage3_synthesize_final",
        )
        order = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", "")
                if name == "mark_stage":
                    order.append((node.lineno, node.args[0].value))
                elif name in stage_calls:
                    order.append((node.lineno, name))
        assert [what for _, what in sorted(order)] == [
            "stage1",
            "stage1_collect_responses_with_status",
            "stage2",
            "stage2_collect_rankings",
            "stage3",
            "stage3_synthesize_final",
        ]

    def test_the_gateway_layer_is_off_as_shipped_and_shares_the_builder(self):
        # The stage tests above run the direct client, which is the default.
        from llm_council import gateway_adapter

        with patch.object(gateway_adapter, "get_config", return_value=UnifiedConfig()):
            assert gateway_adapter._use_gateway_layer() is False
        text = (SRC / "gateway" / "openrouter.py").read_text()
        assert text.count("payload = build_openrouter_payload(") == 2

    def test_only_the_verify_run_opens_the_scope(self):
        users = sorted(
            str(p.relative_to(SRC))
            for p in SRC.rglob("*.py")
            if "output_caps(" in p.read_text() and p.name != "output_cap.py"
        )
        assert users == ["verification/api.py"]

    def test_the_environment_variable_switches_it_on(self):
        from llm_council.env_overrides import apply

        settings = UnifiedConfig().model_dump()
        apply(settings, {"LLM_COUNCIL_VERIFY_OUTPUT_CAP": "true"})
        assert settings["verification"]["output_cap"]["enabled"] is True
