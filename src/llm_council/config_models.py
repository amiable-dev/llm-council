"""Configuration models for LLM Council (#720 split from unified_config.py).

A verbatim move of the Pydantic models, ``parse_model_list`` and ``ModelList``.
Loading, environment overrides, the config singleton and API-key resolution
stay in ``unified_config``, which re-exports every name here: import from
``llm_council.unified_config`` as before.
"""

import fnmatch
import json
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

import yaml
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from .default_pools import TIER_NAMES, default_pool_models, default_pools
from .tier_contract import TierContract, create_tier_contract


# =============================================================================
# ADR-032: Model List Auto-Detection Helper
# =============================================================================


def parse_model_list(value: Union[str, List[str]]) -> List[str]:
    """Parse model list from string or list (ADR-032 auto-detection).

    Supports:
    - List passthrough: ["model1", "model2"]
    - JSON array: '["model1", "model2"]'
    - Comma-separated: "model1, model2"

    Args:
        value: Either a list of strings or a string representation

    Returns:
        List of model identifiers
    """
    if isinstance(value, list):
        return value
    if not value:
        return []
    value = value.strip()
    if value.startswith("["):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            # Fall through to comma parsing
            pass
    return [item.strip() for item in value.split(",") if item.strip()]


# Type alias for model lists with auto-detection
ModelList = Annotated[List[str], BeforeValidator(parse_model_list)]


# =============================================================================
# Sub-configuration Models
# =============================================================================


class TierPoolConfig(BaseModel):
    """Configuration for a single tier's model pool."""

    models: List[str] = Field(default_factory=list)
    timeout_seconds: int = Field(default=90, ge=1, le=3600)
    per_model_timeout_seconds: Optional[int] = None
    peer_review: str = Field(default="standard")  # standard | lightweight

    @model_validator(mode="after")
    def set_per_model_timeout(self) -> "TierPoolConfig":
        """Set per_model timeout to half of total if not specified."""
        if self.per_model_timeout_seconds is None:
            self.per_model_timeout_seconds = self.timeout_seconds // 2
        return self


class EscalationConfig(BaseModel):
    """Configuration for tier escalation behavior."""

    enabled: bool = True
    notify_user: bool = True
    max_escalations: int = Field(default=2, ge=0, le=5)


class TierConfig(BaseModel):
    """Configuration for tier selection (ADR-022, Layer 1)."""

    default: str = Field(default="high")
    pools: Dict[str, TierPoolConfig] = Field(default_factory=dict)
    escalation: EscalationConfig = Field(default_factory=EscalationConfig)
    # Note: frontier field is populated by model_validator after class definitions

    @field_validator("default")
    @classmethod
    def validate_tier_name(cls, v: str) -> str:
        # #690: imported, not restated — a second list of tier names drifts
        # the same way a second list of models did.
        valid_tiers = set(TIER_NAMES)
        if v not in valid_tiers:
            raise ValueError(f"invalid tier '{v}', must be one of {valid_tiers}")
        return v

    @model_validator(mode="after")
    def ensure_default_pools(self) -> "TierConfig":
        """Fill any tier the user's config did not declare.

        #690: the pool specs are READ from the packaged
        `models/default_pools.yaml`, never written out here. A literal at this
        spot was one of three copies; #685 updated only the copy that does not
        ship, so installs kept serving the previous catalogue. A user's own
        `tiers.pools.<tier>` still wins — that is the point of this hook — but
        a tier they omit now falls back to the same definition the wheel
        advertises.
        """
        for tier, spec in default_pools().items():
            if tier not in self.pools:
                self.pools[tier] = TierPoolConfig(
                    **{k: v for k, v in spec.items() if k in TierPoolConfig.model_fields}
                )
        return self


class ComplexityClassificationConfig(BaseModel):
    """Configuration for complexity classification."""

    enabled: bool = True
    provider: str = "not_diamond"


class PromptOptimizationConfig(BaseModel):
    """Configuration for prompt optimization."""

    enabled: bool = True
    verify_semantic_equivalence: bool = True
    similarity_threshold: float = Field(default=0.93, ge=0.0, le=1.0)


