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

_ACCESS_LOGGER = "uvicorn.access"
_KEY_IN_QUERY = re.compile(r"([?&]api_key=)[^&\s\"']*", re.IGNORECASE)


def redact(value: Any) -> Any:
    """Mask every `api_key=` value in a string; anything else is returned as is."""
    if not isinstance(value, str):
        return value
    return _KEY_IN_QUERY.sub(r"\1[REDACTED]", value)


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
