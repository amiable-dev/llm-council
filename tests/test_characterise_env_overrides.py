"""Characterisation of `_apply_env_overrides`, before it is broken up (#720).

The function reads about sixty environment variables and lays each over the
loaded configuration. These tests pin what every variable does TODAY: the
values it accepts, the values it ignores, the values it turns into `False`, and
the values that raise. They assert no opinion on whether the behaviour is right.

Every case runs with the process environment REPLACED by the case's variables,
so no real key or local setting reaches a recording. A recording is the
difference from the same configuration with no environment at all, or the
exception raised. Recording the difference keeps the file stable when an
unrelated config field is added.

To re-record after an INTENDED change:

    UPDATE_CHARACTERISATION=1 pytest tests/test_characterise_env_overrides.py

then review the diff of the fixture file like any other code change.
"""

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from llm_council.unified_config import UnifiedConfig, _apply_env_overrides

FIXTURE = Path(__file__).parent / "fixtures" / "env_overrides" / "cases.json"

#: Values tried on every flag read as `value.lower() in ("true", "1", "yes")`.
BOOL_VALUES = ["true", "TRUE", "1", "yes", "false", "0", "on", " true", "garbage", ""]
INT_VALUES = ["7", " 7 ", "abc", "3.5", "-1", "0", ""]
FLOAT_VALUES = ["2.5", "7", "abc", "-1", "0", ""]
TEXT_VALUES = ["some-value", " padded ", ""]

BOOLS = [
    "LLM_COUNCIL_TRIAGE_ENABLED",
    "LLM_COUNCIL_WILDCARD_ENABLED",
    "LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED",
    "LLM_COUNCIL_WEBHOOKS_ENABLED",
    "LLM_COUNCIL_MODEL_INTELLIGENCE",
    "LLM_COUNCIL_REASONING_ENABLED",
    "LLM_COUNCIL_CIRCUIT_BREAKER",
    "LLM_COUNCIL_DISCOVERY_ENABLED",
    "LLM_COUNCIL_METRICS_ENABLED",
    "LLM_COUNCIL_AUDITION_ENABLED",
    "RUBRIC_SCORING_ENABLED",
    "ACCURACY_CEILING_ENABLED",
    "RUBRIC_RANDOMIZE_DIMENSION_ORDER",
    "SAFETY_GATE_ENABLED",
    "BIAS_AUDIT_ENABLED",
    "BIAS_PERSISTENCE_ENABLED",
    "LLM_COUNCIL_CHAIRMAN_DISABLED",
    "LLM_COUNCIL_EXCLUDE_SELF_VOTES",
    "LLM_COUNCIL_CACHE",
]
INTS = [
    "LLM_COUNCIL_WEBHOOK_RETRIES",
    "LLM_COUNCIL_CIRCUIT_MIN_REQUESTS",
    "LLM_COUNCIL_DISCOVERY_INTERVAL",
    "LLM_COUNCIL_DISCOVERY_MIN_CANDIDATES",
    "LLM_COUNCIL_STATSD_PORT",
    "LLM_COUNCIL_AUDITION_MAX_SEATS",
    "LLM_COUNCIL_AUDITION_SHADOW_SESSIONS",
    "LLM_COUNCIL_AUDITION_EVAL_SESSIONS",
    "LLM_COUNCIL_MAX_REVIEWERS",
    "LLM_COUNCIL_CACHE_TTL",
]
FLOATS = [
    "LLM_COUNCIL_OLLAMA_TIMEOUT",
    "LLM_COUNCIL_WEBHOOK_TIMEOUT",
    "LLM_COUNCIL_CIRCUIT_THRESHOLD",
    "LLM_COUNCIL_TIMEOUT_MULTIPLIER",
]
TEXTS = [
    "LLM_COUNCIL_OLLAMA_BASE_URL",
    "LLM_COUNCIL_STATSD_HOST",
    "LLM_COUNCIL_CHAIRMAN",
    "LLM_COUNCIL_NORMALIZER_MODEL",
    "LLM_COUNCIL_CACHE_DIR",
    "LLM_COUNCIL_TELEMETRY_ENDPOINT",
    "OPENROUTER_API_KEY",
    "REQUESTY_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GOOGLE_API_KEY",
    "NOT_DIAMOND_API_KEY",
]
MODEL_LISTS = ["one/a, two/b", "one/a,,two/b", "one/a", " , ", ","]