class WildcardConfig(BaseModel):
    """Configuration for wildcard model selection."""

    enabled: bool = True
    pool: str = "domain_specialist"
    fallback_model: Optional[str] = None


class FastPathConfig(BaseModel):
    """Configuration for fast path (single model) routing."""

    enabled: bool = True
    confidence_threshold: float = Field(default=0.92, ge=0.0, le=1.0)
    escalate_on_low_confidence: bool = True


class TriageConfig(BaseModel):
    """Configuration for query triage (ADR-020, Layer 2)."""

    enabled: bool = False  # Opt-in; requires Not Diamond API key
    complexity_classification: ComplexityClassificationConfig = Field(
        default_factory=ComplexityClassificationConfig
    )
    prompt_optimization: PromptOptimizationConfig = Field(default_factory=PromptOptimizationConfig)
    wildcard: WildcardConfig = Field(default_factory=WildcardConfig)
    fast_path: FastPathConfig = Field(default_factory=FastPathConfig)


class GatewayProviderConfig(BaseModel):
    """Configuration for a single gateway provider."""

    enabled: bool = True
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    byok: Optional[Dict[str, str]] = None


class OllamaProviderConfig(BaseModel):
    """Configuration for Ollama provider (ADR-025a).

    Lives inside gateways.providers.ollama per council decision.
    Extends GatewayProviderConfig with Ollama-specific settings.
    """

    enabled: bool = True
    base_url: str = Field(default="http://localhost:11434")
    timeout_seconds: float = Field(default=120.0, ge=1.0, le=3600.0)
    hardware_profile: Optional[Literal["minimum", "recommended", "professional", "enterprise"]] = (
        None
    )


class WebhookConfig(BaseModel):
    """Configuration for webhook notifications (ADR-025a).

    Top-level system service (like ObservabilityConfig).
    Note: url and secret are runtime-only, not stored in config.
    """

    enabled: bool = False  # Opt-in
    timeout_seconds: float = Field(default=5.0, ge=0.1, le=60.0)
    max_retries: int = Field(default=3, ge=0, le=10)
    https_only: bool = True
    default_events: List[str] = Field(default_factory=lambda: ["council.complete", "council.error"])


class FallbackConfig(BaseModel):
    """Configuration for gateway fallback behavior."""

    enabled: bool = True
    chain: List[str] = Field(default_factory=lambda: ["openrouter", "requesty", "direct"])
    retry_on: List[str] = Field(default_factory=lambda: ["timeout", "rate_limit", "server_error"])
    do_not_retry_on: List[str] = Field(
        default_factory=lambda: ["auth_error", "invalid_request", "content_filter"]
    )


