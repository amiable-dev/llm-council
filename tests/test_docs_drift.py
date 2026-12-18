"""Documentation drift guards (#448, epic #443).

The repo drift-tests its server card and bench baselines; docs get the same
treatment: these tests fail when code and documentation diverge.
"""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src" / "llm_council"
ENV_REFERENCE = REPO / "docs" / "reference" / "environment-variables.md"

# Literal reads: os.getenv("NAME") — closing quote required.
ENV_READ_LITERAL = re.compile(
    r'os\.(?:getenv|environ\.get|environ\[)\(?\s*["\']([A-Z][A-Z0-9_]+)["\']'
)
# Dynamic f-string reads: os.getenv(f"PREFIX_{expr}") — capture the prefix.
ENV_READ_DYNAMIC = re.compile(
    r'os\.(?:getenv|environ\.get|environ\[)\(?\s*[fF]["\']([A-Z][A-Z0-9_]+)\{'
)
# The one sanctioned dynamic pattern: LLM_COUNCIL_MODELS_{tier.upper()} —
# the capture truncates at the f-string expression, so expand by PREFIX.
DYNAMIC_EXPANSIONS = {
    "LLM_COUNCIL_MODELS_": [
        f"LLM_COUNCIL_MODELS_{t}" for t in ("QUICK", "BALANCED", "HIGH", "REASONING")
    ],
}
# Client-side vars we document but do not read ourselves — plus test-only
# opt-in knobs read under tests/ (this guard scans src/ only), e.g. the
# ADR-049 D5 live cache probe gate.
DOC_ONLY_ALLOWED = {
    "MCP_TIMEOUT",
    "HOME",
    "LLM_COUNCIL_LIVE_CACHE_PROBE",
}


def _env_reads_in_src() -> set:
    # The configuration overrides are a table, not `os.getenv` calls (#720), so
    # no pattern below can see them: take the names from the table itself.
    from llm_council.env_overrides import ENV_NAMES

    names: set = set(ENV_NAMES)
    for f in SRC.rglob("*.py"):
        text = f.read_text()
        names.update(ENV_READ_LITERAL.findall(text))
        for prefix in ENV_READ_DYNAMIC.findall(text):
            expansion = DYNAMIC_EXPANSIONS.get(prefix)
            assert expansion, (
                f"unsanctioned dynamic env read prefix {prefix!r} in {f} — "
                "add its expansion to DYNAMIC_EXPANSIONS"
            )
            names.update(expansion)
    # Read through a mapping passed in, so no pattern above can see them.
    from llm_council import http_guard, http_limits

    names.update({http_guard.ALLOWED_HOSTS_ENV, http_guard.ALLOWED_ORIGINS_ENV})
    names.update({http_limits.PROMPT_ENV, http_limits.MODELS_ENV, http_limits.CONCURRENT_ENV})
    return names


def _documented_in_reference() -> set:
    text = ENV_REFERENCE.read_text()
    return set(re.findall(r"^\| `([A-Z][A-Z0-9_]+)` \|", text, re.M))


class TestEnvReferenceDrift:
    def test_every_env_read_is_documented(self):
        undocumented = sorted(_env_reads_in_src() - _documented_in_reference())
        assert not undocumented, (
            "env vars read in src but missing from "
            f"docs/reference/environment-variables.md: {undocumented}"
        )

    def test_no_phantom_vars_documented(self):
        phantom = sorted(
            _documented_in_reference() - _env_reads_in_src() - DOC_ONLY_ALLOWED
        )
        assert not phantom, (
            "documented env vars that no code reads (the #446 failure class): "
            f"{phantom}"
        )

    def test_readme_mentions_only_real_vars(self):
        # #745: match the name ANYWHERE, not only in backticks. Names inside
        # fenced blocks (`export LLM_COUNCIL_X=...`) used to be invisible, which
        # is how fifteen variables no code reads stayed documented. A token
        # ending in `_` is a prefix (`LLM_COUNCIL_MODELS_*`), not a name.
        readme = (REPO / "README.md").read_text()
        mentioned = {
            name
            for name in re.findall(r"\bLLM_COUNCIL_[A-Z0-9_]+", readme)
            if not name.endswith("_")
        }
        real = _env_reads_in_src()
        phantom = sorted(mentioned - real)
        assert not phantom, f"README documents nonexistent env vars: {phantom}"

    def test_readme_guard_sees_inside_code_blocks(self):
        # The guard's own teeth: the pattern must catch a bare `export` line.
        sample = "```bash\nexport LLM_COUNCIL_NOT_A_REAL_SETTING=1\n```"
        assert re.findall(r"\bLLM_COUNCIL_[A-Z0-9_]+", sample) == [
            "LLM_COUNCIL_NOT_A_REAL_SETTING"
        ]


