"""#720: no function grows more tangled than it already is.

File size was a symptom. The cause is functions that do too many things: the
six largest files in the package each held one function with a cyclomatic
complexity of 30 or more. A size limit alone is met by moving such a function
to a new file unchanged, which fixes nothing.

``LIMIT`` is the complexity a new or changed function may have. ``CEILINGS``
grandfathers the functions already over it, each at its measured value when this
test landed. A ceiling may only be LOWERED: simplify the function, then lower or
delete its entry. Never raise one, and never add a function to it.

Complexity is the McCabe count as ruff's rule C901 computes it: one for the
function, plus one for each ``if``/``elif``, loop, ``except`` handler, ``try``
with an ``else``, ``match`` case and nested function. It is computed here, not
by running ruff, so a ruff release cannot move the numbers and turn this test
red with no code change. On the day it landed it agreed with ruff 0.14.7 on all
1,123 functions in the package. This is a test in this repository only; nothing
in the product enforces it on users' code.
"""

import ast
from pathlib import Path
from typing import Dict, List

SRC = Path(__file__).resolve().parent.parent / "src" / "llm_council"

LIMIT = 15

#: Over the limit when this test landed: "file::function" -> complexity.
#: Each entry is a debt to simplify, not a licence.
CEILINGS = {
    "unified_config.py::_apply_env_overrides": 56,
    "council.py::run_council_with_fallback": 47,
    "mcp_server.py::consult_council": 34,
    "council_full.py::run_full_council": 30,
    "council_stage2.py::stage2_collect_rankings": 30,
    "verification/pipeline.py::_run_verification_pipeline": 30,
    "council_rankings.py::parse_ranking_from_text": 23,
    "council_rankings.py::calculate_aggregate_rankings": 22,
    "webhooks/_council_runner.py::_run_council_events": 22,
    "council_stage3.py::stage3_synthesize_final": 21,
    "verification/verdict_extractor.py::build_verification_result": 21,
    "council.py::run_council_pipeline": 20,
    "cli.py::install_skills": 17,
    "verification/formatting.py::format_verification_result": 17,
    "verification/verdict_extractor.py::calculate_confidence_from_agreement": 17,
    "cli.py::bench_command": 16,
    "verification/git_queries.py::_fetch_file_at_commit_async": 16,
}


def _body_complexity(stmts: List[ast.stmt]) -> int:
    total = 0
    for stmt in stmts:
        if isinstance(stmt, ast.If):
            total += 1 + _body_complexity(stmt.body)
            orelse = stmt.orelse
            while len(orelse) == 1 and isinstance(orelse[0], ast.If):  # an elif
                total += 1 + _body_complexity(orelse[0].body)
                orelse = orelse[0].orelse
            total += _body_complexity(orelse)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            total += _body_complexity(stmt.body)
            if stmt.orelse:
                total += 1
            total += _body_complexity(stmt.orelse) + _body_complexity(stmt.finalbody)
            for handler in stmt.handlers:
                total += 1 + _body_complexity(handler.body)
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            total += 1 + _body_complexity(stmt.body) + _body_complexity(stmt.orelse)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            total += _body_complexity(stmt.body)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                total += 1 + _body_complexity(case.body)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            total += 1 + _body_complexity(stmt.body)
        elif isinstance(stmt, ast.ClassDef):
            total += _body_complexity(stmt.body)
    return total


def _complexities() -> Dict[str, int]:
    """Complexity of every function, by "file::function" (the highest, where a
    file has two functions of one name)."""
    found: Dict[str, int] = {}
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel == "_version.py":  # generated at build time
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                key = f"{rel}::{node.name}"
                found[key] = max(found.get(key, 0), 1 + _body_complexity(node.body))
    return found


def _over_the_limit() -> Dict[str, int]:
    return {key: value for key, value in _complexities().items() if value > LIMIT}


def test_the_measurement_sees_functions_at_all():
    """Guard against a vacuous pass: zero functions found means the scan is
    broken, not that the code is simple."""
    found = _complexities()
    assert len(found) > 500
    assert max(found.values()) > LIMIT


def test_the_count_follows_the_documented_rules():
    """Pin the counting itself, so a change to it cannot quietly lower every number."""
    source = """
def f(x):
    if x:            # +1
        pass
    elif x > 1:      # +1
        pass
    for i in x:      # +1
        while i:     # +1
            pass
    try:
        pass
    except ValueError:   # +1
        pass
    except TypeError:    # +1
        pass
    else:                # +1
        pass
    def inner():         # +1
        pass
    return x and x or x  # boolean operators do not count
"""
    function = ast.parse(source).body[0]
    assert 1 + _body_complexity(function.body) == 9


def test_no_function_is_more_complex_than_allowed():
    over = [
        f"{key}: {value} > {CEILINGS.get(key, LIMIT)}"
        for key, value in sorted(_over_the_limit().items())
        if value > CEILINGS.get(key, LIMIT)
    ]
    assert not over, (
        "Simplify these (#720): split by responsibility, do not raise a ceiling:\n  "
        + "\n  ".join(over)
    )


def test_ceilings_only_fall():
    """A simplified function must have its ceiling lowered to match, or removed,
    so it cannot quietly grow back."""
    actual = _over_the_limit()
    slack = [
        f"{key}: ceiling {ceiling}, now {actual.get(key, 'within LIMIT or gone')}"
        for key, ceiling in sorted(CEILINGS.items())
        if actual.get(key, 0) < ceiling
    ]
    assert not slack, "lower or remove these CEILINGS entries:\n  " + "\n  ".join(slack)