class GatewayConfig(BaseModel):
    """Configuration for gateway routing (ADR-023, Layer 4)."""

    # Allow fields starting with "model_" (Pydantic v2 reserves this prefix by default)
    model_config = ConfigDict(protected_namespaces=())

    default: str = Field(default="openrouter")
    providers: Dict[str, Union[GatewayProviderConfig, OllamaProviderConfig]] = Field(
        default_factory=dict
    )
    model_routing: Dict[str, str] = Field(default_factory=dict)
    # Per-gateway model id translation. Keys are gateway names (e.g.
    # "requesty"); values map a canonical model id (as used in tier pools)
    # to the id the gateway expects. Unknown ids pass through unchanged.
    # Lets one tier pool serve gateways that reject OpenRouter's ":free"
    # suffix or use provider-prefixed names.
    model_name_map: Dict[str, Dict[str, str]] = Field(default_factory=dict)
    fallback: FallbackConfig = Field(default_factory=FallbackConfig)

    @field_validator("default")
    @classmethod
    def validate_gateway_name(cls, v: str) -> str:
        valid_gateways = {"openrouter", "requesty", "direct", "auto", "ollama"}
        if v not in valid_gateways:
            raise ValueError(f"invalid gateway '{v}', must be one of {valid_gateways}")
        return v

    @model_validator(mode="before")
    @classmethod
    def convert_ollama_provider(cls, data: Any) -> Any:
        """Convert ollama provider dict to OllamaProviderConfig."""
        if isinstance(data, dict) and "providers" in data:
            providers = data.get("providers", {})
            if isinstance(providers, dict) and "ollama" in providers:
                ollama_data = providers["ollama"]
                if isinstance(ollama_data, dict) and not isinstance(
                    ollama_data, OllamaProviderConfig
                ):
                    providers["ollama"] = OllamaProviderConfig(**ollama_data)
        return data

    @model_validator(mode="after")
    def ensure_default_providers(self) -> "GatewayConfig":
        """Ensure all standard gateway providers exist."""
        default_providers: Dict[str, Union[GatewayProviderConfig, OllamaProviderConfig]] = {
            "openrouter": GatewayProviderConfig(
                enabled=True,
                base_url="https://openrouter.ai/api/v1/chat/completions",
            ),
            "requesty": GatewayProviderConfig(
                enabled=True,
                base_url="https://router.requesty.ai/v1/chat/completions",
            ),
            "direct": GatewayProviderConfig(enabled=True),
            "ollama": OllamaProviderConfig(
                enabled=True,
                base_url="http://localhost:11434",
                timeout_seconds=120.0,
            ),
        }
        for name, provider in default_providers.items():
            if name not in self.providers:
                self.providers[name] = provider
        return self


class CredentialsConfig(BaseModel):
    """Configuration for API credentials."""

    not_diamond: Optional[str] = None
    openrouter: Optional[str] = None
    requesty: Optional[str] = None
    anthropic: Optional[str] = None
    openai: Optional[str] = None
    google: Optional[str] = None


# =============================================================================
# Model Intelligence Configuration (ADR-026)
# =============================================================================


class ModelIntelligenceRefreshConfig(BaseModel):
    """Configuration for model intelligence cache refresh."""

    registry_ttl: int = Field(default=3600, ge=60, le=86400)  # 1 hour default
    availability_ttl: int = Field(default=300, ge=30, le=3600)  # 5 min default


class ModelIntelligenceSelectionConfig(BaseModel):
    """Configuration for model selection algorithm."""

    min_providers: int = Field(default=2, ge=1, le=5)
    default_count: int = Field(default=4, ge=1, le=10)


class AntiHerdingConfig(BaseModel):
    """Configuration for anti-herding penalties."""

    enabled: bool = True
    traffic_threshold: float = Field(default=0.30, ge=0.0, le=1.0)
    max_penalty: float = Field(default=0.35, ge=0.0, le=1.0)


class ScoringConfig(BaseModel):
    """Configuration for cost scoring algorithms (ADR-030).

    Controls how model costs are normalized into scores for selection.
    Default is log_ratio which handles exponential price differences gracefully.
    """

    cost_scale: Literal["linear", "log_ratio", "exponential"] = "log_ratio"
    cost_reference_high: float = Field(default=0.015, ge=0.0001, le=1.0)


class CircuitBreakerConfig(BaseModel):
    """Configuration for per-model circuit breakers (ADR-030).

    Circuit breakers prevent cascade failures by temporarily excluding models
    that are failing frequently. Uses sliding window failure tracking.
    """

    enabled: bool = True
    failure_threshold: float = Field(
        default=0.25, ge=0.0, le=1.0, description="Failure rate (0-1) to trigger circuit open"
    )
    min_requests: int = Field(
        default=5, ge=1, description="Minimum requests before circuit can trip"
    )
    window_seconds: int = Field(
        default=600, ge=60, description="Sliding window for failure tracking (10 min default)"
    )
    cooldown_seconds: int = Field(
        default=1800, ge=60, description="Time before OPEN transitions to HALF_OPEN (30 min)"
    )
    half_open_max_requests: int = Field(
        default=3, ge=1, description="Max probe requests in HALF_OPEN state"
    )
    half_open_success_threshold: float = Field(
        default=0.67, ge=0.0, le=1.0, description="Success rate to close circuit"
    )


