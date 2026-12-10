"""Council configuration getters (#720: moved below the orchestrators).

Every council module needs these, so they live in a leaf module that imports
nothing from the orchestrators or the stage modules. Always call a getter at the
point of use: reading config per call picks up changes without a restart.

The getters for the ``council`` config section read ``_get_council_config``, so
a test overrides those settings by patching that one name
(``tests/council_overrides.py``). Two getters read elsewhere:
``_get_chairman_model`` (``chairman.resolve_chairman``) and
``_get_cache_enabled`` (``get_config().cache``).
"""

from llm_council.chairman import resolve_chairman
from llm_council.unified_config import get_config


def _get_council_config():
    """Get council config section."""
    return get_config().council


def _get_council_models() -> list:
    """Get council models from unified config."""
    return _get_council_config().models


def _get_chairman_model() -> str:
    return resolve_chairman()  # #725, see chairman.py


def _get_chairman_disabled() -> bool:
    return _get_council_config().chairman_disabled


def _get_synthesis_mode() -> str:
    return _get_council_config().synthesis_mode


def _get_exclude_self_votes() -> bool:
    return _get_council_config().exclude_self_votes


def _get_style_normalization():
    return _get_council_config().style_normalization


def _get_normalizer_model() -> str:
    return _get_council_config().normalizer_model


def _get_max_reviewers():
    return _get_council_config().max_reviewers


def _get_cache_enabled() -> bool:
    return get_config().cache.enabled
