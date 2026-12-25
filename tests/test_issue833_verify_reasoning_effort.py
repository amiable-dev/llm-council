"""#833: verify's first-stage reviewers are sent their tier's reasoning effort,
and a balanced reviewer gets 60 s.

Measured 2026-12-24 on review prompts of 27K to 47K characters: with no effort
setting `z-ai/glm-5.3` needed 130 s to over 240 s against the high tier's 90 s,
and three of the four balanced seats ran past 45 s. With the tier's effort
(`low` for balanced, `medium` for high) every seat but one answered in time.
ADR-026 always described a per-tier effort in stage 1; no stage sent it.
"""

import ast
import asyncio
import pathlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llm_council.verification.reviewer_effort import stage1_limit, stage1_reasoning

SRC = pathlib.Path(__file__).parent.parent / "src" / "llm_council"


def _config(enabled=True, stage1=True, balanced="low", multiplier=1.0):
    cfg = MagicMock()
    reasoning = cfg.model_intelligence.reasoning
    reasoning.enabled = enabled
    reasoning.stages.stage1 = stage1
    reasoning.effort_by_tier.balanced = balanced
    reasoning.effort_by_tier.high = "medium"
    cfg.timeouts.multiplier = multiplier
    return cfg


def _with(cfg):
    return patch("llm_council.verification.reviewer_effort.get_config", return_value=cfg)


class TestWhichEffortIsSent:
    def test_the_shipped_defaults(self):
        # A configuration built from nothing: what an install with no file and
        # no variables sends, whatever file this checkout happens to hold.
        from llm_council.unified_config import UnifiedConfig

        with _with(UnifiedConfig()):
            self._shipped()

    def _shipped(self):
        assert stage1_reasoning("balanced")["reasoning_params"].effort == "low"
        assert stage1_reasoning("high")["reasoning_params"].effort == "medium"

    @pytest.mark.parametrize("tier", ["quick", "reasoning", "frontier", "nonsense", None])
    def test_tiers_that_were_not_measured_send_nothing(self, tier):
        assert stage1_reasoning(tier) == {}

    def test_the_off_switch(self):
        with _with(_config(enabled=False)):
            assert stage1_reasoning("balanced") == {}

    def test_the_stage_one_setting_is_honoured(self):
        with _with(_config(stage1=False)):
            assert stage1_reasoning("high") == {}

    def test_an_operators_effort_for_the_tier_is_used(self):
        with _with(_config(balanced="medium")):
            assert stage1_reasoning("balanced")["reasoning_params"].effort == "medium"

    @pytest.mark.parametrize("bad", ["", "none", "LOUD", 7, None])
    def test_an_effort_the_provider_does_not_know_sends_nothing(self, bad):
        with _with(_config(balanced=bad)):
            assert stage1_reasoning("balanced") == {}

    def test_a_broken_configuration_sends_nothing_instead_of_failing_the_review(self):
        with patch(
            "llm_council.verification.reviewer_effort.get_config", side_effect=RuntimeError("x")
        ):
            assert stage1_reasoning("balanced") == {}


class TestTheBalancedLimit:
    def test_balanced_reviewers_get_sixty_seconds(self):
        assert stage1_limit("balanced", 45) == 60

    def test_other_tiers_keep_their_limit(self):
        assert stage1_limit("high", 90) == 90
        assert stage1_limit("quick", 20) == 20
        assert stage1_limit("reasoning", 300) == 300

    def test_a_limit_the_operator_chose_is_kept(self):
        assert stage1_limit("balanced", 120) == 120
        assert stage1_limit("balanced", 30) == 30

    def test_the_shipped_limit_matches_the_configuration_default(self):
        from llm_council.unified_config import UnifiedConfig

        assert UnifiedConfig().timeouts.get_timeout("balanced", "per_model") == 45_000

    def test_the_timeout_multiplier_scales_it(self):
        with _with(_config(multiplier=0.5)):
            assert stage1_limit("balanced", 22) == 30
        with _with(_config(multiplier=2.0)):
            assert stage1_limit("balanced", 90) == 120

    def test_a_broken_configuration_keeps_the_tier_limit(self):
        with patch(
            "llm_council.verification.reviewer_effort.get_config", side_effect=RuntimeError("x")
        ):
            assert stage1_limit("balanced", 45) == 60


