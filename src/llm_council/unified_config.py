"""Unified YAML Configuration for LLM Council (ADR-024 Phase 2).

This module provides a unified configuration system that consolidates settings from:
- ADR-020: Query Triage & Model Selection (Layer 2)
- ADR-022: Tiered Model Selection (Layer 1)
- ADR-023: Multi-Router Gateway Support (Layer 4)

Configuration Priority: YAML > Environment Variables > Defaults

Two YAML shapes are supported (#591). Neither is deprecated; they are told
apart exactly, because UnifiedConfig and CouncilConfig field names are disjoint.

**Flat** — sections at the top level, with ``council:`` holding council fields.
This is the shape ``llm_council.yaml.example`` ships:

    council:
      models: [openai/gpt-5.6-sol, anthropic/claude-opus-5]
      chairman: anthropic/claude-opus-5
    tiers:
      default: high
    gateways:
      default: openrouter

**Envelope** — a single top-level ``council:`` key wrapping the sections. This
is the shape this repo's own ``llm_council.yaml`` uses:

    council:
      tiers:
        default: high
        pools:
          quick:
            models: [google/gemini-3.5-flash-lite, anthropic/claude-haiku-4.5]
            timeout_seconds: 30
      triage:
        enabled: false
        wildcard:
          enabled: true
      gateways:
        default: openrouter
        fallback:
          enabled: true
          chain: [openrouter, requesty, direct]

To set council models under the envelope shape, nest an inner ``council:``
(``council: {council: {models: [...]}}``).

Unrecognised top-level keys are logged as warnings rather than dropped in
silence, and raise under ``load_config(..., strict=True)``.
"""

import fnmatch
import json
import logging
import os
import re
from contextvars import ContextVar
from dataclasses import field
from pathlib import Path
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

import yaml
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

from .default_pools import TIER_NAMES, default_pool_models, default_pools
from .tier_contract import TierContract, create_tier_contract

logger = logging.getLogger(__name__)


# =============================================================================
# Request-Scoped API Key Context (Security Fix for Async Race Condition)
# =============================================================================
# This ContextVar provides async-safe, request-scoped API key storage.
# Unlike os.environ which is global and causes race conditions in async handlers,
# ContextVar is automatically scoped to the current async context.
#
# Usage in HTTP handlers:
#     _request_api_key.set({"openrouter": user_provided_key})
#     try:
#         await run_full_council(...)
#     finally:
#         _request_api_key.set({})  # Clear after request

_request_api_key: ContextVar[Dict[str, str]] = ContextVar("request_api_key", default={})


def set_request_api_key(provider: str, key: str) -> None:
    """Set a request-scoped API key for the current async context.

    This is async-safe and does not affect other concurrent requests.

    Args:
        provider: Provider name (e.g., "openrouter", "anthropic", "openai")
        key: The API key to use for this request
    """
    current = _request_api_key.get().copy()
    current[provider] = key
    _request_api_key.set(current)


def clear_request_api_keys() -> None:
    """Clear all request-scoped API keys for the current async context."""
    _request_api_key.set({})


def get_request_api_key(provider: str) -> Optional[str]:
    """Get a request-scoped API key if set.

    Args:
        provider: Provider name (e.g., "openrouter")

    Returns:
        The request-scoped API key, or None if not set
    """
    return _request_api_key.get().get(provider)

# =============================================================================
# Configuration models (#720)
# =============================================================================
# The Pydantic models live in config_models.py so both files fit a council
# review. They are re-exported here: this module stays the import surface.
from .config_models import (  # noqa: E402,F401
    AntiHerdingConfig,
    AuditionConfig,
    BiasConfig,
    CacheConfig,
    CircuitBreakerConfig,
    ComplexityClassificationConfig,
    CouncilConfig,
    CredentialsConfig,
    DiscoveryConfig,
    DiscoveryProviderConfig,
    DomainOverridesConfig,
    EscalationConfig,
    EvaluationConfig,
    EvaluationPhaseConfig,
    FallbackConfig,
    FastPathConfig,
    FrontierConfig,
    GatewayConfig,
    GatewayProviderConfig,
    GraduationConfig,
    MetricsConfig,
    ModelIntelligenceConfig,
    ModelIntelligenceRefreshConfig,
    ModelIntelligenceSelectionConfig,
    ModelList,
    ObservabilityConfig,
    OllamaProviderConfig,
    PerformanceTrackerConfig,
    ProbationPhaseConfig,
    PromptOptimizationConfig,
    QuarantinePhaseConfig,
    ReasoningEffortByTierConfig,
    ReasoningOptimizationConfig,
    ReasoningStageConfig,
    RubricConfig,
    SafetyConfig,
    ScoringConfig,
    SecretsConfig,
    ShadowPhaseConfig,
    TelemetryConfig,
    TierConfig,
    TierPoolConfig,
    TierTimeoutConfig,
    TimeoutsConfig,
    TriageConfig,
    UnifiedConfig,
    WebhookConfig,
    WildcardConfig,
    parse_model_list,
)


