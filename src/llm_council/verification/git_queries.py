"""The git commands file selection and fetching run against the repository (ADR-034/053).

Repository root, object types, tree listings, blob sizes, text detection,
attributes, ignore files, diffs and file contents at a commit, with the shared
concurrency limit and timeouts. All of it goes through ``git_exec.spawn_git``.
(``explain.py`` runs two read-only git commands of its own, also through
``spawn_git``.)

This module owns the git state tests reset or replace (``_cached_git_root``,
the semaphore, ``ASYNC_SUBPROCESS_TIMEOUT``, ``GIT_ARGV_BATCH_SIZE``): patch
them here. Split from ``file_ops.py`` (#720).
"""

import asyncio
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..log_safety import safe_log
from .constants import (
    ASYNC_SUBPROCESS_TIMEOUT,
    GIT_ARGV_BATCH_SIZE,
    MAX_FILE_CHARS,
)
from .git_exec import spawn_git
from .selection_policy import (
    IGNORE_FILENAMES,
)

# Same logger name as before the #720 split, so log filters keep matching.
logger = logging.getLogger("llm_council.verification.file_ops")


MAX_CONCURRENT_GIT_OPS = 10


# Cached git root to avoid repeated subprocess calls
_cached_git_root: Optional[str] = None


_git_root_lock = asyncio.Lock()


async def _get_git_root_async() -> Optional[str]:
    """
    Get the git repository root directory (async, cached).

    Uses async subprocess to avoid blocking the event loop.
    Result is cached to avoid repeated calls.

    Returns:
        Git repository root path or None if not in a git repo.
    """
    global _cached_git_root

    # Return cached value if available
    if _cached_git_root is not None:
        return _cached_git_root

    # Use lock to prevent multiple concurrent lookups
    async with _git_root_lock:
        # Double-check after acquiring lock
        if _cached_git_root is not None:
            return _cached_git_root

        try:
            proc = await spawn_git(
                "rev-parse",
                "--show-toplevel",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode == 0:
                _cached_git_root = stdout.decode("utf-8").strip()
                return _cached_git_root
        except Exception:
            pass

    return None


def _validate_file_path(file_path: str) -> bool:
    """
    Validate file path to prevent path traversal attacks.

    Args:
        file_path: Path to validate

    Returns:
        True if path is safe, False otherwise.
    """
    # Reject absolute paths
    if file_path.startswith("/") or file_path.startswith("\\"):
        return False

    # Reject path traversal attempts. #584: a substring check (`".." in
    # file_path`) over-rejects legitimate filenames that merely contain the
    # two characters (e.g. "version..txt") without being an actual ".."
    # path COMPONENT. Check components instead — this is strictly more
    # correct, not more permissive: it still catches ".." anywhere in the
    # path (leading, trailing, or nested), just not as a false positive on
    # an unrelated filename.
    if any(part == ".." for part in Path(file_path).parts):
        return False

    # Reject null bytes (path injection)
    if "\x00" in file_path:
        return False

    return True


# Thread-safe semaphore creation for async contexts
_semaphore_lock = asyncio.Lock()


_git_semaphore: Optional[asyncio.Semaphore] = None


async def _get_git_semaphore() -> asyncio.Semaphore:
    """
    Get or create the git semaphore for limiting concurrency.

    Thread-safe initialization using async lock.
    """
    global _git_semaphore

    if _git_semaphore is not None:
        return _git_semaphore

    async with _semaphore_lock:
        if _git_semaphore is None:
            _git_semaphore = asyncio.Semaphore(MAX_CONCURRENT_GIT_OPS)
        return _git_semaphore


# =============================================================================
# ADR-034 v2.6: Directory Expansion Helpers (Issues #307, #308, #309)
# =============================================================================


async def _get_git_object_type(snapshot_id: str, path: str) -> Optional[str]:
    """
    Get git object type for a path at a specific commit.

    Uses `git cat-file -t` to determine if path is a blob (file),
    tree (directory), or doesn't exist.

    Issue #307: Foundation helper for directory expansion.

    Args:
        snapshot_id: Git commit SHA
        path: Path relative to repo root

    Returns:
        "blob" for files, "tree" for directories, None for errors/not found.
    """
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()

    async with semaphore:
        try:
            proc = await spawn_git(
                "cat-file",
                "-t",
                f"{snapshot_id}:{path}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=git_root,
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
            )
            if proc.returncode == 0:
                return stdout.decode("utf-8").strip()
            # Issue #340: surface stderr instead of swallowing it silently.
            # Common cause: snapshot not in the daemon's local clone.
            stderr_text = stderr.decode("utf-8", errors="replace").strip()
            logger.warning(
                "git cat-file failed for %s:%s (rc=%s): %s",
                safe_log(snapshot_id),
                safe_log(path),
                proc.returncode,
                safe_log(stderr_text) or "<no stderr>",
            )
        except Exception as e:
            # Issue #340: log the exception so subprocess failures are
            # diagnosable (timeouts, missing git binary, etc).
            logger.warning(
                "git cat-file raised for %s:%s: %s", safe_log(snapshot_id), safe_log(path), e
            )

    return None


async def _git_ls_tree_z_name_only(snapshot_id: str, tree_path: str) -> List[str]:
    """
    List all files in a git tree recursively using NUL-delimited output.

    Uses `git ls-tree -rz --name-only` for safe parsing of filenames
    containing spaces, newlines, or other special characters.

    Skips symlinks (mode 120000) and submodules (mode 160000).

    Issue #308: Foundation helper for directory expansion.

    Args:
        snapshot_id: Git commit SHA
        tree_path: Path to directory relative to repo root

    Returns:
        List of file paths (with tree_path prepended).
    """
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()

    async with semaphore:
        try:
            # Use ls-tree with -z for NUL delimiters and --name-status to get modes
            # We need modes to skip symlinks and submodules
            proc = await spawn_git(
                "ls-tree",
                "-rz",  # Recursive, NUL-delimited
                f"{snapshot_id}:{tree_path}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=git_root,
            )
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
            )

            if proc.returncode != 0:
                # Issue #340: surface git stderr at WARN.
                stderr_text = stderr.decode("utf-8", errors="replace").strip()
                logger.warning(
                    "git ls-tree failed for %s:%s (rc=%s): %s",
                    safe_log(snapshot_id),
                    safe_log(tree_path),
                    proc.returncode,
                    safe_log(stderr_text) or "<no stderr>",
                )
                return []

            # Parse NUL-delimited output
            # Format: "mode type hash\tpath\0mode type hash\tpath\0..."
            output = stdout.decode("utf-8", errors="replace")
            files: List[str] = []

            for entry in output.split("\0"):
                if not entry.strip():
                    continue

                # Split mode/type/hash from path
                parts = entry.split("\t", 1)
                if len(parts) != 2:
                    continue

                metadata, file_path = parts
                mode_parts = metadata.split(" ")
                if len(mode_parts) < 2:
                    continue

                mode = mode_parts[0]
                obj_type = mode_parts[1]

                # Skip symlinks (120000) and submodules (160000)
                if mode in ("120000", "160000"):
                    continue

                # Only include blobs (files)
                if obj_type != "blob":
                    continue

                # Prepend tree path to get full path
                full_path = f"{tree_path}/{file_path}" if tree_path else file_path
                files.append(full_path)

            return files

        except Exception as e:
            # Issue #340: log so subprocess/timeout failures are diagnosable.
            logger.warning(
                "git ls-tree raised for %s:%s: %s", safe_log(snapshot_id), safe_log(tree_path), e
            )
            return []


