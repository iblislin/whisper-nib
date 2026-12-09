# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The content steps of the post-processing pipeline, as pure functions of (text, options).

Content steps are the ones that depend on the language and not on how the text is inserted:
drop U+FFFD and strip, OpenCC conversion with a keep list, replacements, exclamation-to-period,
punctuation collapse, CJK-Latin spacing. The typing steps (remove the trailing period, add a
trailing space, lower case) depend on the insertion target and stay in
whisperwriter.transcription.

The module is shared by the app and by a server that post-processes for its clients, so it
imports nothing from the application: no Qt, no ConfigManager, no config_models. The options
arrive as a mapping (the `post_processing` section, or a request's `post_processing` object).
Messages go to a log sink that is silent until set_logger() installs one: a server must not
write replacement rules into its logs, and the app installs ConfigManager.console_print.

Specification: docs/rewrite-specs/transcription.md; the replacements DSL is specified by
docs/replacements-dsl.md and tests/replacements_dsl_cases.json. Behaviour marked
"(spec quirk, kept)" is reproduced on purpose and pinned by a test.

The opencc package is imported inside the function that needs it, so that importing this
module never requires it (the command line tool is used when it is on PATH).
"""
import functools
import re
import shutil
import subprocess
import sys
import threading

REPLACEMENT_MALFORMED = 'malformed'
REPLACEMENT_LOOSE_NON_ASCII = 'loose_non_ascii'

OPENCC_CLI_TIMEOUT_SECONDS = 10

_logger = None


def set_logger(logger):
    """Send the messages of the passes to logger(message); None silences them again."""
    global _logger
    _logger = logger


def _say(message):
    """Pass message to the installed log sink, looked up at call time. Silent by default."""
    if _logger is not None:
        _logger(message)


def _comma_items(text):
    return [part.strip() for part in (text or '').split(',') if part.strip()]


def _list_items(value):
    """The items of a list setting: a list gives its non-blank strings, trimmed; a legacy
    comma-separated string is split; None or anything else is the empty list.

    The same contract as config_models.list_items (tests/test_postprocess.py pins the two
    together); copied here because config_models pulls in pydantic and Qt translation.
    """
    if isinstance(value, str):
        return _comma_items(value)
    if isinstance(value, (list, tuple)):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


# ---------------------------------------------------------------------------------------------
# Punctuation and spacing passes
# ---------------------------------------------------------------------------------------------

_COLLAPSIBLE = '，。：；！？、,:;!?'
_COLLAPSIBLE_RUN = re.compile('[' + re.escape(_COLLAPSIBLE) + ']{2,}')

_HAN = '㐀-䶿一-鿿豈-﫿'
_LATIN_OR_DIGIT = 'A-Za-z0-9'
_FULLWIDTH_MARKS = '，。、；：？！（）「」『』【】〈〉《》…'
_HAN_THEN_LATIN = re.compile(f'([{_HAN}])([{_LATIN_OR_DIGIT}])')
_LATIN_THEN_HAN = re.compile(f'([{_LATIN_OR_DIGIT}])([{_HAN}])')
_SPACES_BEFORE_MARK = re.compile(' +(?=[' + re.escape(_FULLWIDTH_MARKS) + '])')
_SPACES_AFTER_MARK = re.compile('(?<=[' + re.escape(_FULLWIDTH_MARKS) + ']) +')


def drop_unmatched_close_paren(text):
    """Remove every full-width '）' that closes nothing; unclosed '（' and ASCII parens stay."""
    depth = 0
    kept = []
    for ch in text:
        if ch == '（':
            depth += 1
        elif ch == '）':
            if depth == 0:
                continue
            depth -= 1
        kept.append(ch)
    return ''.join(kept)


def collapse_punctuation(text):
    """Reduce each run of two or more marks from _COLLAPSIBLE to its last mark.

    Ellipses are not collapsible and a space breaks a run. Unmatched full-width closing
    parentheses are dropped afterwards.
    """
    collapsed = _COLLAPSIBLE_RUN.sub(lambda m: m.group(0)[-1], text)
    return drop_unmatched_close_paren(collapsed)


# What counts as CJK context for a half-width '!' (rc.6 item 7): Han, kana, and full-width
# punctuation (the marks above, CJK Symbols and Punctuation, the full-width forms of ASCII
# punctuation; full-width letters and digits are not punctuation).
_CJK_CONTEXT = re.compile(
    f'[{_HAN}぀-ヿㇰ-ㇿｦ-ﾟ　-〿'
    '＀-／：-＠［-｀｛-･'
    + re.escape(_FULLWIDTH_MARKS) + ']')


def exclamation_to_period(text):
    """Turn every exclamation mark into the period that fits its context.

    '！' -> '。'. A half-width '!' is '。' when the nearest non-space character before it (in
    the text as converted so far, so '好!!' is '好。。') is CJK (_CJK_CONTEXT), and '.' after
    anything else or at the start. Other exclamation forms (﹗ ︕ ‼) are not touched.
    """
    out = []
    for ch in text:
        if ch == '！':
            out.append('。')
        elif ch == '!':
            before = next((c for c in reversed(out) if not c.isspace()), '')
            out.append('。' if before and _CJK_CONTEXT.match(before) else '.')
        else:
            out.append(ch)
    return ''.join(out)


def cjk_latin_spacing(text):
    """Space Han characters from adjacent ASCII letters/digits, unspace full-width marks.

    Only U+0020 spaces are removed around the marks. Spaces that already separate Han and
    Latin text are left alone.
    """
    text = _HAN_THEN_LATIN.sub(r'\1 \2', text)
    text = _LATIN_THEN_HAN.sub(r'\1 \2', text)
    text = _SPACES_BEFORE_MARK.sub('', text)
    return _SPACES_AFTER_MARK.sub('', text)


# ---------------------------------------------------------------------------------------------
# OpenCC script conversion
# ---------------------------------------------------------------------------------------------

# One opencc.OpenCC per config name (rc.8 item 2). Building one loads its dictionaries inside
# C++ while holding the GIL (about 90 ms cold, 6 ms warm for s2tw), which freezes any thread
# that needs the GIL meanwhile, the GUI animation included. So each converter is built once,
# under this lock, and reused. A failed build raises and is not stored, so the next call retries.
_OPENCC_CONVERTERS = {}
_OPENCC_LOCK = threading.Lock()


def _opencc_converter(opencc_config):
    """The shared converter for opencc_config, built on first use. Raises if it cannot be built."""
    with _OPENCC_LOCK:
        converter = _OPENCC_CONVERTERS.get(opencc_config)
        if converter is None:
            import opencc
            converter = opencc.OpenCC(opencc_config)
            _OPENCC_CONVERTERS[opencc_config] = converter
        return converter


def _clear_opencc_converters():
    """Forget every built converter so the next conversion builds again (the tests use this)."""
    with _OPENCC_LOCK:
        _OPENCC_CONVERTERS.clear()


def _convert_with_opencc_package(text, opencc_config):
    """Convert through the PyPI opencc package; on any failure log and return text."""
    try:
        return _opencc_converter(opencc_config).convert(text)
    except Exception as error:   # missing package, unknown config, broken dictionaries
        _say(f"opencc_config is '{opencc_config}' but neither the opencc binary nor the opencc "
             f'Python package is usable ({error}); leaving the transcription unconverted.')
        return text


def opencc_uses_package():
    """True when OpenCC conversions go through the Python package, not the command line.

    That is the case in frozen builds and on machines without an `opencc` executable on PATH.
    """
    return bool(getattr(sys, 'frozen', False) or not shutil.which('opencc'))


def convert_with_opencc(text, opencc_config):
    """Convert text between Chinese scripts with OpenCC. Never raises, never loses the text.

    Frozen builds, and machines without an `opencc` executable on PATH, use the Python
    package; otherwise the command line tool is run with explicit UTF-8 (the Windows console
    code page cannot carry Chinese).
    (spec quirk, kept) The command line result is stripped, the package result is not.
    """
    if opencc_uses_package():
        return _convert_with_opencc_package(text, opencc_config)
    try:
        completed = subprocess.run(
            ['opencc', '-c', opencc_config], input=text, capture_output=True, text=True,
            encoding='utf-8', timeout=OPENCC_CLI_TIMEOUT_SECONDS, check=True)
    except (subprocess.SubprocessError, OSError, UnicodeError) as error:
        _say(f'OpenCC conversion failed ({error}); using the raw transcription.')
        return text
    return completed.stdout.strip()


@functools.lru_cache(maxsize=256)
def _simplified_form(word):
    """The Simplified spelling of a kept word, converted once per process."""
    return convert_with_opencc(word, 't2s')


_PLACEHOLDER_BASE = 0xE000   # start of the Unicode private use area


def convert_keeping(text, opencc_config, keep_spec):
    """OpenCC conversion that leaves the words listed in keep_spec exactly as written.

    keep_spec is the list of words (or None; a legacy comma-separated string is split first).
    Every occurrence of a kept word, in its
    listed spelling or its Simplified spelling, is swapped for a private-use placeholder
    before the conversion and swapped back for the listed spelling afterwards. Longer forms
    are shielded first; a form shared by two words belongs to the first one listed.
    (spec quirk, kept) Private-use characters already present in the text are taken for
    placeholders and come back as kept words.
    """
    words = _list_items(keep_spec)
    owner = {}
    for index, word in enumerate(words):
        for form in (word, _simplified_form(word)):
            owner.setdefault(form, index)
    for form in sorted(owner, key=len, reverse=True):
        text = text.replace(form, chr(_PLACEHOLDER_BASE + owner[form]))
    text = convert_with_opencc(text, opencc_config)
    for index, word in enumerate(words):
        text = text.replace(chr(_PLACEHOLDER_BASE + index), word)
    return text


# ---------------------------------------------------------------------------------------------
# Replacements DSL (docs/replacements-dsl.md, v2)
# ---------------------------------------------------------------------------------------------

_RULE_ARROW = '=>'
_LOOSE_MARK = '~'
_LATIN_EDGE_BEFORE = '(?<![A-Za-z0-9_])'
_LATIN_EDGE_AFTER = '(?![A-Za-z0-9_])'


def replacement_items(spec):
    """The items of a replacements spec, one DSL rule each.

    A list (rc.8, the stored form) is its items as they are: a comma inside an item is part of
    the rule, and a blank item carries nothing. A string is the exchange form of docs/
    replacements-dsl.md (the iOS file, a legacy value): split on every comma.
    """
    if not spec:
        return []
    if isinstance(spec, str):
        return spec.split(',')
    return [item for item in spec if isinstance(item, str) and item.strip()]


def parse_replacement_rules(spec):
    """Parse a replacements spec (a list of items, or the comma-separated string) into
    (rules, problems).

    rules: [(wrong, right, loose), ...] in spec order. problems: [(item, code), ...] for
    items the DSL ignores, code being REPLACEMENT_MALFORMED or REPLACEMENT_LOOSE_NON_ASCII.
    Never raises.
    """
    rules, problems = [], []
    for item in replacement_items(spec):
        if _RULE_ARROW not in item:
            problems.append((item.strip(), REPLACEMENT_MALFORMED))
            continue
        left, right = item.split(_RULE_ARROW, 1)
        left, right = left.strip(), right.strip()
        loose = left.startswith(_LOOSE_MARK)
        if loose:
            left = left[len(_LOOSE_MARK):].lstrip()
        if not left:
            problems.append((item.strip(), REPLACEMENT_MALFORMED))
        elif loose and not left.isascii():
            problems.append((item.strip(), REPLACEMENT_LOOSE_NON_ASCII))
        else:
            rules.append((left, right, loose))
    return rules, problems


def _ascii_case_class(ch):
    """A regex fragment matching ch in either ASCII case, and nothing else.

    Built by hand instead of re.IGNORECASE, which would also fold the Kelvin sign into 'k'
    and the long s into 's'.
    """
    if ch.isascii() and ch.isalpha():
        return f'[{ch.lower()}{ch.upper()}]'
    return re.escape(ch)


def _rule_pattern(wrong, loose):
    """Compiled matcher for an ASCII rule (plain or loose), or None for a plain non-ASCII one."""
    if not wrong.isascii():
        return None
    if loose:
        words = wrong.split()
        body = r'\s*'.join(''.join(_ascii_case_class(ch) for ch in word) for word in words)
    else:
        body = re.escape(wrong)
    return re.compile(_LATIN_EDGE_BEFORE + body + _LATIN_EDGE_AFTER)


def apply_replacements(text, spec):
    """Apply the replacements spec (a list of items, or the comma-separated string) to text,
    rule after rule, and log what happened.

    The right-hand side is inserted literally. Ignored items are logged before any rule
    runs; every rule that substituted something is logged with its match count. A match
    whose text already equals the replacement is not a substitution (rc.6 item 15): it is
    left as it is, not counted and not logged, so one loose rule such as ~glab=>glab fixes
    every other casing without logging glab -> glab on each correct use. (The output is
    the same either way; the shared cases do not change.)
    """
    if not spec:
        return text
    rules, problems = parse_replacement_rules(spec)
    for item, code in problems:
        if code == REPLACEMENT_LOOSE_NON_ASCII:
            _say(f"ignoring invalid loose replacement {item!r}: '~' needs an ASCII pattern")
        else:
            _say(f'ignoring malformed replacement {item!r}')
    for wrong, right, loose in rules:
        pattern = _rule_pattern(wrong, loose)
        if pattern is None:
            count = 0 if wrong == right else text.count(wrong)
            if count:
                text = text.replace(wrong, right)
        else:
            changed = []

            def substitute(match, right=right, changed=changed):
                if match.group(0) == right:
                    return right                # already the replacement: not a substitution
                changed.append(match)
                return right
            text = pattern.sub(substitute, text)
            count = len(changed)
        if count:
            _say(f'replaced {wrong!r} -> {right!r} x{count}')
    return text


# ---------------------------------------------------------------------------------------------
# The content steps together
# ---------------------------------------------------------------------------------------------

def content_steps(text, options):
    """The content steps of the pipeline over a raw transcription, given the options mapping.

    Order: drop U+FFFD and strip (the only strip), OpenCC with the keep list, replacements,
    exclamation-to-period, collapse, CJK-Latin spacing. A missing option leaves its step off.
    """
    text = text.replace('�', '').strip()

    opencc_config = options.get('opencc_config', 'off')
    if opencc_config and opencc_config != 'off':
        text = convert_keeping(text, opencc_config, options.get('opencc_keep'))
    text = apply_replacements(text, options.get('replacements'))
    if options.get('exclamation_to_period'):
        text = exclamation_to_period(text)
    if options.get('collapse_punctuation'):
        text = collapse_punctuation(text)
    if options.get('cjk_latin_spacing'):
        text = cjk_latin_spacing(text)
    return text
