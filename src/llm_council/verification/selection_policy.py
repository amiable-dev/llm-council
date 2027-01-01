"""File-selection policy for verify: pure predicates and value types (ADR-053).

What counts as a secret, as garbage, as text; which ignore files are honoured;
and the ``SelectedBlob`` / ``Omission`` values selection produces. Nothing here
runs git, reads a file or keeps state, so every rule can be tested directly.
The two mode switches (``file_selection_mode``, ``review_svg_enabled``) read an
environment variable.

Split from ``file_ops.py`` (#720), which re-exports these names for callers.
"""

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .constants import (
    GARBAGE_FILENAMES,
    TEXT_EXTENSIONS,
)

# Same logger name as before the #720 split, so log filters keep matching.
logger = logging.getLogger("llm_council.verification.file_ops")


@dataclass(frozen=True)
class SelectedBlob:
    """A path that has passed selection. Only ``select_blobs`` mints these.

    The batch fetcher accepts nothing else, so "a path nobody filtered" cannot be
    fetched by forgetting a call. (The low-level ``_fetch_file_at_commit_async``
    still takes a ``str``: it is the raw ``git show <sha>:<path>`` primitive and
    has no notion of policy. The enforced invariant — pinned by an AST test — is
    that it has exactly one caller, inside the batch fetcher, which only ever
    iterates ``SelectedBlob``.)
    """

    path: str
    origin: str  # "explicit" (caller named it) | "discovered" (expansion/diff-tree)


@dataclass(frozen=True)
class Omission:
    """A candidate path that selection rejected, and why."""

    path: str
    reason: str  # binary | garbage | not_found | unknown_object | truncated (#865) | …
    origin: str

    def as_warning(self) -> str:
        return f"Skipped {self.reason} file: {self.path}"


# =============================================================================
# ADR-053 Q3a (#540, #548): compiled-in secret-path trust boundary.
#
# Checked BEFORE the text/garbage predicates and BEFORE any blob is fetched, on
# explicit and discovered paths alike. Case-insensitive on purpose: `Secrets.yaml`
# and `.Env` are real files, and for a security floor over-matching is the safe
# direction (an over-match is a diagnosable `denied_secret` in the receipt; an
# under-match is a silent leak). NOT overridable by any in-repo file.
# =============================================================================

# Exact basenames (compared lowercased).
_SECRET_NAMES = frozenset(
    {
        ".env",
        ".envrc",
        ".npmrc",
        ".yarnrc",
        ".pypirc",
        ".git-credentials",
        ".dockercfg",
        ".netrc",
        "_netrc",
        ".pgpass",
        ".htpasswd",
        ".s3cfg",
        ".boto",
        ".terraformrc",
        ".databrickscfg",
        "kubeconfig",
        "credentials",  # .aws/credentials, .gem/credentials (dir-qualified below too)
        "config.json",  # only under a docker/gcloud/azure dir — guarded below
        "terraform.tfvars",
        "secrets.yaml",
        "secrets.yml",
        # GHSA-mxj5-m23p-j8c8: the same stores under their other standard names.
        ".yarnrc.yml",  # Yarn Berry successor of .yarnrc (npmAuthToken)
        "settings-security.xml",  # Maven master password
        "application_default_credentials.json",  # gcloud ADC
        "credentials.json",  # Google OAuth client / service account downloads
        "client_secret.json",
        "secrets.json",
        "secret.json",
        "terraform.rc",  # Windows spelling of .terraformrc
        ".flaskenv",
        ".my.cnf",
        ".mylogin.cnf",
        ".vault-token",
        "wp-config.php",
        "local.settings.json",  # Azure Functions local secrets
    }
)


# Suffixes (lowercased). `.env.local`, `.env.production`, etc. are caught by the
# `.env.` prefix rule, not here.
_SECRET_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".keystore",
    ".jks",
    ".ovpn",
    ".asc",
    ".kubeconfig",
    ".auto.tfvars",
    # GHSA-mxj5-m23p-j8c8
    ".tfvars",  # any variables file, not only terraform.tfvars
    ".tfvars.json",
    ".tfstate",  # state holds every secret the plan touched
    ".tfstate.backup",
    ".env",  # production.env, app.env
    ".ppk",
    ".keytab",
    ".kdbx",
)


# Basename prefixes (lowercased).
_SECRET_PREFIXES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")


# Any path component equal to one of these ⇒ secret (dir-scoped secret stores).
_SECRET_DIRS = frozenset({".ssh", ".gnupg", ".aws", ".azure", ".kube", ".cargo", ".gem"})


# `<dir>/**` secret trees keyed by a leading component (broader than a basename
# match — everything under `.config/gcloud/` is a credential).
_SECRET_DIR_PREFIXES = (
    (".config", "gcloud"),
    (".config", "gh"),  # GHSA-mxj5: gh CLI hosts.yml (OAuth token)
    (".config", "containers"),
)

# A basename that is a secret only inside a given directory, so an ordinary
# file of the same name elsewhere is still reviewed.
_SECRET_NAMES_IN_DIR = ((".m2", "settings.xml"),)

# GHSA-mxj5: key files Google and Firebase issue, under every spelling they use
# (`service-account`, `service_account`, `serviceAccount`, `firebase-adminsdk`,
# `client_secret_<id>.apps.googleusercontent.com`).
_SECRET_JSON_MARKERS = (
    "service-account",
    "service_account",
    "serviceaccount",
    "firebase-adminsdk",
    "client_secret_",
)


# Template suffixes that are conventionally secret-free and are explicitly kept.
_TEMPLATE_SUFFIXES = (".example", ".sample", ".template")