class DiscoveryProviderConfig(BaseModel):
    """Provider-specific discovery settings (ADR-028)."""

    enabled: bool = True
    rate_limit_rpm: int = Field(default=60, ge=1, le=1000)
    timeout_seconds: float = Field(default=10.0, ge=1.0, le=60.0)


class DiscoveryConfig(BaseModel):
    """Configuration for dynamic candidate discovery (ADR-028).

    Controls background model registry refresh and request-time discovery.
    """

    enabled: bool = True  # Discovery enabled by default when model_intelligence is on
    refresh_interval_seconds: int = Field(default=300, ge=60, le=3600)  # 5 minutes
    min_candidates_per_tier: int = Field(default=3, ge=1, le=10)
    max_candidates_per_tier: int = Field(default=10, ge=3, le=50)
    stale_threshold_minutes: int = Field(default=30, ge=5, le=120)
    max_refresh_retries: int = Field(default=3, ge=1, le=10)
    providers: Dict[str, DiscoveryProviderConfig] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_candidates_range(self) -> "DiscoveryConfig":
        """Ensure min_candidates <= max_candidates."""
        if self.min_candidates_per_tier > self.max_candidates_per_tier:
            raise ValueError(
                f"min_candidates_per_tier ({self.min_candidates_per_tier}) "
                f"must be <= max_candidates_per_tier ({self.max_candidates_per_tier})"
            )
        return self


class GraduationConfig(BaseModel):
    """Configuration for frontier model graduation criteria (ADR-027)."""

    min_age_days: int = Field(default=30, ge=1)
    min_completed_sessions: int = Field(default=100, ge=1)
    max_error_rate: float = Field(default=0.02, ge=0.0, le=1.0)
    min_quality_percentile: float = Field(default=0.75, ge=0.0, le=1.0)


class FrontierConfig(BaseModel):
    """Configuration for frontier tier (ADR-027).

    Controls Shadow Mode voting, cost ceiling, and hard fallback behavior.
    """

    voting_authority: str = Field(default="advisory")  # "full" or "advisory"
    cost_ceiling_multiplier: float = Field(default=5.0, ge=1.0)
    fallback_tier: str = Field(default="high")
    graduation: GraduationConfig = Field(default_factory=GraduationConfig)

    @field_validator("voting_authority")
    @classmethod
    def validate_voting_authority(cls, v: str) -> str:
        valid = {"full", "advisory", "excluded"}
        if v not in valid:
            raise ValueError(f"invalid voting_authority '{v}', must be one of {valid}")
        return v

    @field_validator("fallback_tier")
    @classmethod
    def validate_fallback_tier(cls, v: str) -> str:
        valid = {"quick", "balanced", "high", "reasoning"}
        if v not in valid:
            raise ValueError(f"invalid fallback_tier '{v}', must be one of {valid}")
        return v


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


class ReasoningOptimizationConfig(BaseModel):
    """Configuration for reasoning parameter optimization (ADR-026 Phase 2).

    Controls automatic injection of reasoning parameters for models that
    support reasoning (o1, o3, deepseek-r1, etc.).
    """

    enabled: bool = True  # Enabled by default when model intelligence is on
    effort_by_tier: ReasoningEffortByTierConfig = Field(default_factory=ReasoningEffortByTierConfig)
    domain_overrides: DomainOverridesConfig = Field(default_factory=DomainOverridesConfig)
    stages: ReasoningStageConfig = Field(default_factory=ReasoningStageConfig)
    max_budget_tokens: int = Field(default=32000, ge=1024, le=100000)
    min_budget_tokens: int = Field(default=1024, ge=256, le=32000)


class PerformanceTrackerConfig(BaseModel):
    """Configuration for internal performance tracking (ADR-026 Phase 3).

    Controls tracking of model performance from actual council sessions,
    building an Internal Performance Index for model selection.
    """

    enabled: bool = True  # Enabled by default when model intelligence is on
    store_path: str = "${HOME}/.llm-council/performance_metrics.jsonl"
    decay_days: int = Field(default=30, ge=1, le=365)
    min_samples_preliminary: int = Field(default=10, ge=1)
    min_samples_moderate: int = Field(default=30, ge=1)
    min_samples_high: int = Field(default=100, ge=1)