async def _blob_sizes(snapshot_id: str, paths: List[str]) -> Dict[str, int]:
    """Byte size per path in the snapshot, via `git ls-tree` (#552).

    Serves the size cap AND empty-file disambiguation (an empty blob is text but
    `git grep` never lists it). Missing ⇒ absent from the returned map.

    #584: chunks `paths` across multiple git calls (`GIT_ARGV_BATCH_SIZE` per
    call) so a large candidate list cannot exceed the OS ARG_MAX and fail the
    whole call — which previously meant every one of those paths silently
    dropped out of the returned map with no error.
    """
    if not paths:
        return {}
    sizes: Dict[str, int] = {}
    for i in range(0, len(paths), GIT_ARGV_BATCH_SIZE):
        sizes.update(await _blob_sizes_chunk(snapshot_id, paths[i : i + GIT_ARGV_BATCH_SIZE]))
    return sizes


async def _blob_sizes_chunk(snapshot_id: str, paths: List[str]) -> Dict[str, int]:
    """One `git ls-tree` call's worth of `_blob_sizes` (caller chunks paths)."""
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()
    for fmt in ("--format=%(objectsize) %(path)", None):
        args = ["ls-tree", "-rz"]
        if fmt:
            args.append(fmt)
        else:
            args.insert(1, "-l")  # `-rl`: long listing, size in a fixed column
        args += [snapshot_id, "--", *paths]
        async with semaphore:
            try:
                proc = await spawn_git(
                    *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    cwd=git_root,
                )
                stdout, _ = await asyncio.wait_for(
                    proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
                )
            except Exception as e:
                logger.warning("git ls-tree (sizes) raised: %s", e)
                return {}
        if proc.returncode != 0:
            continue  # try the fallback format
        out = stdout.decode("utf-8", errors="replace")
        sizes: Dict[str, int] = {}
        for entry in out.split("\0"):
            if not entry.strip():
                continue
            if fmt:
                size_str, _, path = entry.partition(" ")
            else:
                # "<mode> <type> <hash> <size>\t<path>"
                meta, _, path = entry.partition("\t")
                size_str = meta.split()[-1]
            try:
                sizes[path] = int(size_str)
            except ValueError:
                continue
        return sizes
    return {}


