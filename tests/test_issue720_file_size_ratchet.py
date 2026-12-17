"""#720: every source file stays small enough for the council to review.

Verify caps its input at ``TIER_MAX_CHARS`` (50K for high/reasoning). A file
over that cannot be reviewed: the gate truncates or refuses it, and a diff
passed as evidence is not accepted as review (#719 FAILED on exactly that).
ADR-046 P0 split ``council.py`` below the cap once and it grew straight back,
because nothing enforced the limit. This test is the enforcement.

``LIMIT`` leaves room under 50K for a test file and evidence in the same
review. It started at 40K; once every file was under that, it was lowered to
30K. ``CEILINGS`` grandfathers the files over the limit at their size on the day
the limit was set: a ceiling may only be LOWERED (split the file, then lower or
delete its entry). Never raise one. A file joins the list only when ``LIMIT``
itself is lowered, never because it grew.

This is a rule for this repository's own source. It is not part of the package
and places no limit on what users of the tool may submit.
"""

from pathlib import Path

from llm_council.verification.constants import TIER_MAX_CHARS

SRC = Path(__file__).resolve().parent.parent / "src" / "llm_council"

LIMIT = 30_000

#: How far a ceiling may sit above its file. Without this a file that shrank
#: could grow back to its old ceiling; with it, shrinking a file by more than
#: this much means lowering its ceiling in the same change.
SLACK = 1_000

#: The limit before it was lowered. No ceiling may sit above it.
PREVIOUS_LIMIT = 40_000

#: Over 30K when the limit was lowered. Each entry is a debt to split, not a
#: licence: the file may shrink, and may not grow past its ceiling.
CEILINGS = {
    "mcp_server.py": 36_411,
    "unified_config.py": 36_267,
    "config_models.py": 34_607,
    "cli.py": 33_956,
    "bench/harness.py": 30_198,
    "bias_persistence.py": 30_165,
}


def _sizes():
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel == "_version.py":  # generated at build time
            continue
        yield rel, len(path.read_text(encoding="utf-8"))


def test_the_limit_leaves_room_under_the_review_cap():
    assert LIMIT < max(TIER_MAX_CHARS.values())


def test_no_source_file_outgrows_what_the_council_can_review():
    over = []
    for rel, size in _sizes():
        allowed = CEILINGS.get(rel, LIMIT)
        if size > allowed:
            over.append(f"{rel}: {size:,} chars > {allowed:,}")
    assert not over, (
        "Split these below the review cap (#720) — do not raise a ceiling:\n  " + "\n  ".join(over)
    )


def test_ceilings_only_name_files_that_still_need_them():
    """A split file must leave the list, so its ceiling cannot quietly let it
    grow back to the old size."""
    sizes = dict(_sizes())
    stale = [rel for rel in CEILINGS if rel not in sizes or sizes[rel] <= LIMIT]
    assert not stale, f"remove from CEILINGS (now within LIMIT or gone): {stale}"


def test_the_limit_only_falls():
    assert LIMIT < PREVIOUS_LIMIT


def test_no_ceiling_is_looser_than_the_limit_it_replaced():
    loose = {rel: cap for rel, cap in CEILINGS.items() if cap > PREVIOUS_LIMIT}
    assert not loose, f"a ceiling above the old {PREVIOUS_LIMIT:,} limit: {loose}"


def test_a_ceiling_follows_its_file_down():
    sizes = dict(_sizes())
    loose = {
        rel: f"ceiling {cap:,}, file {sizes[rel]:,}: lower the ceiling to {sizes[rel]:,}"
        for rel, cap in CEILINGS.items()
        if rel in sizes and cap - sizes[rel] > SLACK
    }
    assert not loose, f"a ceiling more than {SLACK:,} above its file: {loose}"