# =============================================================================
# ADR-029: Model Audition Configuration
# =============================================================================


class ShadowPhaseConfig(BaseModel):
    """Configuration for SHADOW phase of model audition."""

    min_sessions: int = Field(default=10, ge=1)
    min_days: int = Field(default=3, ge=1)
    max_failures: int = Field(default=3, ge=0)


class ProbationPhaseConfig(BaseModel):
    """Configuration for PROBATION phase of model audition."""

    min_sessions: int = Field(default=25, ge=1)
    min_days: int = Field(default=7, ge=1)
    max_failures: int = Field(default=5, ge=0)


class EvaluationPhaseConfig(BaseModel):
    """Configuration for EVALUATION phase of model audition."""

    min_sessions: int = Field(default=50, ge=1)
    min_quality_percentile: float = Field(default=0.75, ge=0.0, le=1.0)


class QuarantinePhaseConfig(BaseModel):
    """Configuration for QUARANTINE phase of model audition."""

    cooldown_hours: int = Field(default=24, ge=1, le=168)


class AuditionConfig(BaseModel):
    """Configuration for Model Audition Mechanism (ADR-029).

    Controls the volume-based audition process for newly discovered models.
    New models progress through states: SHADOW → PROBATION → EVALUATION → FULL

    Attributes:
        enabled: Whether audition mechanism is active (default: True)
        max_audition_seats: Maximum audition models per council session (default: 1)
        shadow: SHADOW phase configuration
        probation: PROBATION phase configuration
        evaluation: EVALUATION phase configuration
        quarantine: QUARANTINE phase configuration
        store_path: Path to audition status JSONL file
    """

    enabled: bool = True
    max_audition_seats: int = Field(default=1, ge=0, le=4)
    shadow: ShadowPhaseConfig = Field(default_factory=ShadowPhaseConfig)
    probation: ProbationPhaseConfig = Field(default_factory=ProbationPhaseConfig)
    evaluation: EvaluationPhaseConfig = Field(default_factory=EvaluationPhaseConfig)
    quarantine: QuarantinePhaseConfig = Field(default_factory=QuarantinePhaseConfig)
    store_path: str = "${HOME}/.llm-council/audition_status.jsonl"


class ModelIntelligenceConfig(BaseModel):
    """Configuration for Model Intelligence Layer (ADR-026).

    Controls dynamic model metadata fetching, caching, and selection.
    Disabled by default (opt-in via LLM_COUNCIL_MODEL_INTELLIGENCE=true).
    """

    enabled: bool = False  # Opt-in; requires API connectivity
    refresh: ModelIntelligenceRefreshConfig = Field(default_factory=ModelIntelligenceRefreshConfig)
    selection: ModelIntelligenceSelectionConfig = Field(
        default_factory=ModelIntelligenceSelectionConfig
    )
    anti_herding: AntiHerdingConfig = Field(default_factory=AntiHerdingConfig)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)  # ADR-030
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)  # ADR-030
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)  # ADR-028
    reasoning: ReasoningOptimizationConfig = Field(default_factory=ReasoningOptimizationConfig)
    performance_tracker: PerformanceTrackerConfig = Field(default_factory=PerformanceTrackerConfig)
    audition: AuditionConfig = Field(default_factory=AuditionConfig)  # ADR-029


class MetricsConfig(BaseModel):
    """Configuration for external metrics export (ADR-030).

    Bridges internal LayerEvents to external metrics backends (StatsD, Prometheus)
    for observability dashboards. Disabled by default - opt-in via config or env var.
    """

    enabled: bool = False  # Opt-in; requires metrics backend
    backend: Literal["none", "statsd", "prometheus"] = "none"
    statsd_host: str = "localhost"
    statsd_port: int = Field(default=8125, ge=1, le=65535)
    statsd_prefix: str = "llm_council"
    prometheus_port: int = Field(default=9090, ge=1, le=65535)


