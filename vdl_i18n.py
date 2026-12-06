"""
Translation plumbing (v2.9.0 WP5). English only for now.

The English text is the key: tr("Library") looks "Library" up in the loaded
catalogue and returns the English text when there is no catalogue or no
entry. With no catalogue loaded - always, in 2.9 - tr() returns exactly the
text it was given, so the English app is unchanged byte for byte.

Placeholders use str.format names: tr("{n} queued", n=3). The text passed to
tr() is always a plain literal (tests/test_i18n.py checks this), so
tools/extract_strings.py can collect every string into locale/en.json, the
template for later translations (Swahili in v3.0).

Catalogues are JSON files, locale/<language>.json: {"English text":
"translation", ...}. A missing or empty entry, or a translation whose
placeholders do not match, falls back to the English text.

No Kivy here: the CLI and the tests can use it too.
"""

import json
import os

LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")

_catalogue = {}
_language = "en"


def tr(text, **fmt):
    """The text in the current language, with {name} placeholders filled in from fmt."""
    out = _catalogue.get(text) or text
    if not fmt:
        return out
    try:
        return out.format(**fmt)
    except (KeyError, IndexError, ValueError):
        # a translation with broken or different placeholders: use the English text
        return text.format(**fmt)


def set_language(language, folder=None):
    """Load locale/<language>.json; English (or None) means no catalogue.
    Returns True when the language is in use, False when it fell back to English."""
    global _catalogue, _language
    if not language or language == "en":
        _catalogue, _language = {}, "en"
        return True
    try:
        with open(os.path.join(folder or LOCALE_DIR, language + ".json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        _catalogue, _language = {}, "en"
        return False
    _catalogue = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and v}
    _language = language
    return True


def language():
    """The language in use ("en" when no catalogue is loaded)."""
    return _language