#: Variables whose handling is their own: name -> values to try.
SPECIAL = {
    # passed to the model unchecked, so a bad value is Pydantic's to reject
    "LLM_COUNCIL_DEFAULT_TIER": ["quick", "QUICK", "frontier", "nonsense", ""],
    "LLM_COUNCIL_DEFAULT_GATEWAY": ["requesty", "REQUESTY", "nonsense", ""],
    "LLM_COUNCIL_MODE": ["consensus", "debate", "CONSENSUS", "nonsense", ""],
    # filtered here: an unknown value is ignored, a known one is lowercased
    "LLM_COUNCIL_COST_SCALE": ["linear", "LOG_RATIO", "exponential", " linear", "nonsense", ""],
    "LLM_COUNCIL_METRICS_BACKEND": ["none", "StatsD", "prometheus", "nonsense", ""],
    "LLM_COUNCIL_TELEMETRY": ["off", "Anonymous", "debug", "nonsense", ""],
    # the one flag that fails safe: only an explicit "off" word turns it off
    "LLM_COUNCIL_WEBHOOK_HTTPS_ONLY": [
        "false",
        "0",
        "no",
        "off",
        " OFF ",
        "true",
        "garbage",
        "",
    ],
    # three states: "auto", a boolean, or anything else (False)
    "LLM_COUNCIL_STYLE_NORMALIZATION": [
        "auto",
        "AUTO",
        " auto",
        "true",
        "yes",
        "false",
        "junk",
        "",
    ],
    # lists: the per-tier and fallback lists split on commas and keep empties
    "LLM_COUNCIL_MODELS_QUICK": MODEL_LISTS,
    "LLM_COUNCIL_MODELS_BALANCED": MODEL_LISTS,
    "LLM_COUNCIL_MODELS_HIGH": MODEL_LISTS,
    "LLM_COUNCIL_MODELS_REASONING": MODEL_LISTS,
    "LLM_COUNCIL_GATEWAY_FALLBACK_CHAIN": ["requesty, direct", "requesty,,direct", "nonsense", ","],
    # ... while the council list goes through `parse_model_list`
    "LLM_COUNCIL_MODELS": MODEL_LISTS,
    # in range and out of range (the range is the model's to enforce)
    "LLM_COUNCIL_TIMEOUT_MULTIPLIER": ["0.1", "10", "99", "0.01"],
    "LLM_COUNCIL_CIRCUIT_THRESHOLD": ["0.5", "1.5"],
    "LLM_COUNCIL_STATSD_PORT": ["8125", "70000"],
    "LLM_COUNCIL_DISCOVERY_INTERVAL": ["600", "59"],
}

#: Every variable the function reads. A split that drops one fails
#: `test_every_variable_has_a_case_that_changes_something`.
ENV_NAMES = sorted(set(BOOLS + INTS + FLOATS + TEXTS + list(SPECIAL)))

