"""Council configuration getters (#720: moved below the orchestrators).

Every council module needs these, so they live in a leaf module that imports
nothing from the orchestrators or the stage modules. Always call a getter at the
point of use: reading config per call picks up changes without a restart.

Test override surface: ``patch("llm_council.council.COUNCIL_MODELS", [...])``
sets an attribute on the ``council`` module, and the getters honour it. That
contract predates this module, so ``_check_patched_attr`` reads that module's
namespace from ``sys.modules``. It is a lookup, not an import: this module
works whether or not ``council`` has been loaded.
"""

import sys as _sys

from llm_council.chairman import resolve_chairman
from llm_council.unified_config import get_config

#: The module whose patched attributes override config (see the docstring).
_PATCH_SURFACE = "llm_council.council"


def _get_council_config():
    """Get council config section."""
    return get_config().council


def _check_patched_attr(attr_name: str):
    """Check if a module attribute was patched (for test support).

    When tests use `patch("llm_council.council.COUNCIL_MODELS", [...])`,
    the patch creates a real attribute on the module. We check for this
    to support test mocking while still using lazy loading in production.
    """
    module = _sys.modules.get(_PATCH_SURFACE)
    if module is not None:
        # Check if attribute exists directly on module (was patched)
        # but NOT in _DEPRECATED_CONFIG_ATTRS (which means it was set by test)
        if attr_name in module.__dict__:
            return module.__dict__[attr_name]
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