class ObservabilityConfig(BaseModel):
    """Configuration for observability settings."""

    log_escalations: bool = True
    log_gateway_fallbacks: bool = True
    metrics_enabled: bool = True
    metrics: MetricsConfig = Field(default_factory=MetricsConfig)  # ADR-030


# =============================================================================
# ADR-032: Complete Configuration Migration
# =============================================================================


class SecretsConfig(BaseModel):
    """Metadata about required secrets (ADR-032).

    Note: Does NOT contain actual secrets or resolution logic.
    Use get_api_key() helper for resolution.
    """

    required_providers: List[str] = Field(
        default_factory=lambda: ["openrouter"],
        description="Providers that require API keys",
    )
    keychain_service: str = Field(
        default="llm-council",
        description="macOS Keychain service name",
    )


class CouncilConfig(BaseModel):
    """Core council behavior configuration (ADR-032)."""

    model_config = {"populate_by_name": True}

    # #690: the default is the default tier's pool, not a fourth hand-kept
    # copy of it. When these two disagreed, `council_health_check` emitted a
    # config warning on every clean install — a drift detector that fires by
    # default is one people learn to ignore.
    models: ModelList = Field(
        default_factory=lambda: default_pool_models()[TierConfig().default],
        alias="LLM_COUNCIL_MODELS",
    )
    # #725: None=per tier
    chairman: Optional[str] = Field(default=None, alias="LLM_COUNCIL_CHAIRMAN")
    chairman_disabled: bool = Field(
        default=False,
        alias="LLM_COUNCIL_CHAIRMAN_DISABLED",
    )
    synthesis_mode: Literal["consensus", "debate"] = Field(
        default="consensus",
        alias="LLM_COUNCIL_MODE",
    )
    exclude_self_votes: bool = Field(
        default=True,
        alias="LLM_COUNCIL_EXCLUDE_SELF_VOTES",
    )
    style_normalization: Union[bool, Literal["auto"]] = Field(
        default=False,
        alias="LLM_COUNCIL_STYLE_NORMALIZATION",
    )
    normalizer_model: str = Field(
        default="google/gemini-3.5-flash-lite",
        alias="LLM_COUNCIL_NORMALIZER_MODEL",
    )
    max_reviewers: Optional[int] = Field(
        default=None,
        alias="LLM_COUNCIL_MAX_REVIEWERS",
    )


class TierTimeoutConfig(BaseModel):
    """Timeout configuration for a single tier (ADR-032)."""

    total: int = Field(ge=1000, description="Total timeout in ms")
    per_model: int = Field(ge=500, description="Per-model timeout in ms")


class TimeoutsConfig(BaseModel):
    """Tier-sovereign timeout configuration (ADR-022/ADR-032).

    All timeout values are in milliseconds.
    """

    model_config = {"populate_by_name": True}

    quick: TierTimeoutConfig = Field(
        default_factory=lambda: TierTimeoutConfig(total=30000, per_model=20000)
    )
    balanced: TierTimeoutConfig = Field(
        default_factory=lambda: TierTimeoutConfig(total=90000, per_model=45000)
    )
    high: TierTimeoutConfig = Field(
        default_factory=lambda: TierTimeoutConfig(total=180000, per_model=90000)
    )
    reasoning: TierTimeoutConfig = Field(
        default_factory=lambda: TierTimeoutConfig(total=600000, per_model=300000)
    )
    frontier: TierTimeoutConfig = Field(
        default_factory=lambda: TierTimeoutConfig(total=600000, per_model=300000)
    )
    multiplier: float = Field(
        default=1.0,
        ge=0.1,
        le=10.0,
        alias="LLM_COUNCIL_TIMEOUT_MULTIPLIER",
    )

    def get_timeout(self, tier: str, timeout_type: str = "total") -> int:
        """Get timeout with multiplier applied.

        Args:
            tier: One of quick, balanced, high, reasoning, frontier
            timeout_type: Either "total" or "per_model"

        Returns:
            Timeout in milliseconds with multiplier applied
        """
        tier_config = getattr(self, tier, None)
        if tier_config is None:
            # Fall back to high tier for unknown tiers
            tier_config = self.high
        base = getattr(tier_config, timeout_type, tier_config.total)
        return int(base * self.multiplier)