#: Several variables at once: name -> environment.
COMBINED = {
    "ollama_url_and_timeout": {
        "LLM_COUNCIL_OLLAMA_BASE_URL": "http://ollama:11434",
        "LLM_COUNCIL_OLLAMA_TIMEOUT": "30",
    },
    "all_webhook_settings": {
        "LLM_COUNCIL_WEBHOOKS_ENABLED": "true",
        "LLM_COUNCIL_WEBHOOK_HTTPS_ONLY": "no",
        "LLM_COUNCIL_WEBHOOK_TIMEOUT": "9",
        "LLM_COUNCIL_WEBHOOK_RETRIES": "4",
    },
    "all_circuit_breaker_settings": {
        "LLM_COUNCIL_CIRCUIT_BREAKER": "false",
        "LLM_COUNCIL_CIRCUIT_THRESHOLD": "0.5",
        "LLM_COUNCIL_CIRCUIT_MIN_REQUESTS": "9",
    },
    "all_audition_settings": {
        "LLM_COUNCIL_AUDITION_ENABLED": "false",
        "LLM_COUNCIL_AUDITION_MAX_SEATS": "2",
        "LLM_COUNCIL_AUDITION_SHADOW_SESSIONS": "3",
        "LLM_COUNCIL_AUDITION_EVAL_SESSIONS": "4",
    },
    "all_credentials": {
        "OPENROUTER_API_KEY": "k-openrouter",
        "REQUESTY_API_KEY": "k-requesty",
        "ANTHROPIC_API_KEY": "k-anthropic",
        "OPENAI_API_KEY": "k-openai",
        "GOOGLE_API_KEY": "k-google",
        "NOT_DIAMOND_API_KEY": "k-not-diamond",
    },
    "every_tier_pool": {
        "LLM_COUNCIL_MODELS_QUICK": "q/one",
        "LLM_COUNCIL_MODELS_BALANCED": "b/one,b/two",
        "LLM_COUNCIL_MODELS_HIGH": "h/one",
        "LLM_COUNCIL_MODELS_REASONING": "r/one",
    },
    "one_bad_number_among_good_settings": {
        "LLM_COUNCIL_CHAIRMAN": "some/chair",
        "LLM_COUNCIL_MAX_REVIEWERS": "abc",
    },
    "a_variable_the_function_does_not_read": {"LLM_COUNCIL_NOT_A_SETTING": "true"},
    "unprefixed_wildcard_name": {"WILDCARD_ENABLED": "false"},
    "unprefixed_prompt_optimization_name": {"PROMPT_OPTIMIZATION_ENABLED": "false"},
    "one_of_everything": {
        "LLM_COUNCIL_DEFAULT_TIER": "quick",
        "LLM_COUNCIL_MODELS_HIGH": "h/one,h/two",
        "LLM_COUNCIL_DEFAULT_GATEWAY": "requesty",
        "LLM_COUNCIL_TRIAGE_ENABLED": "true",
        "LLM_COUNCIL_WILDCARD_ENABLED": "false",
        "LLM_COUNCIL_PROMPT_OPTIMIZATION_ENABLED": "false",
        "LLM_COUNCIL_GATEWAY_FALLBACK_CHAIN": "requesty,direct",
        "OPENROUTER_API_KEY": "k-openrouter",
        "LLM_COUNCIL_OLLAMA_BASE_URL": "http://ollama:11434",
        "LLM_COUNCIL_WEBHOOK_HTTPS_ONLY": "off",
        "LLM_COUNCIL_MODEL_INTELLIGENCE": "true",
        "LLM_COUNCIL_REASONING_ENABLED": "false",
        "LLM_COUNCIL_COST_SCALE": "linear",
        "LLM_COUNCIL_CIRCUIT_THRESHOLD": "0.5",
        "LLM_COUNCIL_DISCOVERY_INTERVAL": "60",
        "LLM_COUNCIL_METRICS_BACKEND": "statsd",
        "LLM_COUNCIL_STATSD_PORT": "9125",
        "LLM_COUNCIL_AUDITION_SHADOW_SESSIONS": "3",
        "RUBRIC_SCORING_ENABLED": "true",
        "BIAS_AUDIT_ENABLED": "true",
        "LLM_COUNCIL_MODELS": "c/one,c/two",
        "LLM_COUNCIL_CHAIRMAN": "c/chair",
        "LLM_COUNCIL_MODE": "debate",
        "LLM_COUNCIL_STYLE_NORMALIZATION": "auto",
        "LLM_COUNCIL_MAX_REVIEWERS": "2",
        "LLM_COUNCIL_TIMEOUT_MULTIPLIER": "2",
        "LLM_COUNCIL_CACHE_TTL": "60",
        "LLM_COUNCIL_TELEMETRY": "debug",
    },
}


