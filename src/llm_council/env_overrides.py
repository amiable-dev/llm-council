"""Environment-variable overrides for the unified configuration (ADR-024/032).

One table row per variable: its name, where it lands in the configuration
dictionary, and how its text is read. `apply` lays the table over a dictionary.
The environment is passed in, so nothing here touches the process.

Priority is environment > YAML file > defaults (ADR-032): `unified_config`
loads the file, dumps it to a dictionary, and calls `apply` on that.

Rules that hold for every row:

- An unset or EMPTY variable is ignored.
- A reader may return `SKIP` to leave the setting alone (an unknown choice).
- A reader may raise: a bad number raises `ValueError` here; a value of the
  right type that the model rejects raises later, when the model is rebuilt.

To add a variable, add a row. `tests/test_characterise_env_overrides.py` fails
until the new variable has recorded cases.
"""

from typing import Any, Callable, Dict, List, Mapping, NamedTuple, Tuple

from .config_models import parse_model_list

#: Returned by a reader to leave the setting as it is.
SKIP: Any = object()

Reader = Callable[[str], Any]


def flag(text: str) -> bool:
    """On for `true`, `1` or `yes` in any case; off for ANYTHING else.

    Not stripped, and not "ignored when unrecognised": `on`, ` true` and
    `garbage` all read as off, and so override a file's `true`.
    """
    return text.lower() in ("true", "1", "yes")


def on_unless_off(text: str) -> bool:
    """The fail-safe flag (#741): off only for an explicit off word."""
    return text.strip().lower() not in ("false", "0", "no", "off")


def one_of(*choices: str) -> Reader:
    """A lowercased choice; an unknown value is skipped, not passed on."""

    def read(text: str) -> Any:
        lowered = text.lower()
        return lowered if lowered in choices else SKIP

    return read


def comma_list(text: str) -> List[str]:
    """Split on commas and strip each item. Empty items are KEPT."""
    return [item.strip() for item in text.split(",")]


def style_normalization(text: str) -> Any:
    """`auto`, or otherwise a flag."""
    return "auto" if text.lower() == "auto" else flag(text)


class Override(NamedTuple):
    name: str
    path: Tuple[str, ...]
    read: Reader


_TIERS = ("quick", "balanced", "high", "reasoning")
_PROVIDERS = ("openrouter", "requesty", "anthropic", "openai", "google")
_MI = "model_intelligence"