class CacheConfig(BaseModel):
    """Response caching configuration (ADR-032)."""

    model_config = {"populate_by_name": True}

    enabled: bool = Field(
        default=False,
        alias="LLM_COUNCIL_CACHE",
    )
    ttl_seconds: int = Field(
        default=0,  # 0 = infinite (no expiry)
        ge=0,
        alias="LLM_COUNCIL_CACHE_TTL",
    )
    directory: Path = Field(default_factory=lambda: Path.home() / ".cache" / "llm-council")


class TelemetryConfig(BaseModel):
    """Opt-in telemetry configuration (ADR-032)."""

    model_config = {"populate_by_name": True}

    level: Literal["off", "anonymous", "debug"] = Field(
        default="off",
        alias="LLM_COUNCIL_TELEMETRY",
    )
    endpoint: str = Field(default="https://ingest.llmcouncil.ai/v1/events")

    @property
    def enabled(self) -> bool:
        """Convenience property for checking if telemetry is on."""
        return self.level != "off"


# =============================================================================
# ADR-031: EvaluationConfig (Rubric, Safety, Bias)
# =============================================================================


class RubricConfig(BaseModel):
    """Rubric-based multi-dimensional scoring (ADR-016/ADR-031).

    Controls structured rubric evaluation with weighted dimensions.
    Weights must sum to 1.0 and include all 5 dimensions.
    """

    model_config = {"populate_by_name": True}

    enabled: bool = Field(default=False, validation_alias="RUBRIC_SCORING_ENABLED")
    accuracy_ceiling_enabled: bool = Field(
        default=True, validation_alias="ACCURACY_CEILING_ENABLED"
    )
    # #592: the rubric criteria are otherwise listed in the same order for
    # every reviewer of every run, so any position preference a judge has
    # applies systematically rather than averaging out. Default OFF — flag-off
    # renders a byte-identical prompt (pinned by test).
    randomize_dimension_order: bool = Field(
        default=False, validation_alias="RUBRIC_RANDOMIZE_DIMENSION_ORDER"
    )
    weights: Dict[str, float] = Field(
        default_factory=lambda: {
            "accuracy": 0.35,
            "relevance": 0.10,
            "completeness": 0.20,
            "conciseness": 0.15,
            "clarity": 0.20,
        }
    )

    @field_validator("weights")
    @classmethod
    def validate_weights(cls, v: Dict[str, float]) -> Dict[str, float]:
        """Validate rubric weights: non-negative, sum to 1.0, all dimensions present."""
        if not v:
            return v

        # Check for negative weights
        if any(x < 0 for x in v.values()):
            raise ValueError("Weights cannot be negative")

        # Check sum equals 1.0 (within tolerance)
        weight_sum = sum(v.values())
        if abs(weight_sum - 1.0) > 0.01:
            raise ValueError(f"Weights must sum to 1.0, got {weight_sum}")

        # Check all required dimensions present
        required = {"accuracy", "relevance", "completeness", "conciseness", "clarity"}
        if not required.issubset(v.keys()):
            missing = required - set(v.keys())
            raise ValueError(f"Weights must include all dimensions: {required}. Missing: {missing}")

        return v


class SafetyConfig(BaseModel):
    """Safety gate for harmful content detection (ADR-016/ADR-031).

    When enabled, caps scores for responses that fail safety checks.
    """

    model_config = {"populate_by_name": True}

    enabled: bool = Field(default=False, validation_alias="SAFETY_GATE_ENABLED")
    score_cap: float = Field(default=0.0, ge=0.0, le=1.0)