def _file_config() -> UnifiedConfig:
    """A configuration as a YAML file would set it: every flag the environment
    can touch is set to the OPPOSITE of what the cases below ask for, so a
    recording shows the environment winning over the file."""
    return UnifiedConfig(
        **{
            "tiers": {"default": "balanced", "pools": {"quick": {"models": ["file/quick"]}}},
            "triage": {"enabled": True, "wildcard": {"enabled": True}},
            "webhooks": {"enabled": True, "https_only": False, "max_retries": 1},
            "council": {
                "models": ["file/one", "file/two"],
                "chairman": "file/chair",
                "exclude_self_votes": True,
                "style_normalization": True,
            },
            "evaluation": {"rubric": {"enabled": True}, "bias": {"audit_enabled": True}},
            "cache": {"enabled": True, "ttl_seconds": 5},
            "telemetry": {"level": "debug"},
            "timeouts": {"multiplier": 3.0},
        }
    )


#: Over a file's settings: name -> environment.
OVER_A_FILE = {
    "nothing_set": {},
    "flag_off": {"LLM_COUNCIL_TRIAGE_ENABLED": "false"},
    "flag_garbage_turns_a_file_true_off": {"LLM_COUNCIL_TRIAGE_ENABLED": "garbage"},
    "flag_empty_leaves_the_file_value": {"LLM_COUNCIL_TRIAGE_ENABLED": ""},
    "nested_flag_off": {"LLM_COUNCIL_WILDCARD_ENABLED": "no"},
    "https_only_garbage_turns_a_file_false_on": {"LLM_COUNCIL_WEBHOOK_HTTPS_ONLY": "garbage"},
    "https_only_empty_leaves_the_file_value": {"LLM_COUNCIL_WEBHOOK_HTTPS_ONLY": ""},
    "unknown_telemetry_level_leaves_the_file_value": {"LLM_COUNCIL_TELEMETRY": "nonsense"},
    "telemetry_level": {"LLM_COUNCIL_TELEMETRY": "off"},
    "tier": {"LLM_COUNCIL_DEFAULT_TIER": "high"},
    "tier_pool_replaced": {"LLM_COUNCIL_MODELS_QUICK": "env/quick"},
    "another_tier_pool_leaves_the_file_pool": {"LLM_COUNCIL_MODELS_HIGH": "env/high"},
    "council_models_replaced": {"LLM_COUNCIL_MODELS": "env/one"},
    "chairman_replaced": {"LLM_COUNCIL_CHAIRMAN": "env/chair"},
    "style_normalization_junk_turns_a_file_true_off": {"LLM_COUNCIL_STYLE_NORMALIZATION": "junk"},
    "multiplier": {"LLM_COUNCIL_TIMEOUT_MULTIPLIER": "1.5"},
    "bad_number_raises_despite_the_file_value": {"LLM_COUNCIL_CACHE_TTL": "abc"},
    "retries": {"LLM_COUNCIL_WEBHOOK_RETRIES": "5"},
}


def _values_for(name):
    values = list(SPECIAL.get(name, []))
    if name in BOOLS:
        values += BOOL_VALUES
    if name in INTS:
        values += INT_VALUES
    if name in FLOATS:
        values += FLOAT_VALUES
    if name in TEXTS:
        values += TEXT_VALUES
    return list(dict.fromkeys(values))


def _cases():
    """case id -> (base config factory, environment)."""
    cases = {}
    for name in ENV_NAMES:
        for value in _values_for(name):
            cases[f"{name}={value!r}"] = (UnifiedConfig, {name: value})
    for label, env in COMBINED.items():
        cases[f"combined:{label}"] = (UnifiedConfig, env)
    for label, env in OVER_A_FILE.items():
        cases[f"over_a_file:{label}"] = (_file_config, env)
    return cases


CASES = _cases()


def _flatten(value, prefix=""):
    if isinstance(value, dict):
        flat = {}
        for key, inner in value.items():
            flat.update(_flatten(inner, f"{prefix}.{key}" if prefix else key))
        return flat or {prefix: {}}
    return {prefix: value}


def _difference(before, after):
    """Dotted path -> new value, for every leaf that changed or appeared, and
    `{"removed": ...}` for one that went away."""
    old, new = _flatten(before), _flatten(after)
    changed = {path: new[path] for path in sorted(new) if path not in old or old[path] != new[path]}
    removed = sorted(path for path in old if path not in new)
    if removed:
        changed["removed"] = removed
    return changed