class TestAdrNavDrift:
    def test_every_adr_reachable_from_mkdocs_nav(self):
        nav = (REPO / "mkdocs.yml").read_text()
        skip = {"ADR-000-template.md"}
        missing = [
            f.name
            for f in sorted((REPO / "docs" / "adr").glob("ADR-*.md"))
            if f.name not in skip and f"adr/{f.name}" not in nav
        ]
        assert not missing, f"ADRs unreachable from the site nav: {missing}"

    def test_every_adr_listed_on_the_index_page(self):
        """The ADR index is hand-maintained, so nothing kept it honest.

        It had rotted to ADR-031 while the repo was on ADR-055 — 24 missing,
        including every ADR the recent work cites. The nav test above passed
        throughout, because the nav and the index page are different artefacts:
        a reader scrolling the sidebar saw all of them, a reader who clicked
        "Index" saw a list two years of decisions out of date.
        """
        index = (REPO / "docs" / "architecture" / "adrs.md").read_text()
        skip = {"ADR-000-template.md"}
        missing = [
            f.name
            for f in sorted((REPO / "docs" / "adr").glob("ADR-*.md"))
            if f.name not in skip and f.name not in index
        ]
        assert not missing, (
            "ADRs missing from docs/architecture/adrs.md: "
            f"{missing}\nAdd a row per file; Status comes from the ADR's own "
            "**Status:** line."
        )


class TestGuideSnippets:
    GUIDES = [
        REPO / "docs" / "getting-started" / "quickstart.md",
        REPO / "docs" / "guides" / "python.md",
    ]

    def test_python_snippets_parse_and_import(self):
        failures = []
        for guide in self.GUIDES:
            text = guide.read_text()
            for i, block in enumerate(re.findall(r"```python\n(.*?)```", text, re.S)):
                try:
                    ast.parse(block)
                except SyntaxError as e:
                    failures.append(f"{guide.name}#{i}: syntax: {e}")
                    continue
                for line in block.splitlines():
                    line = line.strip()
                    if line.startswith(("from llm_council", "import llm_council")):
                        try:
                            exec(line, {})  # imports only, never bodies
                        except Exception as e:
                            failures.append(f"{guide.name}#{i}: {line} -> {e}")
        assert not failures, "\n".join(failures)


class TestVerifyResponseFieldDrift:
    """ADR-051 C6 (#490): every field of the verify response contract must be
    documented by name.

    The ADR-051 defect was a verdict decoupled from its evidence; the fix adds
    ``findings`` / ``diagnostics`` to the response. A field that ships but is
    undocumented is the same silent-contract-drift failure class the env
    reference guard above catches — so pin the whole ``VerifyResponse`` surface
    (plus the nested ``Finding`` / ``VerifyDiagnostics`` models) to the docs.
    """

    # The verify contract is documented across the guide and the HTTP API page;
    # a field is "documented" if it appears by name in EITHER.
    DOC_SOURCES = [
        REPO / "docs" / "guides" / "verify.md",
        REPO / "docs" / "api.md",
    ]

    def _documented_names(self) -> set:
        text = "\n".join(p.read_text() for p in self.DOC_SOURCES)
        # Match only backtick-quoted identifiers — how docs reference a field
        # (`unclear_reason`, `findings`). A bare prose-word match would let a
        # field whose NAME is a common English word (`partial`, `timing`,
        # `location`) read as "documented" merely by appearing in a sentence,
        # defeating the guard. The `\b`s keep `verdict` from satisfying
        # `inner_verdict`.
        return set(re.findall(r"`\b([a-z][a-z0-9_]+)\b`", text))

    def _contract_fields(self) -> set:
        from llm_council.verification.schemas import (
            Finding,
            VerifyDiagnostics,
            VerifyResponse,
        )

        names: set = set()
        for model in (VerifyResponse, Finding, VerifyDiagnostics):
            names.update(model.model_fields.keys())
        return names

    def test_every_response_field_is_documented(self):
        undocumented = sorted(self._contract_fields() - self._documented_names())
        assert not undocumented, (
            "verify response fields missing from docs/guides/verify.md or "
            f"docs/api.md (ADR-051 C6 drift guard): {undocumented}"
        )

    def test_guard_has_teeth(self):
        """The guard must actually detect an undocumented field, not vacuously
        pass. A synthetic field name that appears nowhere in the docs must be
        reported as undocumented — proving the backtick match discriminates and
        the acceptance criterion ("fails on an undocumented field") holds."""
        documented = self._documented_names()
        assert "zzz_never_documented_field" not in documented
        # And a bare prose word (not backtick-quoted) must NOT count as
        # documented — the #490 regex-broadening failure mode.
        assert "the" not in documented