# =============================================================================
# Configuration Loading Functions
# =============================================================================


def _substitute_env_vars(value: Any) -> Any:
    """Recursively substitute environment variables in configuration values.

    Supports ${VAR_NAME} syntax.
    """
    if isinstance(value, str):
        # Find all ${VAR_NAME} patterns
        pattern = r"\$\{([^}]+)\}"
        matches = re.findall(pattern, value)
        for var_name in matches:
            env_value = os.getenv(var_name, "")
            value = value.replace(f"${{{var_name}}}", env_value)
        return value
    elif isinstance(value, dict):
        return {k: _substitute_env_vars(v) for k, v in value.items()}
    elif isinstance(value, list):
        return [_substitute_env_vars(item) for item in value]
    return value


def _merge_dicts(base: Dict, override: Dict) -> Dict:
    """Deep merge two dictionaries, with override taking precedence."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_dicts(result[key], value)
        else:
            result[key] = value
    return result


def _normalize_config_shape(
    raw_config: Dict[str, Any], strict: bool = False
) -> Dict[str, Any]:
    """Resolve a parsed YAML mapping to ``UnifiedConfig`` keyword shape (#591).

    Two shapes exist in the wild, and this repo ships one of each:

    * **envelope** — one top-level ``council:`` key wrapping UnifiedConfig
      sections, e.g. ``council: {tiers: ..., gateways: ...}``. Documented in
      this module's docstring and used by this repo's own ``llm_council.yaml``.
    * **flat** — ``council:`` is a *sibling* of the other sections and holds
      ``CouncilConfig`` fields, e.g. ``council: {models: ...}`` next to a
      top-level ``tiers:``. Used by ``llm_council.yaml.example``, the template
      users are told to copy.

    Previously only the envelope was honoured (``UnifiedConfig(**raw["council"])``),
    so every flat config was almost entirely discarded: sibling sections were
    never read, and ``council:``'s own contents were dropped by pydantic
    ``extra="ignore"`` because ``models``/``chairman`` are not UnifiedConfig
    fields. No error, no warning — the hardcoded defaults silently applied.

    Detection is exact rather than heuristic: ``UnifiedConfig`` and
    ``CouncilConfig`` field names are disjoint sets, so the keys under
    ``council:`` identify the shape unambiguously. That invariant is
    load-bearing and pinned by
    ``TestConfigShapeNoSilentLoss::test_unified_and_council_field_names_stay_disjoint``.
    Both shapes remain supported — neither is deprecated, since both are
    documented.

    Nothing is ever dropped to make a shape fit. An envelope carrying council
    fields, or sitting beside top-level siblings, is split and merged rather
    than truncated; a mixed ``council:`` block warns (and raises under
    ``strict``) but still applies both halves.
    """
    council_section = raw_config.get("council")
    if not isinstance(council_section, dict) or not council_section:
        return raw_config

    unified_fields = set(UnifiedConfig.model_fields)
    council_fields = set(CouncilConfig.model_fields)
    section_keys = {k for k in council_section if k in unified_fields}

    if not section_keys:
        # Flat shape: `council:` holds CouncilConfig fields. Anything in there
        # that neither model claims still has to be reported — `CouncilConfig`
        # inherits pydantic's `extra="ignore"`, so it would otherwise be eaten
        # in silence, and this branch never reaches the top-level key check.
        unknown_in_council = sorted(set(council_section) - council_fields - unified_fields)
        if unknown_in_council:
            message = (
                "Unknown key(s) under 'council:' ignored: "
                f"{', '.join(unknown_in_council)}. "
                f"Valid council fields: {', '.join(sorted(council_fields))}."
            )
            if strict:
                raise ValueError(message)
            logger.warning(message)
        return raw_config

    # `council:` names at least one UnifiedConfig section, so it is an
    # envelope. Split rather than unwrap wholesale: an envelope may also carry
    # CouncilConfig fields, and the file may carry top-level siblings. Dropping
    # either half is the exact silent-loss failure this function exists to end.
    #
    # Classification is three-way, not binary. A key that belongs to neither
    # model is *unknown*, not a council field — burying it in `council:` would
    # hand it to CouncilConfig's extra="ignore" and drop it in silence, the very
    # bug being fixed. Unknown keys are lifted to the top level instead, so
    # _check_unknown_top_level_keys names them.
    siblings = {k: v for k, v in raw_config.items() if k != "council"}
    envelope = {k: v for k, v in council_section.items() if k in unified_fields}
    council_fields_inside = {
        k: v for k, v in council_section.items() if k in council_fields
    }
    unknown_inside = {
        k: v
        for k, v in council_section.items()
        if k not in unified_fields and k not in council_fields
    }

    if council_fields_inside:
        # Mixed shape. Salvage both halves, but this is malformed enough to be
        # worth saying out loud — and to hard-fail under strict.
        message = (
            "Ambiguous config: the 'council:' section mixes UnifiedConfig "
            f"section names ({', '.join(sorted(envelope))}) with council "
            f"fields ({', '.join(sorted(council_fields_inside))}). Both halves "
            "were applied; move the section names to the top level to remove "
            "the ambiguity."
        )
        if strict:
            raise ValueError(message)
        logger.warning(message)

        # Preserve the council half. If the envelope also carried an explicit
        # inner `council:` block, that one is more specific and wins per key.
        inner = envelope.get("council")
        if isinstance(inner, dict):
            envelope["council"] = {**council_fields_inside, **inner}
        else:
            envelope["council"] = council_fields_inside

    # Any key defined in two places loses one of its values on merge, so say so
    # — including for unknown keys, which are dropped later but should not also
    # disappear from the report that names them.
    overlapping = sorted(set(siblings) & (set(envelope) | set(unknown_inside)))
    if overlapping:
        logger.warning(
            "Config key(s) %s appear both at the top level and inside the "
            "'council:' envelope; the 'council:' values win.",
            ", ".join(overlapping),
        )

    # Envelope wins on conflict: it is the more deeply-qualified location.
    # Unknown keys ride along at the top level so they get reported, not buried.
    return {**siblings, **unknown_inside, **envelope}


def _check_unknown_top_level_keys(config_dict: Dict[str, Any], strict: bool = False) -> None:
    """Surface top-level config keys that ``UnifiedConfig`` would discard (#591).

    Pydantic's default ``extra="ignore"`` is what turned every shape mismatch
    and key typo into a silent no-op. This does not change that behaviour
    (making it ``extra="forbid"`` would be a breaking change for anyone whose
    config carries an unrecognised section today) — it makes it *audible*, and
    hard-fails only under ``strict=True``, which already means "raise instead
    of falling back to defaults".

    Scope: this checks the top level. ``_normalize_config_shape`` separately
    reports unknown keys sitting inside a ``council:`` block, so both levels
    that #591 touches are covered. Unknown keys nested deeper inside other
    sections are still dropped quietly — full recursive validation is
    deliberately out of scope.
    """
    unknown = sorted(set(config_dict) - set(UnifiedConfig.model_fields))
    if not unknown:
        return

    message = (
        f"Unknown top-level configuration key(s) ignored: {', '.join(unknown)}. "
        f"Valid sections: {', '.join(sorted(UnifiedConfig.model_fields))}."
    )
    if strict:
        raise ValueError(message)
    logger.warning(message)


def load_config(
    config_path: Optional[Path] = None,
    strict: bool = False,
) -> UnifiedConfig:
    """Load configuration from YAML file.

    Args:
        config_path: Path to YAML configuration file. If None, uses defaults.
        strict: If True, raise ValueError on validation errors. If False,
                fall back to defaults on errors.

    Returns:
        UnifiedConfig object

    Raises:
        ValueError: If strict=True and configuration is invalid
    """
    if config_path is None or not config_path.exists():
        return UnifiedConfig()

    try:
        with open(config_path, "r") as f:
            raw_config = yaml.safe_load(f)

        if raw_config is None:
            return UnifiedConfig()

        # Substitute environment variables
        raw_config = _substitute_env_vars(raw_config)

        # #591: resolve which of the two shipped YAML shapes this is, then
        # surface anything that would otherwise be dropped in silence.
        config_dict = _normalize_config_shape(raw_config, strict=strict)
        _check_unknown_top_level_keys(config_dict, strict=strict)

        # Build config from YAML
        return UnifiedConfig(**config_dict)

    except yaml.YAMLError as e:
        if strict:
            raise ValueError(f"Invalid YAML: {e}")
        return UnifiedConfig()
    except Exception as e:
        if strict:
            raise ValueError(f"Configuration error: {e}")
        return UnifiedConfig()


def _find_config_file() -> Optional[Path]:
    """Find configuration file in standard locations.

    Search order:
    1. LLM_COUNCIL_CONFIG environment variable
    2. ./llm_council.yaml (current directory)
    3. ~/.config/llm-council/llm_council.yaml
    """
    # Check env var first
    env_path = os.getenv("LLM_COUNCIL_CONFIG")
    if env_path:
        path = Path(env_path)
        if path.exists():
            return path

    # Check current directory
    cwd_path = Path.cwd() / "llm_council.yaml"
    if cwd_path.exists():
        return cwd_path

    # Check home directory
    home_path = Path.home() / ".config" / "llm-council" / "llm_council.yaml"
    if home_path.exists():
        return home_path

    return None


def _apply_env_overrides(config: UnifiedConfig) -> UnifiedConfig:
    """Apply environment variable overrides to configuration.

    Environment variables take precedence over YAML configuration.
    """
    # Copy config data
    config_dict = config.to_dict()

    # Tier overrides
    tier_env = os.getenv("LLM_COUNCIL_DEFAULT_TIER")
    if tier_env:
        config_dict.setdefault("tiers", {})["default"] = tier_env

    # Per-tier model overrides
    for tier in ["quick", "balanced", "high", "reasoning"]:
        models_env = os.getenv(f"LLM_COUNCIL_MODELS_{tier.upper()}")
        if models_env:
            models = [m.strip() for m in models_env.split(",")]
            config_dict.setdefault("tiers", {}).setdefault("pools", {}).setdefault(tier, {})[
                "models"
            ] = models

    # Gateway overrides
    gateway_env = os.getenv("LLM_COUNCIL_DEFAULT_GATEWAY")
    if gateway_env:
        config_dict.setdefault("gateways", {})["default"] = gateway_env

    # Triage overrides
    triage_env = os.getenv("LLM_COUNCIL_TRIAGE_ENABLED")
    if triage_env:
        config_dict.setdefault("triage", {})["enabled"] = triage_env.lower() in ("true", "1", "yes")

    # Wildcard override
    wildcard_env = os.getenv("LLM_COUNCIL_WILDCARD_ENABLED")
    if wildcard_env:
        config_dict.setdefault("triage", {}).setdefault("wildcard", {})["enabled"] = (
            wildcard_env.lower() in ("true", "1", "yes")
        )

    # Prompt optimization override
    prompt_opt_env = os.getenv("LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED")
    if prompt_opt_env:
        config_dict.setdefault("triage", {}).setdefault("prompt_optimization", {})["enabled"] = (
            prompt_opt_env.lower() in ("true", "1", "yes")
        )

    # Gateway fallback chain
    fallback_env = os.getenv("LLM_COUNCIL_GATEWAY_FALLBACK_CHAIN")
    if fallback_env:
        chain = [g.strip() for g in fallback_env.split(",")]
        config_dict.setdefault("gateways", {}).setdefault("fallback", {})["chain"] = chain

    # Credential overrides (always from env for security)
    for cred_name in ["openrouter", "requesty", "anthropic", "openai", "google"]:
        env_var = f"{cred_name.upper()}_API_KEY"
        if os.getenv(env_var):
            config_dict.setdefault("credentials", {})[cred_name] = os.getenv(env_var)

    not_diamond_key = os.getenv("NOT_DIAMOND_API_KEY")
    if not_diamond_key:
        config_dict.setdefault("credentials", {})["not_diamond"] = not_diamond_key

    # Ollama overrides (ADR-025a)
    ollama_base_url = os.getenv("LLM_COUNCIL_OLLAMA_BASE_URL")
    if ollama_base_url:
        config_dict.setdefault("gateways", {}).setdefault("providers", {}).setdefault("ollama", {})[
            "base_url"
        ] = ollama_base_url
    ollama_timeout = os.getenv("LLM_COUNCIL_OLLAMA_TIMEOUT")
    if ollama_timeout:
        config_dict.setdefault("gateways", {}).setdefault("providers", {}).setdefault("ollama", {})[
            "timeout_seconds"
        ] = float(ollama_timeout)

    # Webhook overrides (ADR-025a). #741: HTTPS_ONLY fails safe — only an
    # explicit false-y value turns it off.
    wh = config_dict.setdefault("webhooks", {})
    if v := os.getenv("LLM_COUNCIL_WEBHOOKS_ENABLED"):
        wh["enabled"] = v.lower() in ("true", "1", "yes")
    if v := os.getenv("LLM_COUNCIL_WEBHOOK_HTTPS_ONLY"):
        wh["https_only"] = v.strip().lower() not in ("false", "0", "no", "off")
    if v := os.getenv("LLM_COUNCIL_WEBHOOK_TIMEOUT"):
        wh["timeout_seconds"] = float(v)
    if v := os.getenv("LLM_COUNCIL_WEBHOOK_RETRIES"):
        wh["max_retries"] = int(v)

    # Model Intelligence overrides (ADR-026)
    model_intelligence_enabled = os.getenv("LLM_COUNCIL_MODEL_INTELLIGENCE")
    if model_intelligence_enabled:
        config_dict.setdefault("model_intelligence", {})["enabled"] = (
            model_intelligence_enabled.lower() in ("true", "1", "yes")
        )

    # Reasoning optimization overrides (ADR-026 Phase 2)
    reasoning_enabled = os.getenv("LLM_COUNCIL_REASONING_ENABLED")
    if reasoning_enabled:
        config_dict.setdefault("model_intelligence", {}).setdefault("reasoning", {})["enabled"] = (
            reasoning_enabled.lower() in ("true", "1", "yes")
        )

    # Scoring overrides (ADR-030)
    cost_scale = os.getenv("LLM_COUNCIL_COST_SCALE")
    if cost_scale and cost_scale.lower() in ("linear", "log_ratio", "exponential"):
        config_dict.setdefault("model_intelligence", {}).setdefault("scoring", {})["cost_scale"] = (
            cost_scale.lower()
        )

    # Circuit breaker overrides (ADR-030)
    circuit_breaker_enabled = os.getenv("LLM_COUNCIL_CIRCUIT_BREAKER")
    if circuit_breaker_enabled:
        config_dict.setdefault("model_intelligence", {}).setdefault("circuit_breaker", {})[
            "enabled"
        ] = circuit_breaker_enabled.lower() in ("true", "1", "yes")

    circuit_threshold = os.getenv("LLM_COUNCIL_CIRCUIT_THRESHOLD")
    if circuit_threshold:
        config_dict.setdefault("model_intelligence", {}).setdefault("circuit_breaker", {})[
            "failure_threshold"
        ] = float(circuit_threshold)

    circuit_min_requests = os.getenv("LLM_COUNCIL_CIRCUIT_MIN_REQUESTS")
    if circuit_min_requests:
        config_dict.setdefault("model_intelligence", {}).setdefault("circuit_breaker", {})[
            "min_requests"
        ] = int(circuit_min_requests)

    # Discovery overrides (ADR-028)
    discovery_enabled = os.getenv("LLM_COUNCIL_DISCOVERY_ENABLED")
    if discovery_enabled:
        config_dict.setdefault("model_intelligence", {}).setdefault("discovery", {})["enabled"] = (
            discovery_enabled.lower() in ("true", "1", "yes")
        )

    discovery_interval = os.getenv("LLM_COUNCIL_DISCOVERY_INTERVAL")
    if discovery_interval:
        config_dict.setdefault("model_intelligence", {}).setdefault("discovery", {})[
            "refresh_interval_seconds"
        ] = int(discovery_interval)

    discovery_min_candidates = os.getenv("LLM_COUNCIL_DISCOVERY_MIN_CANDIDATES")
    if discovery_min_candidates:
        config_dict.setdefault("model_intelligence", {}).setdefault("discovery", {})[
            "min_candidates_per_tier"
        ] = int(discovery_min_candidates)

    # Metrics overrides (ADR-030)
    metrics_enabled = os.getenv("LLM_COUNCIL_METRICS_ENABLED")
    if metrics_enabled:
        config_dict.setdefault("observability", {}).setdefault("metrics", {})["enabled"] = (
            metrics_enabled.lower() in ("true", "1", "yes")
        )

    metrics_backend = os.getenv("LLM_COUNCIL_METRICS_BACKEND")
    if metrics_backend and metrics_backend.lower() in ("none", "statsd", "prometheus"):
        config_dict.setdefault("observability", {}).setdefault("metrics", {})["backend"] = (
            metrics_backend.lower()
        )

    statsd_host = os.getenv("LLM_COUNCIL_STATSD_HOST")
    if statsd_host:
        config_dict.setdefault("observability", {}).setdefault("metrics", {})["statsd_host"] = (
            statsd_host
        )

    statsd_port = os.getenv("LLM_COUNCIL_STATSD_PORT")
    if statsd_port:
        config_dict.setdefault("observability", {}).setdefault("metrics", {})["statsd_port"] = int(
            statsd_port
        )

    # Audition overrides (ADR-029)
    audition_enabled = os.getenv("LLM_COUNCIL_AUDITION_ENABLED")
    if audition_enabled:
        config_dict.setdefault("model_intelligence", {}).setdefault("audition", {})["enabled"] = (
            audition_enabled.lower() in ("true", "1", "yes")
        )

    audition_max_seats = os.getenv("LLM_COUNCIL_AUDITION_MAX_SEATS")
    if audition_max_seats:
        config_dict.setdefault("model_intelligence", {}).setdefault("audition", {})[
            "max_audition_seats"
        ] = int(audition_max_seats)

    audition_shadow_sessions = os.getenv("LLM_COUNCIL_AUDITION_SHADOW_SESSIONS")
    if audition_shadow_sessions:
        config_dict.setdefault("model_intelligence", {}).setdefault("audition", {}).setdefault(
            "shadow", {}
        )["min_sessions"] = int(audition_shadow_sessions)

    audition_eval_sessions = os.getenv("LLM_COUNCIL_AUDITION_EVAL_SESSIONS")
    if audition_eval_sessions:
        config_dict.setdefault("model_intelligence", {}).setdefault("audition", {}).setdefault(
            "evaluation", {}
        )["min_sessions"] = int(audition_eval_sessions)

    # Evaluation overrides (ADR-031)
    rubric_enabled = os.getenv("RUBRIC_SCORING_ENABLED")
    if rubric_enabled:
        config_dict.setdefault("evaluation", {}).setdefault("rubric", {})["enabled"] = (
            rubric_enabled.lower() in ("true", "1", "yes")
        )

    accuracy_ceiling_enabled = os.getenv("ACCURACY_CEILING_ENABLED")
    if accuracy_ceiling_enabled:
        config_dict.setdefault("evaluation", {}).setdefault("rubric", {})[
            "accuracy_ceiling_enabled"
        ] = accuracy_ceiling_enabled.lower() in ("true", "1", "yes")

    # #592: rubric criteria order randomization (default off)
    randomize_dimension_order = os.getenv("RUBRIC_RANDOMIZE_DIMENSION_ORDER")
    if randomize_dimension_order:
        config_dict.setdefault("evaluation", {}).setdefault("rubric", {})[
            "randomize_dimension_order"
        ] = randomize_dimension_order.lower() in ("true", "1", "yes")

    safety_enabled = os.getenv("SAFETY_GATE_ENABLED")
    if safety_enabled:
        config_dict.setdefault("evaluation", {}).setdefault("safety", {})["enabled"] = (
            safety_enabled.lower() in ("true", "1", "yes")
        )

    bias_audit_enabled = os.getenv("BIAS_AUDIT_ENABLED")
    if bias_audit_enabled:
        config_dict.setdefault("evaluation", {}).setdefault("bias", {})["audit_enabled"] = (
            bias_audit_enabled.lower() in ("true", "1", "yes")
        )

    bias_persistence_enabled = os.getenv("BIAS_PERSISTENCE_ENABLED")
    if bias_persistence_enabled:
        config_dict.setdefault("evaluation", {}).setdefault("bias", {})["persistence_enabled"] = (
            bias_persistence_enabled.lower() in ("true", "1", "yes")
        )

    # ADR-032: Council configuration overrides
    council_models = os.getenv("LLM_COUNCIL_MODELS")
    if council_models:
        config_dict.setdefault("council", {})["models"] = parse_model_list(council_models)

    council_chairman = os.getenv("LLM_COUNCIL_CHAIRMAN")
    if council_chairman:
        config_dict.setdefault("council", {})["chairman"] = council_chairman

    council_chairman_disabled = os.getenv("LLM_COUNCIL_CHAIRMAN_DISABLED")
    if council_chairman_disabled:
        config_dict.setdefault("council", {})["chairman_disabled"] = (
            council_chairman_disabled.lower() in ("true", "1", "yes")
        )

    council_mode = os.getenv("LLM_COUNCIL_MODE")
    if council_mode:
        config_dict.setdefault("council", {})["synthesis_mode"] = council_mode

    council_exclude_self = os.getenv("LLM_COUNCIL_EXCLUDE_SELF_VOTES")
    if council_exclude_self:
        config_dict.setdefault("council", {})["exclude_self_votes"] = (
            council_exclude_self.lower() in ("true", "1", "yes")
        )

    council_style_norm = os.getenv("LLM_COUNCIL_STYLE_NORMALIZATION")
    if council_style_norm:
        if council_style_norm.lower() == "auto":
            config_dict.setdefault("council", {})["style_normalization"] = "auto"
        else:
            config_dict.setdefault("council", {})["style_normalization"] = (
                council_style_norm.lower() in ("true", "1", "yes")
            )

    council_normalizer = os.getenv("LLM_COUNCIL_NORMALIZER_MODEL")
    if council_normalizer:
        config_dict.setdefault("council", {})["normalizer_model"] = council_normalizer

    council_max_reviewers = os.getenv("LLM_COUNCIL_MAX_REVIEWERS")
    if council_max_reviewers:
        config_dict.setdefault("council", {})["max_reviewers"] = int(council_max_reviewers)

    # ADR-032: Timeout configuration overrides
    timeout_multiplier = os.getenv("LLM_COUNCIL_TIMEOUT_MULTIPLIER")
    if timeout_multiplier:
        config_dict.setdefault("timeouts", {})["multiplier"] = float(timeout_multiplier)

    # ADR-032: Cache configuration overrides
    cache_enabled = os.getenv("LLM_COUNCIL_CACHE")
    if cache_enabled:
        config_dict.setdefault("cache", {})["enabled"] = cache_enabled.lower() in (
            "true",
            "1",
            "yes",
        )

    cache_ttl = os.getenv("LLM_COUNCIL_CACHE_TTL")
    if cache_ttl:
        config_dict.setdefault("cache", {})["ttl_seconds"] = int(cache_ttl)

    cache_dir = os.getenv("LLM_COUNCIL_CACHE_DIR")
    if cache_dir:
        config_dict.setdefault("cache", {})["directory"] = cache_dir

    # ADR-032: Telemetry configuration overrides
    telemetry_level = os.getenv("LLM_COUNCIL_TELEMETRY")
    if telemetry_level and telemetry_level.lower() in ("off", "anonymous", "debug"):
        config_dict.setdefault("telemetry", {})["level"] = telemetry_level.lower()

    telemetry_endpoint = os.getenv("LLM_COUNCIL_TELEMETRY_ENDPOINT")
    if telemetry_endpoint:
        config_dict.setdefault("telemetry", {})["endpoint"] = telemetry_endpoint

    return UnifiedConfig(**config_dict)


def get_effective_config(config_path: Optional[Path] = None) -> UnifiedConfig:
    """Get the effective configuration with all overrides applied.

    Priority: Environment Variables > YAML > Defaults

    Args:
        config_path: Optional explicit path to configuration file.
                    If None, searches standard locations.

    Returns:
        UnifiedConfig with all overrides applied
    """
    # Find config file if not specified
    if config_path is None:
        config_path = _find_config_file()

    # Load from YAML
    config = load_config(config_path)

    # Apply environment variable overrides
    config = _apply_env_overrides(config)

    return config


# =============================================================================
# Global Configuration Instance
# =============================================================================

# Lazy-loaded global config instance
_global_config: Optional[UnifiedConfig] = None


def get_config() -> UnifiedConfig:
    """Get the global configuration instance.

    This function caches the configuration after first load.
    Use reload_config() to force a reload.

    Returns:
        UnifiedConfig instance
    """
    global _global_config
    if _global_config is None:
        _global_config = get_effective_config()
    return _global_config


def reload_config() -> UnifiedConfig:
    """Reload the global configuration from disk.

    Returns:
        Newly loaded UnifiedConfig instance
    """
    global _global_config
    _global_config = get_effective_config()
    return _global_config


# =============================================================================
# ADR-032: Helper Functions
# =============================================================================

# ADR-013: Key source tracking for diagnostics
_key_source: str = "unknown"

# Lazy-loaded keyring module (None means not checked, False means not installed)
keyring: Any = None


def _is_fail_backend() -> bool:
    """Check if keyring is using the fail backend (headless environment).

    Returns:
        True if keyring is unavailable or using fail backend
    """
    global keyring
    if keyring is None:
        try:
            import keyring as kr

            keyring = kr
        except ImportError:
            keyring = False
            return True

    if keyring is False:
        return True

    try:
        from keyring.backends import fail

        return isinstance(keyring.get_keyring(), fail.Keyring)
    except ImportError:
        return False


def _get_api_key_from_keychain(provider: str = "openrouter_api_key") -> Optional[str]:
    """Get API key from system keychain (ADR-013).

    Args:
        provider: The key name to look up (default: openrouter_api_key)

    Returns:
        API key string or None if not found/unavailable
    """
    global keyring
    if keyring is None:
        try:
            import keyring as kr

            keyring = kr
        except ImportError:
            keyring = False
            return None

    if keyring is False:
        return None

    if _is_fail_backend():
        return None

    try:
        config = get_config()
        return keyring.get_password(config.secrets.keychain_service, provider)
    except Exception:
        return None


def get_key_source() -> str:
    """Get the source of the last API key resolution (ADR-013).

    Returns:
        One of: "environment", "keychain", "config_file", "unknown"
    """
    return _key_source


def _get_api_key(provider: str = "openrouter") -> Optional[str]:
    """Internal API key resolution with source tracking (ADR-013).

    This is the internal implementation that tracks key source.
    Use get_api_key() for the public API.

    Priority:
    0. Request-scoped ContextVar (async-safe, for HTTP BYOK)
    1. Environment variable (e.g., OPENROUTER_API_KEY)
    2. macOS Keychain (via keyring library, if available)
    3. User config file (deprecated, emits warning)

    Args:
        provider: Provider name (e.g., "openrouter", "anthropic", "openai")

    Returns:
        API key string or None if not found
    """
    global _key_source

    # 0. Check request-scoped ContextVar first (async-safe for HTTP handlers)
    # This allows per-request API keys without mutating global os.environ
    request_key = get_request_api_key(provider)
    if request_key:
        _key_source = "request_context"
        return request_key

    # Normalize provider name to uppercase for env var lookup
    env_var = f"{provider.upper()}_API_KEY"

    # 1. Check environment variable (includes .env via dotenv)
    key = os.environ.get(env_var)
    if key:
        _key_source = "environment"
        return key

    # 2. Try keychain (if keyring is available)
    keychain_key = _get_api_key_from_keychain(f"{provider}_api_key")
    if keychain_key:
        _key_source = "keychain"
        return keychain_key

    # 3. Try user config (deprecated)
    if _user_config.get(f"{provider}_api_key"):
        _key_source = "config_file"
        # Emit warning unless suppressed
        if not os.environ.get("LLM_COUNCIL_SUPPRESS_WARNINGS"):
            import sys

            print(
                f"Warning: Loading API key from config file is insecure. "
                f"Use environment variables or keychain instead.",
                file=sys.stderr,
            )
        return _user_config[f"{provider}_api_key"]

    _key_source = "unknown"
    return None


# User config for backwards compatibility with config file keys
_user_config: Dict[str, Any] = {}


def get_api_key(provider: str) -> Optional[str]:
    """Resolve API key for provider (ADR-013 resolution chain).

    Priority:
    0. Request-scoped ContextVar (for async-safe BYOK in HTTP handlers)
    1. Environment variable (e.g., OPENROUTER_API_KEY)
    2. macOS Keychain (via keyring library, if available)
    3. None (caller handles missing key)

    Note: dotenv is loaded at module import, so .env vars
    are already in os.environ.

    For HTTP handlers with user-provided keys, use set_request_api_key()
    instead of mutating os.environ to avoid race conditions.

    Args:
        provider: Provider name (e.g., "openrouter", "anthropic", "openai")

    Returns:
        API key string or None if not found
    """
    return _get_api_key(provider)


def dump_effective_config(redact_secrets: bool = True) -> str:
    """Dump the effective configuration as a YAML string.

    Useful for debugging and logging the current configuration state.

    Args:
        redact_secrets: If True, redacts API keys and sensitive values

    Returns:
        YAML string representation of the effective configuration
    """
    config = get_config()
    config_dict = {"council": config.to_dict()}

    if redact_secrets:
        # Redact credentials section
        if "credentials" in config_dict["council"]:
            for key in config_dict["council"]["credentials"]:
                if config_dict["council"]["credentials"][key]:
                    config_dict["council"]["credentials"][key] = "[REDACTED]"

    return yaml.dump(config_dict, default_flow_style=False, sort_keys=False)
