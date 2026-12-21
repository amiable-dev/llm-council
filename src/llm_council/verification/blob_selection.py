"""``select_blobs``: the one place verify decides which files are reviewed (ADR-053).

Applies the policy in ``selection_policy`` in order (secret boundary, garbage,
ignore files, reviewability, decodability), asking ``git_queries`` for the facts
it needs, and returns ``(selected, omitted)``. Every candidate producer routes
through here.

``MAX_BLOB_SIZE_BYTES`` and ``DEFAULT_SELECTION_DECISIONS_PATH`` are read here:
patch them here. Split from ``file_ops.py`` (#720).
"""

import json
import logging
import time
from pathlib import Path
from typing import List, Optional, Tuple

from .constants import (
    MAX_BLOB_SIZE_BYTES,
)
from .git_queries import (
    _blob_sizes,
    _load_ignore_spec,
    _reviewability_attrs,
    _text_paths,
)
from .selection_policy import (
    Omission,
    SelectedBlob,
    _is_garbage_file,
    _is_secret_path,
    _is_text_file,
    file_selection_mode,
    review_svg_enabled,
)

# Same logger name as before the #720 split, so log filters keep matching.
from .gate_subject import get_gate_subject  # noqa: E402

logger = logging.getLogger("llm_council.verification.file_ops")


async def _apply_ignore(
    snapshot_id: str, candidates: List[Tuple[str, str]]
) -> Tuple[List[Tuple[str, str]], List[Omission]]:
    """Drop paths matched by the snapshot's ignore file (#554). Returns (kept, omitted)."""
    # ADR-057 D2: `gate` reads the ignore file from the base, so a PR cannot
    # hide its own files. No published subject (MCP/HTTP verify) ⇒ the snapshot.
    _subject = get_gate_subject()
    spec, _fname = await _load_ignore_spec(
        (_subject.ignore_from if _subject is not None else None) or snapshot_id
    )
    if spec is None:
        return candidates, []
    kept: List[Tuple[str, str]] = []
    omitted: List[Omission] = []
    for path, origin in candidates:
        if spec.match_file(path):
            omitted.append(Omission(path, "ignored", origin))
        else:
            kept.append((path, origin))
    return kept, omitted


async def _classify_reviewable(
    snapshot_id: str, candidates: List[Tuple[str, str]]
) -> Tuple[List[Tuple[str, str]], List[Omission]]:
    """Content-mode reviewability (ADR-053 Q2): drop generated/vendored/.svg noise.

    Returns (survivors, omitted); survivors then go to decodability (Q1).
    """
    attrs = await _reviewability_attrs(snapshot_id, [p for p, _ in candidates])
    survivors: List[Tuple[str, str]] = []
    omitted: List[Omission] = []
    svg_reviewable = review_svg_enabled()
    for path, origin in candidates:
        reason = attrs.get(path)
        if reason:
            omitted.append(Omission(path, reason, origin))
        elif Path(path).suffix.lower() == ".svg" and not svg_reviewable:
            omitted.append(Omission(path, "noise", origin))
        else:
            survivors.append((path, origin))
    return survivors, omitted


async def _classify_decodable(
    snapshot_id: str, candidates: List[Tuple[str, str]]
) -> Tuple[List[SelectedBlob], List[Omission]]:
    """Content-mode decodability (ADR-053 Q1): size cap → binary/text via git."""
    paths = [p for p, _ in candidates]
    sizes = await _blob_sizes(snapshot_id, paths)
    text = await _text_paths(snapshot_id, paths)
    selected: List[SelectedBlob] = []
    omitted: List[Omission] = []
    for path, origin in candidates:
        size = sizes.get(path)
        if size is not None and size > MAX_BLOB_SIZE_BYTES:
            omitted.append(Omission(path, "too_large", origin))
        elif path in text or size == 0:  # size==0 recovers empty blobs grep omits
            selected.append(SelectedBlob(path, origin))
        else:
            omitted.append(Omission(path, "binary", origin))
    return selected, omitted