class BiasConfig(BaseModel):
    """Per-session and cross-session bias auditing (ADR-015/018/ADR-031).

    Controls bias detection and persistence for evaluator calibration.
    """

    model_config = {"populate_by_name": True}

    audit_enabled: bool = Field(default=False, validation_alias="BIAS_AUDIT_ENABLED")
    persistence_enabled: bool = Field(default=False, validation_alias="BIAS_PERSISTENCE_ENABLED")
    store_path: str = Field(default="data/bias_metrics.jsonl")
    consent_level: Literal["OFF", "LOCAL_ONLY", "ANONYMOUS", "ENHANCED", "RESEARCH"] = "LOCAL_ONLY"
    length_correlation_threshold: float = Field(
        default=0.3, ge=0.0, le=1.0
    )  # |r| above this = bias
    position_variance_threshold: float = Field(
        default=0.5, ge=0.0
    )  # Match original config.py default


class EvaluationConfig(BaseModel):
    """Evaluation-time configuration for scoring, safety, and bias (ADR-031).

    Container for all evaluation-related settings migrated from config.py.
    """

    rubric: RubricConfig = Field(default_factory=RubricConfig)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    bias: BiasConfig = Field(default_factory=BiasConfig)


# =============================================================================
# Main Unified Configuration
# =============================================================================


class UnifiedConfig(BaseModel):
    """Unified configuration for LLM Council (ADR-024).

    This consolidates settings from ADR-020, ADR-022, ADR-023, and ADR-026 into
    a single configuration object with YAML file support.
    """

    # Allow fields starting with "model_" (Pydantic v2 reserves this prefix by default)
    model_config = ConfigDict(protected_namespaces=())

    tiers: TierConfig = Field(default_factory=TierConfig)
    triage: TriageConfig = Field(default_factory=TriageConfig)
    gateways: GatewayConfig = Field(default_factory=GatewayConfig)
    credentials: CredentialsConfig = Field(default_factory=CredentialsConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    webhooks: WebhookConfig = Field(default_factory=WebhookConfig)
    model_intelligence: ModelIntelligenceConfig = Field(default_factory=ModelIntelligenceConfig)
    frontier: FrontierConfig = Field(default_factory=FrontierConfig)  # ADR-027
    evaluation: EvaluationConfig = Field(default_factory=EvaluationConfig)  # ADR-031
    # ADR-032: Complete Configuration Migration
    secrets: SecretsConfig = Field(default_factory=SecretsConfig)
    council: CouncilConfig = Field(default_factory=CouncilConfig)
    timeouts: TimeoutsConfig = Field(default_factory=TimeoutsConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)

    def get_tier_contract(self, tier: str) -> TierContract:
        """Get TierContract for a specific tier.

        Args:
            tier: One of quick, balanced, high, reasoning

        Returns:
            TierContract with tier-specific settings
        """
        # Use the existing create_tier_contract which pulls from config
        return create_tier_contract(tier)

    def get_gateway_for_model(self, model: str) -> str:
        """Get the gateway to use for a specific model.

        Args:
            model: Model identifier (e.g., "anthropic/claude-3-5-sonnet-20241022")

        Returns:
            Gateway name (openrouter, requesty, or direct)
        """
        # Check model routing patterns
        for pattern, gateway in self.gateways.model_routing.items():
            if fnmatch.fnmatch(model, pattern):
                return gateway
        # Fall back to default
        return self.gateways.default

    def get_fallback_chain(self) -> List[str]:
        """Get the gateway fallback chain.

        Returns:
            List of gateway names in fallback order
        """
        if self.gateways.fallback.enabled:
            return self.gateways.fallback.chain
        return [self.gateways.default]

    def to_yaml(self) -> str:
        """Serialize configuration to YAML string.

        Returns:
            YAML representation of the configuration
        """
        config_dict = {"council": self.to_dict()}
        return yaml.dump(config_dict, default_flow_style=False, sort_keys=False)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize configuration to dictionary.

        Returns:
            Dictionary representation of the configuration
        """
        return self.model_dump(exclude_none=True)
