"""#720: the environment-variable rules, tested directly.

`env_overrides.py` holds one table row per variable (its name, where it lands in
the configuration, and how its text is read) and one function that applies the
table to a configuration dictionary. It takes the environment as an argument,
so these tests pass a plain dict and patch nothing.

What each variable does end to end is pinned by the recordings in
`tests/test_characterise_env_overrides.py`; these tests cover the parts.
"""

import pytest

from llm_council import env_overrides as eo


class TestReaders:
    @pytest.mark.parametrize("text", ["true", "TRUE", "True", "1", "yes", "YES"])
    def test_a_flag_is_on_for_the_three_true_words(self, text):
        assert eo.flag(text) is True

    @pytest.mark.parametrize("text", ["false", "0", "no", "on", " true", "true ", "garbage"])
    def test_a_flag_is_off_for_anything_else_and_is_not_stripped(self, text):
        assert eo.flag(text) is False

    @pytest.mark.parametrize("text", ["false", "0", "no", "off", " OFF ", "False"])
    def test_the_fail_safe_flag_is_off_only_for_an_off_word(self, text):
        assert eo.on_unless_off(text) is False

    @pytest.mark.parametrize("text", ["true", "garbage", "1", "offf"])
    def test_the_fail_safe_flag_is_on_for_anything_else(self, text):
        assert eo.on_unless_off(text) is True

    def test_a_choice_is_lowercased(self):
        assert eo.one_of("linear", "log_ratio")("LOG_RATIO") == "log_ratio"

    @pytest.mark.parametrize("text", ["nonsense", " linear", "linear "])
    def test_an_unknown_choice_is_skipped_not_passed_on(self, text):
        assert eo.one_of("linear", "log_ratio")(text) is eo.SKIP

    def test_a_comma_list_strips_items_and_keeps_empty_ones(self):
        assert eo.comma_list("a/b, c/d") == ["a/b", "c/d"]
        assert eo.comma_list("a,,b") == ["a", "", "b"]
        assert eo.comma_list(",") == ["", ""]

    @pytest.mark.parametrize("text", ["auto", "AUTO", "Auto"])
    def test_style_normalization_auto(self, text):
        assert eo.style_normalization(text) == "auto"

    @pytest.mark.parametrize(
        "text, expected", [("true", True), ("yes", True), ("false", False), (" auto", False)]
    )
    def test_style_normalization_is_otherwise_a_flag(self, text, expected):
        assert eo.style_normalization(text) is expected


class TestTheTable:
    def test_every_variable_is_listed_once(self):
        names = [row.name for row in eo.OVERRIDES]
        assert len(names) == len(set(names))
        assert eo.ENV_NAMES == tuple(names)

    def test_no_two_variables_write_the_same_setting(self):
        paths = [row.path for row in eo.OVERRIDES]
        assert len(paths) == len(set(paths))

    def test_every_row_has_a_name_a_place_and_a_reader(self):
        for row in eo.OVERRIDES:
            assert row.name and row.name == row.name.upper()
            assert row.path and all(isinstance(part, str) and part for part in row.path)
            assert callable(row.read)

    def test_the_table_covers_the_variables_the_recordings_cover(self):
        from test_characterise_env_overrides import ENV_NAMES

        assert sorted(eo.ENV_NAMES) == ENV_NAMES

    @pytest.mark.parametrize("tier", ["QUICK", "BALANCED", "HIGH", "REASONING"])
    def test_each_tier_has_a_model_list_variable(self, tier):
        row = next(r for r in eo.OVERRIDES if r.name == f"LLM_COUNCIL_MODELS_{tier}")
        assert row.path == ("tiers", "pools", tier.lower(), "models")

    @pytest.mark.parametrize(
        "provider", ["openrouter", "requesty", "anthropic", "openai", "google"]
    )
    def test_each_provider_key_lands_under_credentials(self, provider):
        row = next(r for r in eo.OVERRIDES if r.name == f"{provider.upper()}_API_KEY")
        assert row.path == ("credentials", provider)


class TestApply:
    def test_nothing_set_changes_nothing(self):
        config = {"tiers": {"default": "high"}}
        eo.apply(config, {})
        assert config == {"tiers": {"default": "high"}}

    def test_an_empty_variable_is_ignored(self):
        config = {"triage": {"enabled": True}}
        eo.apply(config, {"LLM_COUNCIL_TRIAGE_ENABLED": ""})
        assert config["triage"] == {"enabled": True}

    def test_a_variable_overrides_the_value_already_there(self):
        config = {"triage": {"enabled": True, "other": 1}}
        eo.apply(config, {"LLM_COUNCIL_TRIAGE_ENABLED": "no"})
        assert config["triage"] == {"enabled": False, "other": 1}

    def test_missing_sections_are_created_on_the_way_down(self):
        config = {}
        eo.apply(config, {"LLM_COUNCIL_AUDITION_SHADOW_SESSIONS": "3"})
        assert config["model_intelligence"] == {"audition": {"shadow": {"min_sessions": 3}}}

    def test_a_skipped_value_leaves_the_setting_alone(self):
        config = {"telemetry": {"level": "debug"}}
        eo.apply(config, {"LLM_COUNCIL_TELEMETRY": "nonsense"})
        assert config["telemetry"] == {"level": "debug"}

    def test_a_bad_number_raises_value_error(self):
        with pytest.raises(ValueError):
            eo.apply({}, {"LLM_COUNCIL_MAX_REVIEWERS": "abc"})

    def test_numbers_are_converted(self):
        config = {}
        eo.apply(
            config,
            {"LLM_COUNCIL_WEBHOOK_RETRIES": "4", "LLM_COUNCIL_TIMEOUT_MULTIPLIER": "2"},
        )
        assert config["webhooks"] == {"max_retries": 4}
        assert config["timeouts"] == {"multiplier": 2.0}
        assert isinstance(config["timeouts"]["multiplier"], float)

    def test_the_council_list_uses_the_shared_model_list_parser(self):
        config = {}
        eo.apply(config, {"LLM_COUNCIL_MODELS": '["a/b", "c/d"]'})
        assert config["council"]["models"] == ["a/b", "c/d"]

    def test_a_variable_outside_the_table_is_ignored(self):
        config = {}
        eo.apply(config, {"WILDCARD_ENABLED": "true", "LLM_COUNCIL_NOT_A_SETTING": "1"})
        assert config == {}

    def test_the_environment_is_not_modified(self):
        environ = {"LLM_COUNCIL_CHAIRMAN": "a/b"}
        eo.apply({}, environ)
        assert environ == {"LLM_COUNCIL_CHAIRMAN": "a/b"}


def test_the_module_cannot_read_the_process_environment():
    """The environment is an argument. Without `os`, a variable cannot be read
    beside the table, where it would have no row and no recording."""
    import ast
    from pathlib import Path

    tree = ast.parse(Path(eo.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            imported.add((node.module or "").split(".")[0])
    assert "os" not in imported