async def select_blobs(
    snapshot_id: str,
    candidates: List[Tuple[str, str]],
) -> Tuple[List[SelectedBlob], List[Omission]]:
    """The single place selection policy is evaluated (#543, ADR-053 Q0/Q1).

    ``candidates`` are ``(path, origin)`` pairs. Origin is a property of each
    CANDIDATE, not of the call: one request mixes explicitly-named paths with
    directory-expanded discoveries.

    Order: Q3 secret boundary → Q2 garbage → Q1 decodability. Q3/Q2 are path-only
    and always run. Q1 depends on ``LLM_COUNCIL_FILE_SELECTION`` (#552):
    ``allowlist`` (default) uses the extension predicate and makes NO git call —
    byte-identical to pre-#552; ``content`` sniffs blob bytes via git; ``shadow``
    acts on the allowlist but logs what content would have changed.
    """
    mode = file_selection_mode()
    selected: List[SelectedBlob] = []
    omitted: List[Omission] = []
    # Q3 + Q2 first — a secret is denied even if it is text (#540/#548).
    survivors: List[Tuple[str, str]] = []
    for path, origin in candidates:
        if _is_secret_path(path):
            omitted.append(Omission(path, "denied_secret", origin))
        elif _is_garbage_file(path):
            omitted.append(Omission(path, "garbage", origin))
        else:
            survivors.append((path, origin))

    if mode == "content":
        # Q3b repo-owner ignore file (additive narrowing — Q3 secret already ran,
        # so a `!.env` cannot re-admit it), then Q2 reviewability, then Q1 decode.
        kept, om_ignore = await _apply_ignore(snapshot_id, survivors)
        reviewable, om_review = await _classify_reviewable(snapshot_id, kept)
        sel, om = await _classify_decodable(snapshot_id, reviewable)
        selected += sel
        omitted += om_ignore + om_review + om
        return selected, omitted

    # allowlist (and the acted-on half of shadow): sync extension predicate.
    for path, origin in survivors:
        if _is_text_file(path):
            selected.append(SelectedBlob(path, origin))
        else:
            omitted.append(Omission(path, "non-text", origin))

    if mode == "shadow" and survivors:
        try:
            ckept, _ci = await _apply_ignore(snapshot_id, survivors)
            creviewable, _cr = await _classify_reviewable(snapshot_id, ckept)
            csel, _com = await _classify_decodable(snapshot_id, creviewable)
            allow_set = {b.path for b in selected}
            content_set = {b.path for b in csel}
            would_add = sorted(content_set - allow_set)
            would_drop = sorted(allow_set - content_set)
            if would_add or would_drop:
                logger.info(
                    "LLM_COUNCIL_FILE_SELECTION=shadow: content would add %s, drop %s",
                    would_add, would_drop,
                )
            _log_shadow_decision(
                snapshot_id, len(survivors), len(selected), would_add, would_drop
            )
        except Exception:  # shadow telemetry must never break selection
            logger.debug("shadow content classification failed", exc_info=True)

    return selected, omitted


DEFAULT_SELECTION_DECISIONS_PATH = Path(".council") / "selection" / "decisions.jsonl"


def _log_shadow_decision(
    snapshot_id: str,
    candidates: int,
    selected: int,
    would_add: List[str],
    would_drop: List[str],
    path: Optional[Path] = None,
) -> None:
    """Append one shadow-mode selection record (#595). Paths only; soft-fail.

    Every shadow run is recorded — empty deltas included — so the #557 flip
    review can compute a delta *rate*, not just read the deltas.
    """
    p = path if path is not None else DEFAULT_SELECTION_DECISIONS_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": time.time(),
            "snapshot_id": snapshot_id,
            "candidates": candidates,
            "selected": selected,
            "would_add": would_add,
            "would_drop": would_drop,
        }
        with p.open("a") as fh:
            fh.write(json.dumps(record) + "\n")
    except Exception as exc:
        logger.debug("shadow selection decision log failed (%s)", exc)