async def _text_paths(snapshot_id: str, paths: List[str]) -> set:
    """Subset of `paths` git classifies as text (NUL rule + `.gitattributes`).

    `git --attr-source=<sha> grep -Iz --name-only -e '' <sha> -- <paths>`:
    `-I` applies git's own binary heuristic (NUL in first 8000 bytes), and
    `--attr-source=<sha>` honours `binary`/`-diff` from the SNAPSHOT's
    `.gitattributes` (a top-level git option, not a grep flag — verified 2.50.1).
    Exit 1 = "no text file matched", not an error. Empty blobs never appear here
    (they are recovered via `_blob_sizes` size==0 by the caller).

    #584: chunks `paths` (`GIT_ARGV_BATCH_SIZE` per call) to stay under the
    OS ARG_MAX on large candidate lists — see `_blob_sizes`.
    """
    if not paths:
        return set()
    result: set = set()
    for i in range(0, len(paths), GIT_ARGV_BATCH_SIZE):
        result |= await _text_paths_chunk(snapshot_id, paths[i : i + GIT_ARGV_BATCH_SIZE])
    return result


async def _text_paths_chunk(snapshot_id: str, paths: List[str]) -> set:
    """One `git grep` call's worth of `_text_paths` (caller chunks paths)."""
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()
    async with semaphore:
        try:
            proc = await spawn_git(
                f"--attr-source={snapshot_id}", "grep", "-Iz", "--name-only",
                "-e", "", snapshot_id, "--", *paths,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=git_root,
            )
            stdout, _ = await asyncio.wait_for(
                proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
            )
        except Exception as e:
            logger.warning("git grep (text sniff) raised: %s", e)
            return set()
    # rc 0 = matches, 1 = no matches (not an error), >1 = real failure.
    if proc.returncode not in (0, 1):
        logger.warning("git grep (text sniff) rc=%s", proc.returncode)
        return set()
    out = stdout.decode("utf-8", errors="replace")
    result = set()
    for entry in out.split("\0"):
        if not entry:
            continue
        # output is "<sha>:<path>"; strip the "<sha>:" prefix.
        _, _, path = entry.partition(":")
        result.add(path or entry)
    return result


async def _load_ignore_spec(snapshot_id: str):
    """First present ignore file from the snapshot → a pathspec matcher (#554).

    Returns ``(spec, filename)`` or ``(None, None)``. Read via ``git show`` so the
    rules come from the snapshot, not the worktree. Only the highest-precedence
    file present is consulted (like the vendors, not merged).
    """
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()
    for fname in IGNORE_FILENAMES:
        async with semaphore:
            try:
                proc = await spawn_git(
                    "show", f"{snapshot_id}:{fname}",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=git_root,
                )
                stdout, _ = await asyncio.wait_for(
                    proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
                )
            except Exception:
                continue
        if proc.returncode != 0:
            continue  # not present at this snapshot
        try:
            import pathspec

            spec = pathspec.PathSpec.from_lines(
                "gitwildmatch", stdout.decode("utf-8", errors="replace").splitlines()
            )
            return spec, fname
        except Exception as e:  # a malformed ignore file must never break selection
            logger.warning("failed to parse %s: %s", fname, e)
            return None, None
    return None, None