OVERRIDES: Tuple[Override, ...] = (
    Override("LLM_COUNCIL_DEFAULT_TIER", ("tiers", "default"), str),
    *(
        Override(
            f"LLM_COUNCIL_MODELS_{tier.upper()}", ("tiers", "pools", tier, "models"), comma_list
        )
        for tier in _TIERS
    ),
    Override("LLM_COUNCIL_DEFAULT_GATEWAY", ("gateways", "default"), str),
    # Triage (ADR-020)
    Override("LLM_COUNCIL_TRIAGE_ENABLED", ("triage", "enabled"), flag),
    Override("LLM_COUNCIL_WILDCARD_ENABLED", ("triage", "wildcard", "enabled"), flag),
    Override(
        "LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED",
        ("triage", "prompt_optimization", "enabled"),
        flag,
    ),
    Override("LLM_COUNCIL_GATEWAY_FALLBACK_CHAIN", ("gateways", "fallback", "chain"), comma_list),
    # Credentials: always from the environment, never the file
    *(Override(f"{p.upper()}_API_KEY", ("credentials", p), str) for p in _PROVIDERS),
    Override("NOT_DIAMOND_API_KEY", ("credentials", "not_diamond"), str),
    # Ollama (ADR-025a)
    Override("LLM_COUNCIL_OLLAMA_BASE_URL", ("gateways", "providers", "ollama", "base_url"), str),
    Override(
        "LLM_COUNCIL_OLLAMA_TIMEOUT",
        ("gateways", "providers", "ollama", "timeout_seconds"),
        float,
    ),
    # Webhooks (ADR-025a)
    Override("LLM_COUNCIL_WEBHOOKS_ENABLED", ("webhooks", "enabled"), flag),
    Override("LLM_COUNCIL_WEBHOOK_HTTPS_ONLY", ("webhooks", "https_only"), on_unless_off),
    Override("LLM_COUNCIL_WEBHOOK_TIMEOUT", ("webhooks", "timeout_seconds"), float),
    Override("LLM_COUNCIL_WEBHOOK_RETRIES", ("webhooks", "max_retries"), int),
    # Model intelligence (ADR-026), scoring and circuit breaker (ADR-030)
    Override("LLM_COUNCIL_MODEL_INTELLIGENCE", (_MI, "enabled"), flag),
    Override("LLM_COUNCIL_REASONING_ENABLED", (_MI, "reasoning", "enabled"), flag),
    # Verify output limit (#834)
    Override("LLM_COUNCIL_VERIFY_OUTPUT_CAP", ("verification", "output_cap", "enabled"), flag),
    Override(
        "LLM_COUNCIL_COST_SCALE",
        (_MI, "scoring", "cost_scale"),
        one_of("linear", "log_ratio", "exponential"),
    ),
    Override("LLM_COUNCIL_CIRCUIT_BREAKER", (_MI, "circuit_breaker", "enabled"), flag),
    Override("LLM_COUNCIL_CIRCUIT_THRESHOLD", (_MI, "circuit_breaker", "failure_threshold"), float),
    Override("LLM_COUNCIL_CIRCUIT_MIN_REQUESTS", (_MI, "circuit_breaker", "min_requests"), int),
    # Discovery (ADR-028)
    Override("LLM_COUNCIL_DISCOVERY_ENABLED", (_MI, "discovery", "enabled"), flag),
    Override("LLM_COUNCIL_DISCOVERY_INTERVAL", (_MI, "discovery", "refresh_interval_seconds"), int),
    Override(
        "LLM_COUNCIL_DISCOVERY_MIN_CANDIDATES",
        (_MI, "discovery", "min_candidates_per_tier"),
        int,
    ),
    # Metrics (ADR-030)
    Override("LLM_COUNCIL_METRICS_ENABLED", ("observability", "metrics", "enabled"), flag),
    Override(
        "LLM_COUNCIL_METRICS_BACKEND",
        ("observability", "metrics", "backend"),
        one_of("none", "statsd", "prometheus"),
    ),
    Override("LLM_COUNCIL_STATSD_HOST", ("observability", "metrics", "statsd_host"), str),
    Override("LLM_COUNCIL_STATSD_PORT", ("observability", "metrics", "statsd_port"), int),
    # Audition (ADR-029)
    Override("LLM_COUNCIL_AUDITION_ENABLED", (_MI, "audition", "enabled"), flag),
    Override("LLM_COUNCIL_AUDITION_MAX_SEATS", (_MI, "audition", "max_audition_seats"), int),
    Override(
        "LLM_COUNCIL_AUDITION_SHADOW_SESSIONS", (_MI, "audition", "shadow", "min_sessions"), int
    ),
    Override(
        "LLM_COUNCIL_AUDITION_EVAL_SESSIONS",
        (_MI, "audition", "evaluation", "min_sessions"),
        int,
    ),
    # Evaluation (ADR-031)
    Override("RUBRIC_SCORING_ENABLED", ("evaluation", "rubric", "enabled"), flag),
    Override(
        "ACCURACY_CEILING_ENABLED", ("evaluation", "rubric", "accuracy_ceiling_enabled"), flag
    ),
    Override(  # #592
        "RUBRIC_RANDOMIZE_DIMENSION_ORDER",
        ("evaluation", "rubric", "randomize_dimension_order"),
        flag,
    ),
    Override("SAFETY_GATE_ENABLED", ("evaluation", "safety", "enabled"), flag),
    Override("BIAS_AUDIT_ENABLED", ("evaluation", "bias", "audit_enabled"), flag),
    Override("BIAS_PERSISTENCE_ENABLED", ("evaluation", "bias", "persistence_enabled"), flag),
    # Council (ADR-032)
    Override("LLM_COUNCIL_MODELS", ("council", "models"), parse_model_list),
    Override("LLM_COUNCIL_CHAIRMAN", ("council", "chairman"), str),
    Override("LLM_COUNCIL_CHAIRMAN_DISABLED", ("council", "chairman_disabled"), flag),
    Override("LLM_COUNCIL_MODE", ("council", "synthesis_mode"), str),
    Override("LLM_COUNCIL_EXCLUDE_SELF_VOTES", ("council", "exclude_self_votes"), flag),
    Override(
        "LLM_COUNCIL_STYLE_NORMALIZATION", ("council", "style_normalization"), style_normalization
    ),
    Override("LLM_COUNCIL_NORMALIZER_MODEL", ("council", "normalizer_model"), str),
    Override("LLM_COUNCIL_MAX_REVIEWERS", ("council", "max_reviewers"), int),
    # Timeouts, cache and telemetry (ADR-032)
    Override("LLM_COUNCIL_TIMEOUT_MULTIPLIER", ("timeouts", "multiplier"), float),
    Override("LLM_COUNCIL_CACHE", ("cache", "enabled"), flag),
    Override("LLM_COUNCIL_CACHE_TTL", ("cache", "ttl_seconds"), int),
    Override("LLM_COUNCIL_CACHE_DIR", ("cache", "directory"), str),
    Override("LLM_COUNCIL_TELEMETRY", ("telemetry", "level"), one_of("off", "anonymous", "debug")),
    Override("LLM_COUNCIL_TELEMETRY_ENDPOINT", ("telemetry", "endpoint"), str),
)

#: Every variable `apply` reads, in table order.
ENV_NAMES: Tuple[str, ...] = tuple(row.name for row in OVERRIDES)


def _set(config: Dict[str, Any], path: Tuple[str, ...], value: Any) -> None:
    """Write `value` at `path`, creating missing sections on the way down."""
    section = config
    for key in path[:-1]:
        section = section.setdefault(key, {})
    section[path[-1]] = value


def apply(config: Dict[str, Any], environ: Mapping[str, str]) -> None:
    """Lay the environment over `config`, in place."""
    for row in OVERRIDES:
        text = environ.get(row.name)
        if not text:
            continue
        value = row.read(text)
        if value is not SKIP:
            _set(config, row.path, value)
