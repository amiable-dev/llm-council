"""A test patch must name a module that USES the patched name.

``patch("llm_council.council.query_model")`` replaces the name ``query_model``
in ``council``'s namespace. If ``council`` only imports that name (a re-export)
and the code that calls it lives in another module, the patch changes nothing
and the test keeps passing while testing nothing. Moving code between modules
creates exactly this, silently (#720).

The rule: patch a name where it is used. This test finds every patch aimed at a
``llm_council`` module and fails when the module binds the name only by import
and never reads it.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set, Tuple

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"
TESTS = REPO / "tests"
PKG = "llm_council"

#: Patches that predate this check: (test file, "module.name"). A debt list:
#: entries may be removed, never added. Empty since the #720 follow-ups.
GRANDFATHERED: Set[Tuple[str, str]] = set()

_PATCHERS = {"patch", "setattr", "delattr", "object"}


def _module_file(dotted: str) -> Optional[Path]:
    base = SRC.joinpath(*dotted.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _split_target(target: str) -> Optional[Tuple[str, str]]:
    """Split ``llm_council.a.b.name`` into (module, top-level attribute)."""
    parts = target.split(".")
    if parts[0] != PKG:
        return None
    for cut in range(len(parts) - 1, 0, -1):
        module = ".".join(parts[:cut])
        if _module_file(module) is not None:
            return module, parts[cut]
    return None


def _aliases(tree: ast.AST) -> Dict[str, str]:
    """Local names under ``tree`` that refer to ``llm_council`` modules.

    Called per scope: a test file may bind the same local name to different
    modules in different functions (``from ... import file_ops as api`` in one,
    ``from ... import api`` in another).
    """
    found: Dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname and alias.name.startswith(PKG):
                    found[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if not node.module.startswith(PKG):
                continue
            for alias in node.names:
                dotted = f"{node.module}.{alias.name}"
                if _module_file(dotted) is not None:
                    found[alias.asname or alias.name] = dotted
    return found


def _patch_targets(path: Path) -> Iterator[Tuple[int, str, str]]:
    """Yield (line, module, name) for each patch aimed at a package module."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    file_aliases = _aliases(tree)
    # Innermost enclosing function for each call, so its own imports win over
    # a same-named import elsewhere in the file.
    scope_of: Dict[int, ast.AST] = {}
    for scope in ast.walk(tree):
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for inner in ast.walk(scope):
                if isinstance(inner, ast.Call):
                    scope_of[id(inner)] = scope  # later (deeper) scopes overwrite
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        scope = scope_of.get(id(node))
        aliases = {**file_aliases, **_aliases(scope)} if scope is not None else file_aliases
        func = node.func
        called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if called not in _PATCHERS:
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            split = _split_target(first.value)
            if split:
                yield node.lineno, split[0], split[1]
        elif isinstance(first, ast.Name) and first.id in aliases and len(node.args) > 1:
            second = node.args[1]
            if isinstance(second, ast.Constant) and isinstance(second.value, str):
                yield node.lineno, aliases[first.id], second.value


def _binding_kinds(module: str) -> Tuple[Set[str], Set[str], Set[str]]:
    """(names bound by import, names bound otherwise, names read) for a module."""
    path = _module_file(module)
    assert path is not None
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: Set[str] = set()
    defined: Set[str] = set()
    read: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                imported.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Name):
            (read if isinstance(node.ctx, ast.Load) else defined).add(node.id)
    return imported, defined, read


def _lazy_imports() -> Set[Tuple[str, str]]:
    """(module, name) pairs some function imports at call time.

    ``from llm_council.council import run_full_council`` inside a function reads
    the module attribute on every call, so a patch on it does take effect even
    though the module itself only re-exports the name.
    """
    pairs: Set[Tuple[str, str]] = set()
    for path in sorted((SRC / PKG).rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        package = path.relative_to(SRC).with_suffix("").parts
        package = package[:-1]
        top_level = set(map(id, tree.body))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or id(node) in top_level:
                continue
            if node.level:
                base = list(package[: len(package) - (node.level - 1)])
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            for alias in node.names:
                pairs.add((module, alias.name))
    return pairs


def dead_patches() -> List[Tuple[str, int, str]]:
    lazy = _lazy_imports()
    cache: Dict[str, Tuple[Set[str], Set[str], Set[str]]] = {}
    dead: List[Tuple[str, int, str]] = []
    for path in sorted(TESTS.rglob("test_*.py")):
        rel = path.relative_to(REPO).as_posix()
        for line, module, name in _patch_targets(path):
            if module not in cache:
                cache[module] = _binding_kinds(module)
            imported, defined, read = cache[module]
            if (module, name) in lazy:
                continue
            if name in imported and name not in defined and name not in read:
                dead.append((rel, line, f"{module}.{name}"))
    return dead


def test_the_scan_sees_patches_at_all():
    """Guard against a vacuous pass: the scanner must find real patch targets."""
    seen = sum(1 for path in TESTS.rglob("test_*.py") for _ in _patch_targets(path))
    assert seen > 200, f"only {seen} patch targets found; the scanner is broken"


def test_no_patch_targets_a_name_the_module_only_imports():
    new = [d for d in dead_patches() if (d[0], d[2]) not in GRANDFATHERED]
    assert not new, (
        "these patches replace a name in a module that only imports it, so no "
        "code sees the replacement. Patch the module where the name is used:\n"
        + "\n".join(f"  {f}:{line}  {target}" for f, line, target in new)
    )


def test_grandfathered_entries_are_still_dead():
    """The debt list may only shrink: drop an entry once its patch is fixed."""
    current = {(f, target) for f, _, target in dead_patches()}
    stale = sorted(GRANDFATHERED - current)
    assert not stale, f"remove these fixed entries from GRANDFATHERED: {stale}"


def _deprecated_council_constants() -> Set[str]:
    """Names ``council.__getattr__`` serves (keys of ``_DEPRECATED_CONFIG_ATTRS``)."""
    tree = ast.parse((SRC / PKG / "council.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "_DEPRECATED_CONFIG_ATTRS" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ):
            return {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
    return set()


#: the test that pins the deprecated override until #778 removes it
_DEPRECATION_PINS = {("test_issue725_per_tier_chairman.py", "CHAIRMAN_MODEL")}


def test_no_test_uses_the_deprecated_council_constant_override():
    """Assigning ``llm_council.council.COUNCIL_MODELS`` or a sibling is a
    deprecated override (#778). When it is removed, a test still using it would
    keep passing on the real config, so no test may use it except the one that
    pins the deprecation."""
    names = _deprecated_council_constants()
    assert "COUNCIL_MODELS" in names, "could not read _DEPRECATED_CONFIG_ATTRS"
    dead = [
        f"  {path.relative_to(REPO).as_posix()}:{line}  {module}.{name}"
        for path in sorted(TESTS.rglob("test_*.py"))
        for line, module, name in _patch_targets(path)
        if module == f"{PKG}.council" and name in names
        and (path.name, name) not in _DEPRECATION_PINS
    ]
    assert not dead, (
        "these patches use the deprecated council-constant override (#778). "
        "For the model list use tests/council_overrides.py. For any other "
        "setting, patch the getter (_get_chairman_model, _get_cache_enabled, ...) "
        "in the module that calls it:\n" + "\n".join(dead)
    )