class TestTheRequestThatIsPosted:
    """The setting has to reach the wire: an omitted keyword reads as correct
    code (#648)."""

    async def _posted(self, **kwargs):
        from llm_council.council_stages import stage1_collect_responses_with_status

        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "choices": [{"message": {"content": "a review"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        with (
            patch("llm_council.openrouter.OPENROUTER_API_KEY", "test-key"),
            patch("llm_council.gateway_adapter.USE_GATEWAY_LAYER", False),
            patch("httpx.AsyncClient") as client,
        ):
            post = AsyncMock(return_value=response)
            client.return_value.__aenter__.return_value.post = post
            await stage1_collect_responses_with_status(
                "review this", timeout=30.0, models=["openai/gpt-6-luna"], **kwargs
            )
        return post.call_args.kwargs["json"]

    @pytest.mark.asyncio
    async def test_the_effort_is_in_the_posted_body(self):
        body = await self._posted(**stage1_reasoning("balanced"))
        assert body["reasoning"] == {"effort": "low", "exclude": False}

    @pytest.mark.asyncio
    async def test_switched_off_the_body_is_what_it_was(self):
        plain = await self._posted()
        with _with(_config(enabled=False)):
            off = await self._posted(**stage1_reasoning("balanced"))
        assert off == plain and "reasoning" not in plain


class TestThePipelinePassesBoth:
    @pytest.mark.asyncio
    async def test_a_balanced_run_sends_the_effort_and_allows_sixty_seconds(self):
        from llm_council.verification.api import VerifyRequest, run_verification

        P = "llm_council.verification.pipeline."
        ctx = MagicMock()
        ctx.context_id = "test-ctx"
        store = MagicMock()
        store.create_verification_directory.return_value = "/tmp/test"
        with (
            patch(
                P + "stage1_collect_responses_with_status",
                new_callable=AsyncMock,
                return_value=([{"model": "m", "response": "r"}], {}, {}),
            ) as stage1,
            # Cut the run short after stage 1: only its call is of interest.
            patch(
                P + "stage2_collect_rankings",
                new_callable=AsyncMock,
                side_effect=asyncio.TimeoutError(),
            ) as stage2,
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
            await run_verification(VerifyRequest(snapshot_id="abc1234", tier="balanced"), store)

        sent = stage1.call_args.kwargs
        assert sent["reasoning_params"].effort == "low"
        assert sent["timeout"] == 60
        # Peer review keeps the tier's own limit, so the chairman is not
        # squeezed (#686), and is sent no effort.
        assert stage2.call_args.kwargs["timeout"] <= 45
        assert "reasoning_params" not in stage2.call_args.kwargs


class TestScope:
    def test_only_the_verify_pipeline_uses_it(self):
        users = sorted(
            str(p.relative_to(SRC))
            for p in SRC.rglob("*.py")
            if "reviewer_effort" in p.read_text() and p.name != "reviewer_effort.py"
        )
        assert users == ["verification/pipeline.py"]

    def test_the_stage_one_call_in_the_pipeline_carries_it(self):
        tree = ast.parse((SRC / "verification" / "pipeline.py").read_text())
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and getattr(n.func, "id", "") == "stage1_collect_responses_with_status"
        ]
        assert len(calls) == 1
        spread = [k.value for k in calls[0].keywords if k.arg is None]
        assert any(
            getattr(getattr(v, "func", None), "id", "") == "stage1_reasoning" for v in spread
        )