def _run(make_config, env):
    with patch.dict(os.environ, {}, clear=True):
        before = _apply_env_overrides(make_config()).to_dict()
    with patch.dict(os.environ, env, clear=True):
        try:
            after = _apply_env_overrides(make_config()).to_dict()
        except ValidationError as error:
            # Wording varies by Pydantic version; where and why does not.
            return {
                "raises": "ValidationError",
                "errors": sorted(
                    [".".join(str(part) for part in e["loc"]), e["type"]] for e in error.errors()
                ),
            }
        except Exception as error:  # noqa: BLE001 - the type is what is recorded
            return {"raises": type(error).__name__}
    # Through JSON: paths become strings and tuples become lists, as stored.
    return json.loads(json.dumps({"changes": _difference(before, after)}, default=str))


def _recorded():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_record_when_asked():
    """Not a check: writes the recording when UPDATE_CHARACTERISATION is set."""
    if not os.environ.get("UPDATE_CHARACTERISATION"):
        pytest.skip("set UPDATE_CHARACTERISATION=1 to re-record")
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    recording = {case: _run(*CASES[case]) for case in CASES}
    FIXTURE.write_text(
        json.dumps(recording, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize("case", list(CASES))
def test_the_environment_changes_the_configuration_as_recorded(case):
    if os.environ.get("UPDATE_CHARACTERISATION"):
        pytest.skip("recording")
    recorded = _recorded()
    assert case in recorded, f"no recording for {case}; re-record"
    assert _run(*CASES[case]) == recorded[case]


def test_the_recording_has_no_case_the_test_no_longer_runs():
    assert sorted(_recorded()) == sorted(CASES)


@pytest.mark.parametrize("name", ENV_NAMES)
def test_every_variable_has_a_case_that_changes_something(name):
    """A variable whose every case records "no change" is not pinned at all:
    a split that stopped reading it would still pass."""
    recorded = _recorded()
    mine = [recorded[case] for case in CASES if case.startswith(f"{name}=")]
    assert any(result.get("changes") for result in mine), f"{name} never changes the config"


def test_every_variable_the_function_reads_is_listed():
    """The list above is the contract. If the function gains a variable, it
    must gain cases here too."""
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(_apply_env_overrides))
    literal = set()
    templated = False
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "getenv"
            and node.args
        ):
            arg = node.args[0]
            if isinstance(arg, ast.Constant):
                literal.add(arg.value)
            else:
                templated = True
    tier_pools = {f"LLM_COUNCIL_MODELS_{t}" for t in ("QUICK", "BALANCED", "HIGH", "REASONING")}
    providers = {
        f"{p}_API_KEY" for p in ("OPENROUTER", "REQUESTY", "ANTHROPIC", "OPENAI", "GOOGLE")
    }
    assert templated, "the per-tier and per-provider names are no longer built in a loop"
    assert literal | tier_pools | providers == set(ENV_NAMES)


def test_with_no_environment_the_configuration_is_unchanged_in_value():
    with patch.dict(os.environ, {}, clear=True):
        for make in (UnifiedConfig, _file_config):
            before = make()
            after = _apply_env_overrides(before)
            assert after == before
            assert after.to_dict() == before.to_dict()


def test_the_result_is_a_new_object_with_every_section_marked_as_set():
    """The function rebuilds the model from a full dump, so every top-level
    section counts as explicitly set afterwards, even with no environment."""
    with patch.dict(os.environ, {}, clear=True):
        before = UnifiedConfig()
        after = _apply_env_overrides(before)
    assert after is not before
    assert before.model_fields_set == set()
    assert after.model_fields_set == set(UnifiedConfig.model_fields)


def test_the_given_configuration_is_not_modified():
    with patch.dict(os.environ, {"LLM_COUNCIL_CHAIRMAN": "env/chair"}, clear=True):
        before = _file_config()
        snapshot = before.to_dict()
        _apply_env_overrides(before)
    assert before.to_dict() == snapshot
