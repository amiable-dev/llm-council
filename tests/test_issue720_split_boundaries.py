"""A module split out of a larger one must not import the module it came from.

#720 splits oversized modules. The first attempt kept existing test patches
working by having the new module look names up in the old one at call time,
which made every split circular: the old module imports the new one, and the
new one calls back. A boundary that needs that is in the wrong place.

The rule: imports between a split-out module and its origin go one way. The
origin may import and re-export; the split-out module imports what it uses
from where it is defined.
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "llm_council"

#: modules that allow looking another module up by name at run time
_LOOKUP_MODULES = {"sys", "importlib"}

#: split-out module -> modules it must never import (its origin, and anything
#: above it in the same family).
ONE_WAY = {
    # verification/file_ops.py split: policy <- git queries <- selection <- fetch
    "verification/selection_policy.py": {"file_ops", "git_queries", "blob_selection"},
    "verification/git_queries.py": {"file_ops", "blob_selection"},
    "verification/blob_selection.py": {"file_ops"},
    "config_models.py": {"unified_config"},
    "env_overrides.py": {"unified_config"},
    "consult_render.py": {"mcp_server"},
    "health_report.py": {"mcp_server"},
    "council_config.py": {"council", "council_full", "council_stages"},
    "council_fallback.py": {"council", "council_full"},
    "council_full.py": {"council"},
    "council_rankings.py": {"council", "council_full", "council_stages"},
    "council_stage2.py": {"council", "council_full", "council_stages"},
    "council_stage3.py": {"council", "council_full", "council_stages"},
    "council_stages.py": {"council", "council_full"},
    "webhooks/run_session.py": {"council", "council_full"},
}


def _imported_modules(path: Path) -> set:
    """Every module the file imports, at any depth, as a bare last-segment name
    and as a dotted path."""
    found = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found.add(module)
            for alias in node.names:  # `from llm_council import council`
                found.add(f"{module}.{alias.name}" if module else alias.name)
    return found | {name.rsplit(".", 1)[-1] for name in found}


@pytest.mark.parametrize("module", sorted(ONE_WAY))
def test_split_out_module_does_not_import_its_origin(module):
    path = SRC / module
    assert path.is_file(), f"{module} is listed in ONE_WAY but does not exist"
    imported = _imported_modules(path)
    assert imported, f"{module}: no imports found; the scan is broken"
    back = sorted(ONE_WAY[module] & imported)
    assert not back, (
        f"{module} imports {back}: a split-out module must not import the module "
        "it came from. Import the name from where it is defined."
    )


@pytest.mark.parametrize("module", sorted(ONE_WAY))
def test_split_out_module_has_no_call_time_lookup_of_its_origin(module):
    """`sys.modules[...]` / `importlib.import_module(...)` of an origin is the
    same cycle by another route. None of these modules needs ``sys`` or
    ``importlib``, so the rule bans importing them at all: a text search for
    ``sys.modules`` is defeated by ``import sys as s``. One exception:
    ``council_config`` keeps a deprecated override until the next major (#778)."""
    if module == "council_config.py":
        pytest.skip("deprecated override, removed in the next major release (#778)")
    tree = ast.parse((SRC / module).read_text(encoding="utf-8"))
    banned = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            banned += [a.name for a in node.names if a.name.split(".")[0] in _LOOKUP_MODULES]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            if (node.module or "").split(".")[0] in _LOOKUP_MODULES:
                banned.append(node.module)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "__import__":
                banned.append("__import__")
    assert not banned, f"{module} uses {banned}: import the name from where it is defined"
