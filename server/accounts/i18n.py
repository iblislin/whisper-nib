# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The pages' two languages (#39): zh_TW and English.

The source strings are English; the zh_TW ones live in locale/zh_TW/LC_MESSAGES/accounts.po,
compiled to accounts.mo beside it (tools/update_accounts_translations.py writes both). English
needs no catalogue. In Python, `_()` / `ngettext()` translate at request time and `N_()` only
marks a string kept in a module table; in a template, `{{English text with $placeholders}}` is
translated and escaped before the values are filled in.

The language of a request is, in this order: the cookie the language switch sets, the browser's
Accept-Language, English. It is always one of LANGUAGES: what a client sends is only ever
compared with that list, never used in a path and never written into a page.
"""
import contextvars
import gettext as gettext_mod
import os
import re

from babel.core import negotiate_locale
from babel.numbers import format_decimal

DOMAIN = 'accounts'
LOCALE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'locale')
DEFAULT = 'en'
LANGUAGES = ('zh_TW', DEFAULT)
HTML_LANG = {'en': 'en', 'zh_TW': 'zh-Hant-TW'}         # <html lang>, Content-Language
NAMES = {'en': 'English', 'zh_TW': '繁體中文'}           # each in its own language, never translated
ACCEPT_MAX = 1000               # the longest Accept-Language header read

_TAG = re.compile(r'[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8})*')
_QUALITY = re.compile(r'(?:0(?:\.[0-9]{0,3})?|1(?:\.0{0,3})?)')

# translation() raises at import when a catalogue is missing: better than silent English
_CATALOGUES = {DEFAULT: gettext_mod.NullTranslations()}
_CATALOGUES.update({code: gettext_mod.translation(DOMAIN, LOCALE_DIR, languages=[code])
                    for code in LANGUAGES if code != DEFAULT})

_current = contextvars.ContextVar('whispernib_accounts_language', default=DEFAULT)


def from_header(header):
    """The language an Accept-Language header asks for, or None. Any Chinese tag means zh_TW,
    the only Chinese there is here."""
    wanted = []
    for item in (header or '')[:ACCEPT_MAX].split(','):
        tag, *params = [part.strip() for part in item.split(';')]
        quality = 1.0
        for param in params:
            name, _sep, value = param.partition('=')
            if name.strip().lower() == 'q':
                value = value.strip()
                quality = float(value) if _QUALITY.fullmatch(value) else 0.0
        if quality and _TAG.fullmatch(tag):
            primary = tag.split('-')[0].lower()
            wanted.append((quality, 'zh_TW' if primary == 'zh' else primary))
    wanted.sort(key=lambda entry: -entry[0])            # stable: equal quality keeps its order
    return negotiate_locale([name for _quality, name in wanted], LANGUAGES, sep='_')


def choose(cookie, header):
    """The language of a request: a listed cookie value, else the header's, else English."""
    if cookie in LANGUAGES:
        return cookie
    return from_header(header) or DEFAULT


def activate(code):
    """Make `code` (one of LANGUAGES) the current language; returns what reset() takes."""
    return _current.set(code if code in LANGUAGES else DEFAULT)


def reset(token):
    _current.reset(token)


def language():
    return _current.get()


def _(message):
    return _CATALOGUES[language()].gettext(message)


def ngettext(singular, plural, n):
    return _CATALOGUES[language()].ngettext(singular, plural, n)


def N_(message):
    """Mark `message` for the catalogue; translate it later with _()."""
    return message


def number(value, decimals=0):
    """`value` as the current language writes it, digits grouped."""
    pattern = '#,##0' + ('.' + '0' * decimals if decimals else '')
    return format_decimal(value, format=pattern, locale=language())
