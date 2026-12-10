# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Vendor the Fomantic-UI 2.9.4 CSS and fonts that the account service's web pages use.

    python tools/vendor_fomantic_css.py PACKAGE_DIR

PACKAGE_DIR is the unpacked `fomantic-ui` npm package (the folder holding `dist/` and
`package.json`; its version must be 2.9.4, the one fomantic-qt ports). The output goes to
server/accounts/static/fomantic/:

  fomantic.css   the minified component files the pages use, concatenated in a fixed order;
                 Fomantic's own licence comment stays at the top of every component
  fonts/         the four Latin faces of Lato (woff2) that site.css names

Two changes are made to the upstream text, and only these:

  - site.css declares each Lato face twice (a Latin subset and the full family) with a woff
    fallback. Only the four Latin-subset @font-face rules are kept, woff2 only, with the url
    rewritten from `../themes/default/assets/fonts/X.woff2` to `fonts/X.woff2` (the path the
    service serves them from). Characters outside the subset fall back to the system font.
  - nothing else is edited: the script refuses to finish when the result has an `@import`, an
    absolute URL outside a comment, or a `url()` that is not one of the shipped fonts, so a
    CDN or Google Fonts fetch cannot come in through an upstream update.

Run it again with a new package to update; review the diff.
"""
import os
import re
import shutil
import sys

VERSION = '2.9.4'
# The components the pages use (see .claude/rules/ui-design.md, "Web pages"), in cascade order.
COMPONENTS = ('reset', 'site', 'container', 'header', 'segment', 'button', 'input', 'form',
              'table', 'label', 'message', 'menu')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(REPO, 'server', 'accounts', 'static', 'fomantic')
FONT_PREFIX = '../themes/default/assets/fonts/'
FACE = re.compile(r'@font-face\{[^{}]*\}')
LATIN_URL = re.compile(r'url\(' + re.escape(FONT_PREFIX) + r'(LatoLatin-[A-Za-z]+\.woff2)\) '
                       r'format\("woff2"\),url\([^)]*\.woff\) format\("woff"\)')


def strip_faces(css):
    """site.css with only the Latin Lato faces left, woff2 only; returns (css, font names)."""
    fonts = []

    def keep(match):
        face = match.group(0)
        found = LATIN_URL.search(face)
        if not found:
            return ''                    # the full-family faces: not shipped
        fonts.append(found.group(1))
        return face.replace(found.group(0), 'url(fonts/%s) format("woff2")' % found.group(1))
    return FACE.sub(keep, css), fonts


def check(css, fonts):
    code = re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    problems = []
    if '@import' in code:
        problems.append('an @import')
    if re.search(r'https?://|//[a-z]', code):
        problems.append('an absolute URL outside a comment')
    for ref in re.findall(r'url\(([^)]*)\)', code):
        if ref.strip('\'"') not in ['fonts/' + f for f in fonts]:
            problems.append('url(%s)' % ref[:60])
    return problems


def main(argv):
    if len(argv) != 2:
        print('usage: vendor_fomantic_css.py PACKAGE_DIR (the unpacked fomantic-ui package)',
              file=sys.stderr)
        return 2
    package = argv[1]
    with open(os.path.join(package, 'package.json'), encoding='utf-8') as f:
        found = re.search(r'"version":\s*"([^"]+)"', f.read()).group(1)
    if found != VERSION:
        print('expected fomantic-ui %s, found %s' % (VERSION, found), file=sys.stderr)
        return 1
    parts, fonts = [], []
    for name in COMPONENTS:
        with open(os.path.join(package, 'dist', 'components', name + '.min.css'),
                  encoding='utf-8') as f:
            text = f.read()
        if name == 'site':
            text, fonts = strip_faces(text)
        parts.append(text.rstrip('\n'))
    css = '\n'.join(parts) + '\n'
    problems = check(css, fonts)
    if len(fonts) != 4 or problems:
        print('refusing to write: fonts %r, problems %r' % (fonts, problems), file=sys.stderr)
        return 1
    os.makedirs(os.path.join(OUT, 'fonts'), exist_ok=True)
    with open(os.path.join(OUT, 'fomantic.css'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(css)
    for font in fonts:
        shutil.copyfile(os.path.join(package, 'dist', 'themes', 'default', 'assets', 'fonts', font),
                        os.path.join(OUT, 'fonts', font))
    print('wrote %s (%d bytes) and %d fonts' % (os.path.join(OUT, 'fomantic.css'), len(css),
                                                len(fonts)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
