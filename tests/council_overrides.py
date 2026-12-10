"""Shared test overrides for council configuration.

The getters for the ``council`` config section (models, chairman_disabled,
synthesis mode, ...) read one function, ``council_config._get_council_config``.
Patching that name reaches every module that uses one of those getters,
whichever module imported it. It does NOT reach the chairman
(``chairman.resolve_chairman``) or the cache switch (``get_config().cache``).
"""

from typing import Sequence
from unittest.mock import patch

from llm_council import council_config

_real_council_config = council_config._get_council_config


def council_models(models: Sequence[str]):
    """Patch the council member list, leaving every other setting as configured.

    Returns a ``patch`` object: use it in a ``with`` block. The real config is
    read on each call, so only ``models`` differs from an unpatched run.
    """
    return patch(
        "llm_council.council_config._get_council_config",
        side_effect=lambda: _real_council_config().model_copy(update={"models": list(models)}),
    )
