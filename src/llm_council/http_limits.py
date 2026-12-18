"""Optional limits on what one HTTP request may ask for (#804).

A caller who may use the server can otherwise send a prompt of any length,
name any number of models, and start any number of runs at once, all on the
server's key. Three settings bound that. Each is OFF unless set: a default
that refused a request an earlier version served would be a breaking change.

- `LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS`: longest prompt, in characters (413).
- `LLM_COUNCIL_SERVE_MAX_MODELS`: most models one request may name (422).
- `LLM_COUNCIL_SERVE_MAX_CONCURRENT`: most council runs in progress in this
  process at once (429).

Reading and deciding are pure: settings and a request's sizes in, a refusal or
None out. `Slots` is the one piece of state, a counter the server owns.
"""

from typing import Mapping, NamedTuple, Optional, Sequence, Union

PROMPT_ENV = "LLM_COUNCIL_SERVE_MAX_PROMPT_CHARS"
MODELS_ENV = "LLM_COUNCIL_SERVE_MAX_MODELS"
CONCURRENT_ENV = "LLM_COUNCIL_SERVE_MAX_CONCURRENT"

#: Seconds a refused caller is told to wait before trying again.
RETRY_AFTER_SECONDS = 30


class Limits(NamedTuple):
    """None means no limit."""

    max_prompt_chars: Optional[int]
    max_models: Optional[int]
    max_concurrent: Optional[int]


class Refusal(NamedTuple):
    status: int
    reason: str


class Misconfigured(ValueError):
    """A limit is set to something that is not a whole number.

    Raised rather than ignored: a typo must not silently mean "no limit".
    The message names the variable and never repeats its value.
    """


def _limit(environ: Mapping[str, str], name: str) -> Optional[int]:
    text = environ.get(name, "").strip()
    if not text:
        return None
    # 18 digits is more than any real limit and far below the length at which
    # Python refuses to convert a string to an int.
    if not (text.isascii() and text.isdigit() and len(text) <= 18):
        raise Misconfigured(f"{name} must be a whole number of 0 or more (0 means no limit).")
    return int(text) or None


def from_env(environ: Mapping[str, str]) -> Limits:
    """The operator's limits. Unset, empty or 0 means no limit."""
    return Limits(
        _limit(environ, PROMPT_ENV), _limit(environ, MODELS_ENV), _limit(environ, CONCURRENT_ENV)
    )


def count_models(models: Union[None, str, Sequence[str]]) -> int:
    """How many models a request names, given a list or a comma-separated string."""
    if not models:
        return 0
    if isinstance(models, str):
        return sum(1 for part in models.split(",") if part.strip())
    return len(models)


def refusal(*, prompt: str, model_count: int, limits: Limits) -> Optional[Refusal]:
    """Why this request is too large, or None. Never echoes the request."""
    if limits.max_prompt_chars is not None and len(prompt) > limits.max_prompt_chars:
        return Refusal(
            413,
            f"The prompt is longer than this server allows "
            f"({limits.max_prompt_chars} characters, set by {PROMPT_ENV}).",
        )
    if limits.max_models is not None and model_count > limits.max_models:
        return Refusal(
            422,
            f"The request names more models than this server allows "
            f"({limits.max_models}, set by {MODELS_ENV}).",
        )
    return None


class Slots:
    """How many council runs are in progress in this process.

    The server runs on one event loop and neither method awaits, so a plain
    counter is enough.
    """

    def __init__(self) -> None:
        self.in_use = 0

    def take(self, limit: Optional[int]) -> bool:
        """Count one more run, unless that would pass the limit."""
        if limit is not None and self.in_use >= limit:
            return False
        self.in_use += 1
        return True

    def give(self) -> None:
        self.in_use = max(0, self.in_use - 1)
