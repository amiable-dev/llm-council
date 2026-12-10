"""Shared test overrides for council configuration.

The council config getters (``llm_council.council_config``) all read one
function, ``_get_council_config``. Patching that single name reaches every
module that uses a getter, whichever module imported it.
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
