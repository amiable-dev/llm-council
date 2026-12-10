"""Council configuration getters (#720: moved below the orchestrators).

Every council module needs these, so they live in a leaf module that imports
nothing from the orchestrators or the stage modules. Always call a getter at the
point of use: reading config per call picks up changes without a restart.

DEPRECATED override (#778, removed in the next major release): a value assigned
to ``llm_council.council.COUNCIL_MODELS`` (or a sibling constant) still
overrides config, with a ``DeprecationWarning``. ``_check_patched_attr`` finds it
by reading that module's namespace from ``sys.modules``, the one place a
split-out module still reaches back to its origin. Do not add uses.

To override in a test: the getters for the ``council`` config section read
``_get_council_config``, so patch that one name (``tests/council_overrides.py``).
``_get_chairman_model`` (``chairman.resolve_chairman``) and ``_get_cache_enabled``
(``get_config().cache``) read elsewhere: patch the getter in the module that
calls it.
"""

import sys as _sys
import warnings as _warnings

from llm_council.chairman import resolve_chairman
from llm_council.unified_config import get_config

#: The module whose assigned attributes override config (deprecated, #778).
_PATCH_SURFACE = "llm_council.council"


def _get_council_config():
    """Get council config section."""
    return get_config().council


def _check_patched_attr(attr_name: str):
    """Return a value assigned to ``llm_council.council.<attr_name>``, if any.

    Deprecated (#778): the override still wins, and warns. An assigned ``None``
    is not an override.
    """
    module = _sys.modules.get(_PATCH_SURFACE)
    if module is not None and attr_name in module.__dict__:
        value = module.__dict__[attr_name]
        if value is not None:
            _warnings.warn(
                f"Assigning llm_council.council.{attr_name} to override configuration "
                "is deprecated and will stop working in the next major release. "
                "Set it in llm_council.yaml or the environment instead.",
                DeprecationWarning,
                stacklevel=3,
            )
        return value
    return None


def _get_council_models() -> list:
    """Get council models from unified config."""
    patched = _check_patched_attr("COUNCIL_MODELS")
    if patched is not None:
        return patched
    return _get_council_config().models


def _get_chairman_model() -> str:
    patched = _check_patched_attr("CHAIRMAN_MODEL")
    if patched is not None:
        return patched
    return resolve_chairman()  # #725, see chairman.py


def _get_chairman_disabled() -> bool:
    patched = _check_patched_attr("CHAIRMAN_DISABLED")
    if patched is not None:
        return patched
    return _get_council_config().chairman_disabled


def _get_synthesis_mode() -> str:
    patched = _check_patched_attr("SYNTHESIS_MODE")
    if patched is not None:
        return patched
    return _get_council_config().synthesis_mode


def _get_exclude_self_votes() -> bool:
    patched = _check_patched_attr("EXCLUDE_SELF_VOTES")
    if patched is not None:
        return patched
    return _get_council_config().exclude_self_votes


def _get_style_normalization():
    patched = _check_patched_attr("STYLE_NORMALIZATION")
    if patched is not None:
        return patched
    return _get_council_config().style_normalization


def _get_normalizer_model() -> str:
    patched = _check_patched_attr("NORMALIZER_MODEL")
    if patched is not None:
        return patched
    return _get_council_config().normalizer_model


def _get_max_reviewers():
    patched = _check_patched_attr("MAX_REVIEWERS")
    if patched is not None:
        return patched
    return _get_council_config().max_reviewers


def _get_cache_enabled() -> bool:
    patched = _check_patched_attr("CACHE_ENABLED")
    if patched is not None:
        return patched
    return get_config().cache.enabled
