"""Fetching the files verify reviews (ADR-034/053).

Expands the requested targets into candidate paths, routes every candidate
through ``blob_selection.select_blobs``, fetches the selected blobs and
assembles them to the tier budget with a coverage receipt.

#720 split this module by job. The pieces it re-exports for existing callers:
``selection_policy`` (pure rules and value types), ``git_queries`` (every git
command) and ``blob_selection`` (``select_blobs``). Functions and classes are
re-exported; git state and the constants tests replace are not, so a patch
aimed at the old location fails loudly instead of changing nothing.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

from .blob_selection import (  # noqa: F401
    _apply_ignore,
    _classify_decodable,
    _classify_reviewable,
    _log_shadow_decision,
    select_blobs,
)
from .gate_subject import get_gate_subject
from .constants import (
    MAX_FILES_EXPANSION,
)
from .git_queries import (  # noqa: F401
    _blob_sizes,
    _blob_sizes_chunk,
    _commit_parents,
    _diff_tree_names,
    _fetch_file_at_commit_async,
    _get_git_object_type,
    _get_git_root_async,
    _get_git_semaphore,
    _git_ls_tree_z_name_only,
    _is_shallow_repository,
    _load_ignore_spec,
    _reviewability_attrs,
    _reviewability_attrs_chunk,
    _text_paths,
    _text_paths_chunk,
    _validate_file_path,
    _wait_killed_process,
)
from .selection_policy import (  # noqa: F401
    _SECRET_DIR_PREFIXES,
    _SECRET_DIRS,
    _SECRET_NAMES,
    _SECRET_PREFIXES,
    _SECRET_SUFFIXES,
    _TEMPLATE_SUFFIXES,
    IGNORE_FILENAMES,
    Omission,
    SelectedBlob,
    _is_garbage_file,
    _is_secret_path,
    _is_text_file,
    denylist_summary,
    file_selection_mode,
    review_svg_enabled,
)
from .subject_budget import assemble_subject, coverage_receipt

logger = logging.getLogger(__name__)


def _take_within_limit(
    expanded: List[str],
    cut: Dict[str, Omission],
    paths: List[str],
    origin: str,
) -> None:
    """Add ``paths`` to ``expanded`` while there is room; record the rest in ``cut``.

    #865: the limit used to be checked AFTER a file was added, so a list
    exactly the limit long read as cut, and whatever came after it was dropped
    with no record. A path already read is neither added twice nor recorded as
    left out; a path cut twice keeps one row, ``explicit`` if the caller ever
    named it (an explicit omission always clamps).
    """
    have = set(expanded)
    for path in paths:
        if path in have:
            continue
        if len(expanded) < MAX_FILES_EXPANSION:
            expanded.append(path)
            have.add(path)
        elif origin == "explicit" or path not in cut:
            cut[path] = Omission(path, "truncated", origin)


def _one_row_per_path(omissions: List[Omission]) -> List[Omission]:
    """One omission per path, in first-seen order; an ``explicit`` row wins.

    Overlapping targets (a directory and a file inside it, or a target named
    twice) used to give the same path two rows, and every row is counted.
    """
    rows: Dict[str, Omission] = {}
    for o in omissions:
        if o.path not in rows or (o.origin == "explicit" and rows[o.path].origin != "explicit"):
            rows[o.path] = o
    return list(rows.values())


async def _expand_target_paths(
    snapshot_id: str,
    target_paths: List[str],
) -> Tuple[List[str], bool, List[str], List[Omission]]:
    """
    Expand directories in target_paths to their constituent text files.

    Issue #309: Core expansion logic with text filtering.

    Every target is looked at, also after ``MAX_FILES_EXPANSION`` is reached
    (#865): a file past the limit is an omission with reason ``truncated`` and
    its origin, so the receipt, the coverage status and the clamp all see it.

    Returns:
        Tuple of:
        - expanded_files: List of file paths after expansion
        - was_truncated: True if a file was left out because of the limit
        - warnings: List of warning messages
        - omissions: structured Omission list (#555 coverage receipt)
    """
    expanded_files: List[str] = []
    warnings: List[str] = []
    omissions: List[Omission] = []
    cut: Dict[str, Omission] = {}

    for path in target_paths:
        # Normalize path (remove trailing slashes)
        path = path.rstrip("/")

        # Check object type
        obj_type = await _get_git_object_type(snapshot_id, path)

        if obj_type is None:
            warnings.append(f"Path not found or invalid: {path}")
            omissions.append(Omission(path, "not_found", "explicit"))

        elif obj_type == "blob":
            # An explicitly-named file. Same gate as everything else.
            selected, omitted = await select_blobs(snapshot_id, [(path, "explicit")])
            warnings.extend(o.as_warning() for o in omitted)
            omissions.extend(omitted)
            _take_within_limit(expanded_files, cut, [b.path for b in selected], "explicit")

        elif obj_type == "tree":
            # A directory — expand, then gate. Discoveries are omitted quietly
            # (the caller did not name them); explicit paths are warned about.
            tree_files = await _git_ls_tree_z_name_only(snapshot_id, path)
            selected, tree_omitted = await select_blobs(
                snapshot_id, [(f, "discovered") for f in tree_files]
            )
            omissions.extend(tree_omitted)
            _take_within_limit(expanded_files, cut, [b.path for b in selected], "discovered")

        else:
            # #584: a real (if unusual) object type — e.g. `commit` for a
            # submodule gitlink, or `tag` — is not the same as "not found".
            # `Omission.reason` already documents `unknown_object` for this.
            warnings.append(f"Unknown object type '{obj_type}' for path: {path}")
            omissions.append(Omission(path, "unknown_object", "explicit"))

    # A file read through a later target is not left out.
    read = set(expanded_files)
    left_out = [o for p, o in cut.items() if p not in read]
    if left_out:
        # Said once, with the count: the paths themselves are on the receipt.
        warnings.append(
            f"Truncated at {MAX_FILES_EXPANSION} files. "
            f"{len(left_out)} more selected file(s) were not read."
        )
        omissions.extend(left_out)

    return expanded_files, bool(left_out), warnings, _one_row_per_path(omissions)


async def _discover_changed_files(
    git_root: Optional[str], snapshot_id: str, warnings: List[str]
) -> Tuple[int, List[str]]:
    """The files `snapshot_id` changed: (returncode, paths). Says what it did.

    Every way of reviewing nothing appends its own reason to ``warnings``; a
    missing parent is a discovery failure and must not read as "nothing
    reviewable" when the caller then stops (#704).
    """
    _subject = get_gate_subject()
    _base = _subject.diff_base if _subject is not None else None
    rc, changed = await _diff_tree_names(git_root, _base or f"{snapshot_id}^1", snapshot_id)
    if rc == 0:
        return rc, changed
    if _base:
        # ADR-057 D2: the caller named this base. No fallback to another one:
        # review nothing, and say why.
        warnings.append(
            f"could not diff {snapshot_id} against base {_base}; reviewing zero changed files"
        )
        return rc, []
    if await _is_shallow_repository(git_root):
        # In a shallow clone the boundary commit LOOKS parentless, so `--root`
        # would report its entire tree as added: review everything, hit the
        # input cap, and pass as UNCLEAR. That reopens the silent pass this
        # exists to close. Refuse.
        warnings.append(
            f"could not diff {snapshot_id} against its first parent: "
            f"this is a shallow clone and the parent was not fetched. "
            f"Fetch more history (actions/checkout fetch-depth: 0)"
        )
        return rc, []
    if await _commit_parents(git_root, snapshot_id) != []:
        # #865: the diff failed for a commit that has a parent, or whose
        # parents could not be read. That is not a root commit, and `--root`
        # would present its whole tree as the change.
        warnings.append(
            f"could not diff {snapshot_id} against its first parent; reviewing zero changed files"
        )
        return rc, []
    rc, changed = await _diff_tree_names(git_root, "--root", snapshot_id)
    if rc != 0:
        # #865: said only now that it is true; before, "reviewing the files it
        # added" was appended first and stood over a fallback that had failed.
        warnings.append(
            f"{snapshot_id} has no first parent (a root commit), and the --root "
            f"diff of it failed; reviewing zero changed files"
        )
        return rc, []
    warnings.append(
        f"{snapshot_id} has no first parent (a root commit); reviewing the files it added"
    )
    return rc, changed


async def _fetch_files_for_verification_async(
    snapshot_id: str,
    target_paths: Optional[List[str]] = None,
) -> str:
    """
    Fetch file contents for verification prompt (async version).

    Uses async subprocess to avoid blocking the event loop.
    Fetches multiple files concurrently for better performance.

    ADR-034 v2.6: Now supports directory expansion via _expand_target_paths().

    Args:
        snapshot_id: Git commit SHA
        target_paths: Optional list of specific paths (files or directories)

    Returns:
        Formatted string with file contents
    """
    content, _ = await _fetch_files_for_verification_async_with_metadata(snapshot_id, target_paths)
    return content


async def _fetch_files_for_verification_async_with_metadata(
    snapshot_id: str,
    target_paths: Optional[List[str]] = None,
    tier: str = "balanced",
    max_chars: Optional[int] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Fetch file contents for verification prompt with expansion metadata.

    ADR-034 v2.6: This is the core implementation that handles directory
    expansion and returns metadata about what was expanded.

    Issue #342: per-file and per-batch byte caps now scale with `tier`,
    derived from TIER_MAX_CHARS. Per-file truncation is surfaced as a
    structured warning in `expansion_warnings` instead of being silently
    dropped (the original `truncated` boolean was bound and discarded).

    Args:
        snapshot_id: Git commit SHA
        target_paths: Optional list of specific paths (files or directories)
        tier: Active tier name; controls per-file / per-batch char budgets
        max_chars: Room left for the returned text (#747); None = the tier cap

    Returns:
        Tuple of (formatted content string, metadata dict)
        Metadata includes: expanded_paths, paths_truncated, expansion_warnings
    """
    files_to_fetch: List[str] = []
    expansion_metadata: Dict[str, Any] = {
        "expanded_paths": [],
        "paths_truncated": False,
        "expansion_warnings": [],
    }
    all_omissions: List[Omission] = []
    git_root = await _get_git_root_async()

    # ADR-034 v2.6: Expand directories in target_paths
    #
    # #584: `target_paths` must be gated on `is not None`, not truthiness. An
    # explicit `target_paths=[]` means "review zero files" — a bare `if
    # target_paths:` treats that the same as `None` and falls through to the
    # "no target_paths given" branch below, silently fetching every changed
    # file instead of the zero files the caller asked for.
    if target_paths is not None:
        files_to_fetch, truncated, warnings, all_omissions = await _expand_target_paths(
            snapshot_id, target_paths
        )
        expansion_metadata["expanded_paths"] = files_to_fetch
        expansion_metadata["paths_truncated"] = truncated
        expansion_metadata["expansion_warnings"] = list(warnings)
    else:
        # If no target paths, get files changed in this commit.
        #
        # #704: the two-tree form `<sha>^1 <sha>` is load-bearing. The
        # one-argument form prints NOTHING for a merge commit, and a PR's CI
        # snapshot is exactly that: `github.sha` is the synthesised
        # `refs/pull/N/merge` commit. So the required quality gate sent the
        # council an empty subject on every PR. Diffing against the first
        # parent (the base branch) yields exactly the PR's changes.
        #
        # Not `-m --first-parent`: diff-tree ignores `--first-parent`, and `-m`
        # alone diffs against EVERY parent, which pulls in whatever the base
        # branch did meanwhile. For an ordinary commit the two-tree form is
        # identical to the one-argument form.
        #
        # `^1` does not resolve for a root commit, or in a shallow clone that
        # lacks the parent. Discovery then falls back to the one-argument form
        # with `--root` (a root commit's changes are every file it added), and
        # SAYS it fell back: a missing parent is a discovery failure, and must
        # not read as "nothing reviewable" when the caller then stops.
        try:
            semaphore = await _get_git_semaphore()
            async with semaphore:
                rc, changed = await _discover_changed_files(
                    git_root, snapshot_id, expansion_metadata["expansion_warnings"]
                )

            if rc == 0:
                # #543: THIS is the bug. These paths went straight to the
                # fetcher — no text check, no garbage check, no warning — so
                # `target_paths=None` (the default at run_verification and the
                # MCP verify tool) transmitted secrets, binaries and lockfiles.
                # Every candidate producer goes through the selector now.
                selected, omitted = await select_blobs(
                    snapshot_id, [(f, "discovered") for f in changed]
                )
                files_to_fetch = [b.path for b in selected]
                all_omissions = omitted
                expansion_metadata["expanded_paths"] = files_to_fetch
                expansion_metadata["expansion_warnings"].extend(o.as_warning() for o in omitted)
        except Exception as e:
            # #584: this used to be a bare `except Exception: pass` — a real
            # failure (missing git binary, corrupt repo, timeout) left
            # `files_to_fetch` at its initial empty list with no signal at
            # all. verify() would silently review zero files and report
            # clean coverage rather than surfacing that discovery itself
            # failed (a fail-open exactly where ADR-053's coverage-receipt
            # invariant says it must not be silent).
            logger.warning("git diff-tree discovery failed: %s", e)
            expansion_metadata["expansion_warnings"].append(
                f"git diff-tree discovery failed ({e}); reviewing zero changed files"
            )

    # #747: fit the files to the room the caller has left (the tier cap minus
    # the prompt around them), in review-value order. The receipt is built
    # AFTER fitting, so `reviewed` is what the council was actually shown.
    #
    # The raw fetch is CALLED here and nowhere else (test-pinned): the fitter
    # receives this closure, never the primitive, and only ever sees paths that
    # came out of `select_blobs`.
    cut_files: List[str] = []
    content, fit_warnings, not_fitted = (
        await assemble_subject(
            snapshot_id,
            files_to_fetch,
            tier,
            lambda sha, path, max_file_chars: _fetch_file_at_commit_async(
                sha, path, max_file_chars=max_file_chars
            ),
            max_chars,
            cut=cut_files,
        )
        if files_to_fetch
        else ("[No files specified and could not determine changed files]", [], [])
    )
    expansion_metadata["expansion_warnings"].extend(fit_warnings)
    expansion_metadata["coverage"] = coverage_receipt(
        target_paths,
        files_to_fetch,
        [{"path": o.path, "reason": o.reason, "origin": o.origin} for o in all_omissions],
        bool(expansion_metadata.get("paths_truncated")),
        not_fitted,
        partial=cut_files,
    )
    return content, expansion_metadata
