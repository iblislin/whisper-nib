#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The account service's gettext catalogue (#39): extract the strings of server/accounts/ (the
Python `_()`, `N_()`, `ngettext()` calls and the templates' {{marked}} texts), merge them into
server/accounts/locale/zh_TW/LC_MESSAGES/accounts.po and compile accounts.mo beside it.

    python tools/update_accounts_translations.py           # after changing a string: update, then
                                                           # fill the empty msgstr, then run again
    python tools/update_accounts_translations.py --check   # exit 1 if a file is out of date

Needs Babel (server/requirements-dev.txt). A removed string is dropped from the .po.
tests/test_accounts_i18n.py runs the same checks.
"""
import argparse
import io
import os
import re
import sys

from babel.messages.catalog import Catalog
from babel.messages.extract import extract
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po, write_po

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACCOUNTS = os.path.join(REPO, 'server', 'accounts')
LOCALE = 'zh_TW'
PO = os.path.join(ACCOUNTS, 'locale', LOCALE, 'LC_MESSAGES', 'accounts.po')
MO = PO[:-3] + '.mo'
# the same marker accounts/app.py renders
MARKER = re.compile(r'\{\{(.+?)\}\}', re.S)
KEYWORDS = {'_': None, 'N_': None, 'ngettext': (1, 2)}
# the licence lines first, as in every file of the repository (tests/test_licensing.py)
HEADER = '''# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Traditional Chinese (Taiwan) for the WhisperNib account service pages.
# Updated by tools/update_accounts_translations.py; the wording follows the desktop app's
# (translations/whisperwriter_zh_TW.ts).'''


def messages():
    """[(msgid, 'file:line')] of every string the pages show, in file order. A plural msgid is a
    (singular, plural) pair."""
    found = []
    for name in sorted(os.listdir(ACCOUNTS)):
        if not name.endswith('.py') or name == 'i18n.py':
            continue
        with open(os.path.join(ACCOUNTS, name), 'rb') as f:
            data = io.BytesIO(f.read())
        for line, message, _comments, _context in extract('python', data, keywords=KEYWORDS):
            found.append((message, ('accounts/' + name, line)))
    folder = os.path.join(ACCOUNTS, 'templates')
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding='utf-8') as f:
            text = f.read()
        for match in MARKER.finditer(text):
            found.append((' '.join(match.group(1).split()),
                          ('accounts/templates/' + name, text.count('\n', 0, match.start()) + 1)))
    return found


def read_catalogue():
    if not os.path.exists(PO):
        return Catalog(locale=LOCALE)
    with open(PO, 'rb') as f:
        return read_po(f, locale=LOCALE)


def merged(old):
    """A catalogue of the current strings, with the translations `old` has for them."""
    catalogue = Catalog(locale=LOCALE, project='WhisperNib account service', version='1',
                        header_comment=HEADER, fuzzy=False, charset='utf-8',
                        creation_date=old.creation_date, revision_date=old.revision_date,
                        copyright_holder='Iblis Lin', last_translator='Iblis Lin',
                        language_team='zh_TW', msgid_bugs_address='iblis@apache.org')
    for message, (path, line) in messages():
        known = old.get(message[0] if isinstance(message, tuple) else message)
        catalogue.add(message, string=known.string if known else None, locations=[(path, line)])
    return catalogue


def po_bytes(catalogue):
    out = io.BytesIO()
    write_po(out, catalogue, width=100, omit_header=False, sort_output=True,
             include_lineno=False)
    return out.getvalue()


def mo_bytes(catalogue):
    out = io.BytesIO()
    write_mo(out, catalogue)
    return out.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='change nothing; exit 1 if stale')
    args = parser.parse_args(argv)
    catalogue = merged(read_catalogue())
    wanted = {PO: po_bytes(catalogue), MO: mo_bytes(catalogue)}
    stale = []
    for path, data in wanted.items():
        try:
            with open(path, 'rb') as f:
                same = f.read() == data
        except FileNotFoundError:
            same = False
        if not same:
            stale.append(os.path.relpath(path, REPO))
            if not args.check:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'wb') as f:
                    f.write(data)
    missing = [m.id for m in catalogue if m.id and not all(
        m.string if isinstance(m.string, (list, tuple)) else [m.string])]
    for msgid in missing:
        print('untranslated: %r' % (msgid,))
    print('%d strings, %d untranslated, %s: %s' % (
        len(catalogue), len(missing), 'stale' if args.check else 'written',
        ', '.join(stale) or 'nothing'))
    return 1 if args.check and (stale or missing) else 0


if __name__ == '__main__':
    sys.exit(main())
