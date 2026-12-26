"""Small configuration models split out of `config_models.py` (#720 review cap).

Reasoning effort by tier and stage (ADR-026 Phase 2), and the verify path's
settings (#834). `config_models` imports and re-exports every name here, so
keep importing from `llm_council.unified_config`.
"""

from typing import List

from pydantic import BaseModel, Field


class ReasoningStageConfig(BaseModel):
    """Configuration for which council stages use reasoning parameters (ADR-026 Phase 2).

    Controls where reasoning effort/budget is applied in the 3-stage council process.
    """

    stage1: bool = True  # Primary model responses (default ON)
    stage2: bool = False  # Peer review evaluations (default OFF)
    stage3: bool = True  # Chairman synthesis (default ON)


class ReasoningEffortByTierConfig(BaseModel):
    """Configuration for reasoning effort levels by tier (ADR-026 Phase 2)."""

    quick: str = "minimal"
    balanced: str = "low"
    high: str = "medium"
    reasoning: str = "high"


class DomainOverridesConfig(BaseModel):
    """Configuration for domain-specific reasoning effort overrides (ADR-026 Phase 2)."""

    math: str = "high"
    coding: str = "medium"
    creative: str = "minimal"


class OutputCapConfig(BaseModel):
    """An output limit on verify's calls (#834). Off unless switched on.

    Tokens per call, reasoning included. Each default is at least twice the
    largest answer measured for that stage on review prompts of 27K to 47K
    characters (2026-12-26: about 17,700, 12,600 and 4,400).
    The largest answers come from seats that finish close to the tier's time
    limit, so a raised `LLM_COUNCIL_TIMEOUT_MULTIPLIER` lets an answer grow
    past these numbers: raise them with it.
    """

    enabled: bool = False
    stage1: int = Field(default=36000, ge=256)
    stage2: int = Field(default=26000, ge=256)
    stage3: int = Field(default=12000, ge=256)
    #: The tiers the numbers were measured on. `reasoning` sends no effort and
    #: its seats write far more, so it is left out.
    tiers: List[str] = Field(default_factory=lambda: ["balanced", "high"])


class VerificationConfig(BaseModel):
    """Settings of the verify and gate path."""

    output_cap: OutputCapConfig = Field(default_factory=OutputCapConfig)
