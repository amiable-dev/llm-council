"""Keep a caller's key out of the access log (GHSA-7xfc-m2wc-35q7).

`GET /v1/council/stream` accepts the caller's OpenRouter key as an `api_key`
query parameter, and uvicorn's access log writes the request line. This masks
the value before any handler formats the record.

It is a mitigation for OUR log only: a reverse proxy in front of the server
still sees the URL. The fix for callers is to send the key in the
`X-OpenRouter-API-Key` header or a POST body instead.
"""

import logging
import re
from typing import Any
from urllib.parse import unquote_plus

_ACCESS_LOGGER = "uvicorn.access"
# One `name=value` pair of a query string, as it appears in a logged URL.
_QUERY_PAIR = re.compile(r"([?&])([^=&\s\"']+)=([^&\s\"']*)")
_KEY_PARAMETER = "api_key"


def _mask(pair: "re.Match[str]") -> str:
    separator, name = pair.group(1), pair.group(2)
    # The server percent-decodes the name before reading it, so `api%5Fkey`
    # carries a key too. Compare the decoded name; keep the text as written.
    if unquote_plus(name).lower() != _KEY_PARAMETER:
        return pair.group(0)
    return f"{separator}{name}=[REDACTED]"


def redact(value: Any) -> Any:
    """Mask every `api_key=` value in a string; anything else is returned as is."""
    if not isinstance(value, str):
        return value
    return _QUERY_PAIR.sub(_mask, value)


class RedactKeys(logging.Filter):
    """Rewrites the record in place, so every handler sees the masked text."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(arg) for arg in record.args)
        elif isinstance(record.args, dict):
            record.args = {key: redact(arg) for key, arg in record.args.items()}
        return True


def install() -> None:
    """Attach the filter to uvicorn's access logger, once.

    A filter on the logger survives uvicorn's own logging configuration, which
    replaces handlers but not filters, so this works whether the app is started
    by `llm-council serve` or by `uvicorn llm_council.http_server:app`.
    """
    logger = logging.getLogger(_ACCESS_LOGGER)
    if not any(isinstance(existing, RedactKeys) for existing in logger.filters):
        logger.addFilter(RedactKeys())
