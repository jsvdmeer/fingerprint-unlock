"""Translations: English source strings, other languages via gettext.

The language follows the system (LANGUAGE / LC_ALL / LC_MESSAGES / LANG)
unless the user picked one in the settings.
"""

import gettext
import os

DOMAIN = "fingerprint-unlock"

# Languages shipped with the program (code, name in that language).
LANGUAGES = [("en", "English"), ("nl", "Nederlands")]

_translation = gettext.NullTranslations()


def _localedir():
    env = os.environ.get("FINGERPRINT_UNLOCK_LOCALEDIR")
    if env:
        return env
    # Running from a source checkout: use the freshly built catalogs.
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dev = os.path.join(here, "build", "locale")
    if os.path.isdir(dev):
        return dev
    return "/usr/share/locale"


def init(language="system"):
    """Load the catalog for @language ("system", "en", "nl", ...)."""
    global _translation
    languages = None if language in (None, "", "system") else [language]
    _translation = gettext.translation(DOMAIN, _localedir(), languages=languages,
                                       fallback=True)


def _(message):
    return _translation.gettext(message)


def ngettext(singular, plural, n):
    return _translation.ngettext(singular, plural, n)


def N_(message):
    """Mark a string for translation without translating it yet."""
    return message
