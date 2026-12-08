"""`bias-report --amplification` must not corrupt machine-readable output (#769).

It used to append a second JSON document after the first (invalid JSON) and
append a prose report after CSV rows (invalid CSV).
"""

import csv
import io
import json

import pytest

from llm_council import bias_persistence
from llm_council.bias_persistence import BiasMetricRecord
from llm_council.cli import bias_report


def _records():
    rows = []
    for session in ("s1", "s2"):
        for reviewer in ("r1", "r2", "r3"):
            for position, (model, score) in enumerate((("A", 5.0), ("B", 9.0), ("C", 4.0))):
                rows.append(
                    BiasMetricRecord(
                        session_id=session,
                        reviewer_id=reviewer,
                        model_id=model,
                        position=position,
                        score_value=score,
                    )
                )
    return rows


@pytest.fixture
def store(tmp_path, monkeypatch):
    """A store path plus records for the amplification pass."""
    calls = []

    def fake_read(*args, **kwargs):
        calls.append((args, kwargs))
        return _records()

    monkeypatch.setattr(bias_persistence, "read_bias_records", fake_read)
    return str(tmp_path / "bias.jsonl"), calls


class TestJson:
    def test_output_is_one_valid_document_with_an_amplification_key(self, store, capsys):
        path, _ = store
        bias_report(input_path=path, output_format="json", amplification=True)
        out = capsys.readouterr().out
        document = json.loads(out)  # raised "Extra data" before the fix
        assert isinstance(document["amplification"], dict)
        assert "unique_sessions" in document  # the report itself is still there

    def test_exactly_one_top_level_value(self, store, capsys):
        path, _ = store
        bias_report(input_path=path, output_format="json", amplification=True)
        out = capsys.readouterr().out
        _value, end = json.JSONDecoder().raw_decode(out)
        assert out[end:].strip() == ""

    def test_without_the_flag_there_is_no_amplification_key(self, store, capsys):
        path, calls = store
        bias_report(input_path=path, output_format="json")
        assert "amplification" not in json.loads(capsys.readouterr().out)
        assert calls == []


class TestCsv:
    def test_combination_is_refused_with_exit_code_2(self, store, capsys):
        path, calls = store
        with pytest.raises(SystemExit) as exit_info:
            bias_report(input_path=path, output_format="csv", amplification=True)
        captured = capsys.readouterr()
        assert exit_info.value.code == 2
        assert captured.out == "", "nothing may reach stdout: it could be redirected to a file"
        assert "--format json" in captured.err and "csv" in captured.err
        assert calls == [], "refused before any work is done"

    def test_csv_alone_still_parses(self, store, capsys):
        path, _ = store
        bias_report(input_path=path, output_format="csv")
        rows = list(csv.reader(io.StringIO(capsys.readouterr().out)))
        assert rows, "csv output is empty"
        width = len(rows[0])
        assert all(len(row) == width for row in rows if row)


class TestText:
    def test_text_carries_both_reports(self, store, capsys):
        path, _ = store
        bias_report(input_path=path, output_format="text", amplification=True)
        out = capsys.readouterr().out
        assert "Cross-Session Bias Audit" in out
        assert "agreement" in out.lower()


class TestParser:
    def test_cli_exits_2_for_csv_with_amplification(self, store, monkeypatch, capsys):
        from llm_council import cli

        path, _ = store
        monkeypatch.setattr(
            "sys.argv",
            ["llm-council", "bias-report", "--input", path, "--format", "csv", "--amplification"],
        )
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
        assert exit_info.value.code == 2
        assert capsys.readouterr().out == ""