async def _reviewability_attrs(snapshot_id: str, paths: List[str]) -> Dict[str, str]:
    """Map path → "generated"/"vendored" from the SNAPSHOT's linguist attributes.

    `git --attr-source=<sha> check-attr -z linguist-generated linguist-vendored`
    (#553, ADR-053 Q2). `-z` output is flat NUL triples `path\\0attr\\0value`;
    a value of `set` means the attribute applies. `generated` wins if both are set.

    #584: chunks `paths` (`GIT_ARGV_BATCH_SIZE` per call) to stay under the
    OS ARG_MAX on large candidate lists — see `_blob_sizes`.
    """
    if not paths:
        return {}
    out: Dict[str, str] = {}
    for i in range(0, len(paths), GIT_ARGV_BATCH_SIZE):
        out.update(
            await _reviewability_attrs_chunk(snapshot_id, paths[i : i + GIT_ARGV_BATCH_SIZE])
        )
    return out


async def _reviewability_attrs_chunk(snapshot_id: str, paths: List[str]) -> Dict[str, str]:
    """One `git check-attr` call's worth of `_reviewability_attrs` (caller chunks)."""
    git_root = await _get_git_root_async()
    semaphore = await _get_git_semaphore()
    async with semaphore:
        try:
            proc = await spawn_git(
                f"--attr-source={snapshot_id}", "check-attr", "-z",
                "linguist-generated", "linguist-vendored", "--", *paths,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, cwd=git_root,
            )
            stdout, _ = await asyncio.wait_for(
                proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT
            )
        except Exception as e:
            logger.warning("git check-attr raised: %s", e)
            return {}
    if proc.returncode != 0:
        return {}
    fields = stdout.decode("utf-8", errors="replace").split("\0")
    out: Dict[str, str] = {}
    # consume flat triples; ignore a trailing empty field from the final NUL
    for i in range(0, len(fields) - 2, 3):
        path, attr, value = fields[i], fields[i + 1], fields[i + 2]
        if value != "set":
            continue
        if attr == "linguist-generated":
            out[path] = "generated"  # generated wins over vendored
        elif attr == "linguist-vendored":
            out.setdefault(path, "vendored")
    return out


# =============================================================================
# End ADR-034 v2.6 Directory Expansion Helpers
# =============================================================================


async def _wait_killed_process(proc: "asyncio.subprocess.Process") -> None:
    """Bounded wait for an already-killed process to reap.

    SIGKILL should terminate a process almost immediately regardless of what
    syscall it's blocked in, but "should" is not "must never hang" — this
    still uses a short bound rather than a bare ``await proc.wait()`` so a
    truly wedged process (e.g. stuck in an uninterruptible kernel state)
    can't reintroduce the same unbounded-hang class this helper exists to
    close. A short, fixed bound is used rather than ``ASYNC_SUBPROCESS_TIMEOUT``
    — a killed process reaping is expected to be near-instant, not a full
    request-level wait.
    """
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        logger.warning("process did not reap within 2s after kill() — abandoning wait")