def _is_secret_path(file_path: str) -> bool:
    """True if a path must never be transmitted (ADR-053 Q3a). Case-insensitive."""
    p = Path(file_path.lower())
    name = p.name
    parts = p.parts

    # Credential directories come first: a file inside one is not made safe by
    # a template suffix (GHSA-mxj5-m23p-j8c8).
    if any(part in _SECRET_DIRS for part in parts):
        return True
    for lead, sub in _SECRET_DIR_PREFIXES:
        if lead in parts and sub in parts:
            return True

    # Otherwise templates win: `.env.example` is not a secret even though
    # `.env.` matches.
    if name.endswith(_TEMPLATE_SUFFIXES):
        return False

    # `.env` and `.env.<anything-but-a-template>`
    if name == ".env" or name.startswith(".env."):
        return True

    if name in _SECRET_NAMES:
        # `config.json` is only a secret when directory-qualified, to avoid
        # denying an ordinary top-level `config.json` source file.
        if name == "config.json":
            return any(d in parts for d in (".docker", "docker"))
        return True

    if name.startswith(_SECRET_PREFIXES):
        return True
    if name.endswith(_SECRET_SUFFIXES):
        return True
    if any(d in parts and name == n for d, n in _SECRET_NAMES_IN_DIR):
        return True
    # Google / Firebase key files, by any of their spellings
    if name.endswith(".json") and any(marker in name for marker in _SECRET_JSON_MARKERS):
        return True
    return False


def file_selection_mode() -> str:
    """ADR-053 Q1: `LLM_COUNCIL_FILE_SELECTION` in {allowlist,content,shadow}.

    Invalid / unset ⇒ `content` — the default since the #557 flip (maintainer
    decision 2026-08-21): any text file is reviewed regardless of extension,
    closing the #542 silent-drop gap by default. Strictly stricter than the
    old allowlist default (nothing reviewed before stops being reviewed);
    `allowlist` remains the documented one-var opt-out restoring the pre-flip
    behavior exactly. The Q3 secret boundary and Q2 garbage filter always run
    first regardless of mode.
    """
    val = os.getenv("LLM_COUNCIL_FILE_SELECTION", "content").strip().lower()
    return val if val in ("allowlist", "content", "shadow") else "content"


# ADR-053 Q3b: AI-ignore family, highest precedence first. Vendor-neutral
# `.llmignore` leads; the rest interoperate (JetBrains AI reads .cursorignore/
# .codeiumignore/.aiexclude, Gemini's .aiexclude is gitignore syntax).
IGNORE_FILENAMES = (".llmignore", ".aiexclude", ".aiignore", ".cursorignore", ".codeiumignore")


def denylist_summary() -> List[str]:
    """Display-ready lines describing the compiled-in file-selection floor (#554).

    Returns the always-on secret-path patterns and the ignore-file family for
    `llm-council ignore --print-defaults`. These are static filename *patterns*
    (`.env`, `id_rsa`), never secret values — the whole point is to show them.
    """
    return [
        "# Compiled-in secret-path denylist (always on; not overridable):",
        "# exact basenames (case-insensitive):",
        *(f"  {n}" for n in sorted(_SECRET_NAMES)),
        "# suffixes:",
        "  " + " ".join(sorted(_SECRET_SUFFIXES)),
        "# basename prefixes:",
        "  " + " ".join(f"{p}*" for p in _SECRET_PREFIXES),
        "# secret directories (any path component):",
        "  " + " ".join(sorted(_SECRET_DIRS)),
        "# secret directory trees (compound path components):",
        "  " + " ".join(f"{lead}/{sub}/**" for lead, sub in _SECRET_DIR_PREFIXES),
        "# ignore-file family honored in content mode (first present wins):",
        "  " + " -> ".join(IGNORE_FILENAMES),
    ]


def review_svg_enabled() -> bool:
    """ADR-053 Q2: `.svg` is noise-by-default in content mode; this opts back in."""
    return os.getenv("LLM_COUNCIL_REVIEW_SVG", "").strip().lower() in ("true", "1", "yes")


def _is_text_file(file_path: str) -> bool:
    """Check if file has a text extension."""
    path = Path(file_path)
    suffix = path.suffix.lower()
    name = path.name.lower()

    # Check if full name matches (e.g., .gitignore, Makefile)
    if name in TEXT_EXTENSIONS or f".{name}" in TEXT_EXTENSIONS:
        return True

    # Check if extension matches
    if suffix and suffix in TEXT_EXTENSIONS:
        return True

    # Special case: files without extension that are likely text
    if not suffix and name in {"makefile", "dockerfile", "jenkinsfile", "cmakelists"}:
        return True

    # #548: config templates (`.env.example`, `foo.conf.sample`) are reviewable —
    # this is the convention #540 wanted to preserve. `.env` itself never reaches
    # here (the secret boundary denies it first, in select_blobs).
    if name.endswith(_TEMPLATE_SUFFIXES):
        return True

    return False


def _is_garbage_file(file_path: str) -> bool:
    """Check if a path is deny-listed noise (lockfiles, generated dirs).

    #543: this compared only ``Path(p).name``, so the DIRECTORY entries in
    ``GARBAGE_FILENAMES`` (``node_modules``, ``__pycache__``, ``.git``) never
    matched — ``Path("node_modules/react/index.js").name`` is ``index.js`` — and
    committed ``node_modules`` was reviewed. Every path component is checked now.
    """
    return any(part in GARBAGE_FILENAMES for part in Path(file_path).parts)
