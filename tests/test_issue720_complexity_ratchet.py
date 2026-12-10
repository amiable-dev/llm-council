"""#720: no function grows more tangled than it already is.

File size was a symptom. The cause is functions that do too many things: the
six largest files in the package each held one function with a cyclomatic
complexity of 30 or more. A size limit alone is met by moving such a function
to a new file unchanged, which fixes nothing.

``LIMIT`` is the complexity a new or changed function may have. ``CEILINGS``
grandfathers the functions already over it, each at its measured value when this
test landed. A ceiling may only be LOWERED: simplify the function, then lower or
delete its entry. Never raise one, and never add a function to it.

Complexity is ruff's McCabe count (rule C901), so the number here is the number
a developer sees from ``ruff check --select C901``. This is a test in this
repository only; nothing in the product enforces it on users' code.
"""

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src" / "llm_council"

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


def _complexities(threshold: int) -> Dict[str, int]:
    """Every function whose complexity exceeds ``threshold``, by "file::function"."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            str(SRC),
            "--select",
            "C901",
            "--config",
            f"lint.mccabe.max-complexity={threshold}",
            "--output-format",
            "json",
            "--no-cache",
        ],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    # ruff exits 1 when it reports findings; anything else is ruff itself failing.
    assert result.returncode in (0, 1), result.stderr
    found: Dict[str, int] = {}
    for item in json.loads(result.stdout):
        rel = Path(item["filename"]).resolve().relative_to(SRC).as_posix()
        name = re.search(r"`(.+?)`", item["message"]).group(1)
        value = int(re.search(r"\((\d+) >", item["message"]).group(1))
        key = f"{rel}::{name}"
        found[key] = max(found.get(key, 0), value)
    return found


def test_the_measurement_sees_functions_at_all():
    """Guard against a vacuous pass: with a threshold of 1 ruff must report
    hundreds of functions. Zero means the scan is broken, not that the code is simple."""
    assert len(_complexities(1)) > 200


def test_no_function_is_more_complex_than_allowed():
    over = [
        f"{key}: {value} > {CEILINGS.get(key, LIMIT)}"
        for key, value in sorted(_complexities(LIMIT).items())
        if value > CEILINGS.get(key, LIMIT)
    ]
    assert not over, (
        "Simplify these (#720): split by responsibility, do not raise a ceiling:\n  "
        + "\n  ".join(over)
    )


def test_ceilings_only_fall():
    """A simplified function must have its ceiling lowered to match, or removed,
    so it cannot quietly grow back."""
    actual = _complexities(LIMIT)
    slack = [
        f"{key}: ceiling {ceiling}, now {actual.get(key, 'within LIMIT or gone')}"
        for key, ceiling in sorted(CEILINGS.items())
        if actual.get(key, 0) < ceiling
    ]
    assert not slack, "lower or remove these CEILINGS entries:\n  " + "\n  ".join(slack)