async def _fetch_file_at_commit_async(
    snapshot_id: str,
    file_path: str,
    max_file_chars: Optional[int] = None,
) -> Tuple[str, bool]:
    """
    Fetch file contents from git at a specific commit (async version).

    Uses asyncio.create_subprocess_exec to avoid blocking the event loop.
    Uses semaphore to limit concurrent git operations (DoS prevention).
    Uses streaming read to avoid buffering entire large files (DoS prevention).

    Args:
        snapshot_id: Git commit SHA
        file_path: Path to file relative to repo root
        max_file_chars: Per-call cap on bytes read and final content length.
            Defaults to the legacy MAX_FILE_CHARS constant when None.
            Issue #342: the multi-file fetcher passes a tier-derived value
            so a single big file is not silently amputated to 15K when the
            tier budget is 50K.

    Returns:
        Tuple of (content, was_truncated)
    """
    limit = MAX_FILE_CHARS if max_file_chars is None else max_file_chars

    # Validate file path to prevent path traversal
    if not _validate_file_path(file_path):
        return f"[Error: Invalid file path: {file_path}]", False

    # Get git root for reliable CWD (avoids CWD dependency)
    git_root = await _get_git_root_async()

    # Acquire semaphore to limit concurrent git operations
    semaphore = await _get_git_semaphore()
    async with semaphore:
        try:
            proc = await spawn_git(
                "show",
                f"{snapshot_id}:{file_path}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=git_root,  # Use git root to avoid CWD dependency
            )

            # Stream read to avoid buffering entire file (DoS prevention)
            chunks: List[bytes] = []
            bytes_read = 0
            truncated = False

            try:
                assert proc.stdout is not None  # Type narrowing for mypy

                async def read_with_limit() -> None:
                    """Read chunks until limit or EOF."""
                    nonlocal bytes_read, truncated
                    while bytes_read < limit:
                        # Read in chunks of 8KB
                        chunk = await proc.stdout.read(8192)  # type: ignore[union-attr]
                        if not chunk:
                            break
                        chunks.append(chunk)
                        bytes_read += len(chunk)

                    # Check if there's more data (truncation needed)
                    if bytes_read >= limit:
                        extra = await proc.stdout.read(1)  # type: ignore[union-attr]
                        if extra:
                            truncated = True
                            # Kill process to avoid wasting resources on remaining data
                            proc.kill()
                            # ...and discard the rest to EOF: an unread
                            # stdout made proc.wait() below hang (see there).
                            # Capped: a killed child leaves little behind.
                            for _ in range(64):
                                if not await proc.stdout.read(65536):  # type: ignore[union-attr]
                                    break

                await asyncio.wait_for(read_with_limit(), timeout=ASYNC_SUBPROCESS_TIMEOUT)

            except asyncio.TimeoutError:
                proc.kill()
                await _wait_killed_process(proc)
                return f"[Error: Timeout reading {file_path}]", False

            # Wait for process to complete (already killed if truncated).
            #
            # Bounded, because up to Python 3.12 asyncio only wakes wait()
            # once EVERY pipe has disconnected, not when the process exits. A
            # pipe whose reader has paused with data still buffered never
            # disconnects, so wait() can block on a dead process. The drain
            # above closes the stdout case (a file past ~160 KB: CHANGELOG.md
            # on every council-gate run); a child writing >128 KB of stderr
            # would still land here. This runs BEFORE the ADR-040 global
            # deadline starts, so nothing else bounds it.
            try:
                await asyncio.wait_for(proc.wait(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
            except asyncio.TimeoutError:
                logger.warning(
                    "git show for %s:%s did not report exit within %ss — "
                    "likely an undrained stdout/stderr pipe; force-killed",
                    safe_log(snapshot_id),
                    safe_log(file_path),
                    ASYNC_SUBPROCESS_TIMEOUT,
                )
                proc.kill()
                await _wait_killed_process(proc)
                return f"[Error: git show for {file_path} hung after producing output — killed]", False

            if proc.returncode != 0 and not truncated:
                # Only check return code if we didn't kill it for truncation
                # Try to read stderr for error message
                stderr_data = b""
                if proc.stderr:
                    try:
                        stderr_data = await asyncio.wait_for(proc.stderr.read(1024), timeout=1)
                    except Exception:
                        pass
                # #584: stderr_data was read but never used — the error message
                # was a generic "could not read", discarding git's own (often
                # much more specific) explanation of what went wrong.
                detail = stderr_data.decode("utf-8", errors="replace").strip()
                suffix = f": {detail}" if detail else ""
                return f"[Error: Could not read {file_path} at {snapshot_id}{suffix}]", False

            # Combine chunks and decode
            content_bytes = b"".join(chunks)
            content = content_bytes.decode("utf-8", errors="replace")

            if truncated or len(content) > limit:
                content = (
                    content[:limit]
                    + f"\n\n... [truncated, original file larger than {limit} chars]"
                )
                truncated = True

            return content, truncated

        except Exception as e:
            return f"[Error: {e}]", False


async def _is_shallow_repository(git_root: Optional[str]) -> bool:
    proc = await spawn_git(
        "rev-parse",
        "--is-shallow-repository",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=git_root,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
    return stdout.decode("utf-8").strip() == "true"


async def _commit_parents(git_root: Optional[str], sha: str) -> Optional[List[str]]:
    """Parents of `sha`: `[]` for a root commit, None when they cannot be read.

    #865: "the first-parent diff failed" is not "this commit has no parent".
    """
    proc = await spawn_git(
        "rev-list",
        "--parents",
        "-n",
        "1",
        sha,
        "--",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=git_root,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
    tokens = stdout.decode("utf-8").split()
    if proc.returncode != 0 or not tokens:
        return None
    return tokens[1:]


async def _diff_tree_names(git_root: Optional[str], *revs: str) -> Tuple[int, List[str]]:
    """`git diff-tree --no-commit-id --name-only -r <revs>`: (returncode, paths)."""
    proc = await spawn_git(
        "diff-tree",
        "--no-commit-id",
        "--name-only",
        "-r",
        *revs,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=git_root,  # Use git root to avoid CWD dependency
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=ASYNC_SUBPROCESS_TIMEOUT)
    rc = proc.returncode if proc.returncode is not None else 1
    return rc, [f for f in stdout.decode("utf-8").strip().split("\n") if f]
