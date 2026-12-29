# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The content steps of the post-processing pipeline, as pure functions of (text, options).

Content steps are the ones that depend on the language and not on how the text is inserted:
drop U+FFFD and strip, OpenCC conversion with a keep list (into the characters of Taiwan by
whispernib.taiwan_script), numerals to digits (its rules live in whispernib.numerals; both
are as pure as this module), replacements, exclamation-to-period,
punctuation collapse, CJK-Latin spacing. The typing steps (remove the trailing period, add a
trailing space, lower case) depend on the insertion target and stay in
whispernib.transcription.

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
import contextlib
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import threading

from whispernib import numerals
from whispernib import taiwan_script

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
    if _logger is not None and not _in_preview():
        _logger(message)


_thread = threading.local()


@contextlib.contextmanager
def for_preview():
    """The passes this thread runs in the block are the live preview's (#238, preview_text.py): they
    log nothing (they run several times per update, on text nobody has asked for yet) and OpenCC
    runs in this process, since the command line tool takes 0.1 to 0.3 s a call."""
    before = _in_preview()
    _thread.preview = True
    try:
        yield
    finally:
        _thread.preview = before


def _in_preview():
    return getattr(_thread, 'preview', False)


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
# #420 and 10% are one word each: the sign belongs to its number
_HAN_THEN_LATIN = re.compile(f'([{_HAN}])([{_LATIN_OR_DIGIT}]|#[0-9])')
_LATIN_THEN_HAN = re.compile(f'([{_LATIN_OR_DIGIT}]|[0-9]%)([{_HAN}])')
# For the live preview: a # at the end gets a space before it if a digit comes next
HAN_AND_SIGN_AT_THE_END = re.compile(f'(?<=[{_HAN}])#$')
# The marks cjk_latin_spacing keeps spaces away from: every full-width punctuation mark, not
# only the ones Chinese text uses most. CJK Symbols and Punctuation without the letters
# (U+3004-3007, the 々 〆 〇 among them) and the Hangzhou numerals, then the full-width forms of the
# ASCII punctuation (U+FF01-FF0F ！＂＃＄％＆＇（）＊＋，－．／, U+FF1A-FF20, U+FF3B-FF40,
# U+FF5B-FF60 ～ among them; the full-width digits and letters are not punctuation), then the
# ellipsis.
_SPACING_MARKS = ('、-〃' '〈-】' '〔-〟' '〰' '〽'
                  '！-／' '：-＠' '［-｀' '｛-｠' '…')
# (?<! ): a run of spaces is tried from its first space only. Without it the engine tried every
# start inside the run and re-scanned the rest each time: 50k spaces took 15 s (quadratic).
_SPACES_BEFORE_MARK = re.compile(f'(?<! ) +(?=[{_SPACING_MARKS}])')
_SPACES_AFTER_MARK = re.compile(f'(?<=[{_SPACING_MARKS}]) +')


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


def fullwidth_comma(text):
    """Turn a half-width ',' that sits in Chinese or Japanese text into the full-width '，'.

    A comma is in CJK text when the nearest character before it or the nearest one after it,
    not counting whitespace, is CJK (_CJK_CONTEXT: Han, kana, full-width punctuation). Before
    is read in the text as converted so far, so '好,,然' is '好，，然'; after is read in the
    text as it came. So 'Docker, 然後' and '然後,Docker' convert, while 'a, b', '1,000' and
    'Docker, Kubernetes' do not, wherever else the sentence has Chinese, and neither does a
    comma with nothing CJK on either side ('OK,' at the end). The U+0020 spaces around a
    converted comma are dropped ('好 , 然' is '好，然'); a newline is kept.

    One pass, linear in the text (the gateway runs it on a request's settings): `before` is the
    last non-space character written, kept as the pass goes; `ahead` is the index of the next
    non-space character, which only ever moves forward.
    """
    out = []
    n = len(text)
    i = 0
    before = ''     # the nearest non-whitespace character already in `out`
    ahead = 0       # index of the first non-whitespace character after position i (moves forward)
    while i < n:
        ch = text[i]
        if ch != ',':
            out.append(ch)
            if not ch.isspace():
                before = ch
            i += 1
            continue
        if ahead <= i:
            ahead = i + 1
        while ahead < n and text[ahead].isspace():
            ahead += 1
        if (before and _CJK_CONTEXT.match(before)) or (ahead < n and _CJK_CONTEXT.match(text[ahead])):
            while out and out[-1] == ' ':
                out.pop()
            out.append('，')
            before = '，'
            i += 1
            while i < n and text[i] == ' ':
                i += 1
        else:
            out.append(ch)
            before = ch
            i += 1
    return ''.join(out)


def cjk_latin_spacing(text):
    """Space Han characters from adjacent ASCII letters/digits, unspace full-width marks.

    The rule of the maintainer's writing (2026-12-10): between Chinese and English there is
    one space, and digits count as English (CJK-digit gets a space too: 第 3 輪, 等 30 秒); but
    there is never a space between English or digits and a full-width punctuation mark
    (IP，  3。  A＋B; _SPACING_MARKS), and no space is added next to other punctuation (中文,abc).
    A % behind a digit belongs to the number, as in English (the maintainer, 2026-12-27: 10% 以上,
    100% 同意; before that it got no space), and so does a # before a digit (the same day: 看 #420;
    not 看#標題, 看##420). A full-width ％ is a full-width mark (10％以上).
    Only U+0020 spaces are removed around the marks. Spaces
    that already separate Han and Latin text are left alone. Full-width digits and letters
    are neither, and kana are not Han, so they get no spaces.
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
    if _in_preview() or opencc_uses_package():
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


def keep_forms(keep_spec):
    """Every spelling convert_keeping() shields for the user's keep list: listed and Simplified."""
    return [form for word in _list_items(keep_spec) for form in (word, _simplified_form(word))]


_PLACEHOLDER_BASE = 0xE000   # start of the Unicode private use area
# The built-in words get their own placeholders, 0x1000 above the user's, so that private-use
# characters already in the text (an icon font's, say) are not turned into built-in words.
_BUILTIN_PLACEHOLDER_BASE = _PLACEHOLDER_BASE + 0x1000

# Words OpenCC is known to mis-convert, as data: opencc_builtin_keep.json next to this module
# (the PyInstaller spec and the gateway image carry it too). Shipped with the program and applied
# on top of the user's opencc_keep, never stored in the configuration, so an upgrade brings
# a new word to everybody. Loaded at import: a missing or damaged file fails at start-up, where
# CI sees it, not in the middle of a dictation. Each item is (Traditional word, Simplified word).
OPENCC_BUILTIN_KEEP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        'opencc_builtin_keep.json')


def _load_builtin_keep(path):
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    return tuple((item['word'], item['simplified']) for item in data['words'])


OPENCC_BUILTIN_KEEP = _load_builtin_keep(OPENCC_BUILTIN_KEEP_FILE)


_PLACEHOLDER = re.compile('[\ue000-\uf8ff]')


def _form_length(shield):
    return len(shield[0])


def _shields(words, base):
    """([(placeholder, word)], [(form, placeholder)]) for (word, Simplified spelling) pairs. The
    forms are the longest first; of two equal ones the first word's comes first and takes all."""
    entries = [(chr(base + i), word) for i, (word, _) in enumerate(words)]
    shields = [(form, chr(base + i)) for i, forms in enumerate(words) for form in forms]
    return entries, sorted(shields, key=_form_length, reverse=True)


_BUILTIN_ENTRIES, _BUILTIN_SHIELDS = _shields(OPENCC_BUILTIN_KEEP, _BUILTIN_PLACEHOLDER_BASE)
_A_BUILTIN_FORM = re.compile('|'.join(re.escape(form) for form, _ in _BUILTIN_SHIELDS))


def _converts_to_traditional(opencc_config):
    """True for the OpenCC configs that write Traditional characters (s2t, s2tw, s2twp, s2hk)."""
    return (opencc_config or '').startswith('s2')


def convert_keeping(text, opencc_config, keep_spec):
    """OpenCC conversion that leaves the words listed in keep_spec exactly as written.

    keep_spec is the list of words (or None; a legacy comma-separated string is split first).
    Every occurrence of a kept word, in its
    listed spelling or its Simplified spelling, is swapped for a private-use placeholder
    before the conversion and swapped back for the listed spelling afterwards. Longer forms
    are shielded first; a form shared by two words belongs to the first one listed.
    The built-in list (OPENCC_BUILTIN_KEEP) is shielded the same way, in addition to keep_spec,
    whenever the conversion writes Traditional characters; its words are listed after the
    user's, so a form both lists contain belongs to the user's word.
    s2tw and s2twp convert from Simplified only what is Simplified (#303, taiwan_script.py).
    (spec quirk, kept) Private-use characters already present in the text are taken for
    placeholders and come back as kept words.
    """
    # At most 4096 user words: their placeholders must stay below the built-in ones (U+F000).
    users = [(word, _simplified_form(word))
             for word in _list_items(keep_spec)[:_BUILTIN_PLACEHOLDER_BASE - _PLACEHOLDER_BASE]]
    entries, shields = _shields(users, _PLACEHOLDER_BASE)
    if _converts_to_traditional(opencc_config):
        entries = entries + _BUILTIN_ENTRIES
        if _A_BUILTIN_FORM.search(text):    # for speed: most texts have none of them
            shields = sorted(shields + _BUILTIN_SHIELDS, key=_form_length, reverse=True)
    as_written = text
    for form, placeholder in shields:
        text = text.replace(form, placeholder)
    if opencc_config in taiwan_script.CONFIGS:
        text = taiwan_script.to_taiwan(text, opencc_config, as_written, convert_with_opencc)
    else:
        text = convert_with_opencc(text, opencc_config)
    if _PLACEHOLDER.search(text):
        for placeholder, word in entries:
            text = text.replace(placeholder, word)
    return text


# ---------------------------------------------------------------------------------------------
# Replacements DSL (docs/replacements-dsl.md, v2)
# ---------------------------------------------------------------------------------------------

_RULE_ARROW = '=>'
_LOOSE_MARK = '~'
_LATIN_EDGE_BEFORE = '(?<![A-Za-z0-9_])'
_LATIN_EDGE_AFTER = '(?![A-Za-z0-9_])'


_CONTROLS = '\x00-\x1f\x7f-\x9f\u2028\u2029'         # with both of Unicode's own line ends
_LINE_END = re.compile('[ \t\u3000]*[\n\r\x0b\x0c\x85\u2028\u2029]\\s*')
_CONTROL = re.compile(f'[{_CONTROLS}]')


def one_line(text):
    """`text` of a server without line ends and control characters. A line end between two segments is no line end
    that somebody dictated: pasted, it sends half a message, or runs a line in a terminal. It becomes a space, or
    nothing between two Chinese characters and at an end of the text."""
    def between(match):
        before, after = text[:match.start()][-1:], text[match.end():][:1]
        chinese = before and after and _CJK_CONTEXT.match(before) and _CJK_CONTEXT.match(after)
        return '' if chinese or not before or not after else ' '
    return _CONTROL.sub('', _LINE_END.sub(between, text).replace('\t', ' '))


def has_control(text):
    """Whether a line end, a tab or another control character is in `text`: none of them belongs into a rule."""
    return _CONTROL.search(text) is not None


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


class PostProcessTooLong(ValueError):
    """A replacement rule would grow the text past the limit given to apply_replacements."""


def apply_replacements(text, spec, max_chars=None):
    """Apply the replacements spec (a list of items, or the comma-separated string) to text,
    rule after rule, and log what happened.

    max_chars (None: no limit) is for a caller that takes the rules from a stranger (the
    gateway): before a rule runs that makes the text longer, its matches are counted, and if
    the result would pass max_chars PostProcessTooLong is raised and the text is untouched by
    that rule. Without it a rule 'a=>aaaa...' (a long right side) times a long text, then a
    second such rule on the result, would build a text of gigabytes.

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
        shortest_match = len(wrong.replace(' ', '')) if loose else len(wrong)
        if max_chars is not None and len(right) > shortest_match:
            matches = (text.count(wrong) if pattern is None
                       else sum(1 for _ in pattern.finditer(text)))
            if len(text) + matches * (len(right) - shortest_match) > max_chars:
                raise PostProcessTooLong(f'a replacement rule would make the text longer than {max_chars}')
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
# Chinese numerals to Arabic digits (#5 layer 3; the rules are in numerals.py)
# ---------------------------------------------------------------------------------------------


def numerals_to_digits(text, keep_spec=None):
    """Write Chinese numerals as Arabic digits where the maintainer's rules (#5, 2026-12-18)
    say so; everything else stays as it is (docs/rewrite-specs/transcription.md has the rules).

    keep_spec is the user's OpenCC keep list (a list, a legacy comma-separated string, or
    None): a numeral inside one of its words is not touched. The changes are logged in one line.
    """
    converted, changes = numerals.apply(text, _list_items(keep_spec))
    if changes:
        _say('numerals to digits: ' + ', '.join(
            f'{text[start:end]!r} -> {digits!r} (rule {rule[4:]})'
            for start, end, digits, rule in changes))
    return converted


# ---------------------------------------------------------------------------------------------
# The content steps together
# ---------------------------------------------------------------------------------------------

def content_steps(text, options, max_chars=None):
    """The content steps of the pipeline over a raw transcription, given the options mapping.

    max_chars (None: no limit; the gateway passes one) bounds the text the replacements may
    grow to: a rule that would take it past the limit raises PostProcessTooLong before it runs.

    Order: drop U+FFFD and strip (the only strip), OpenCC with the keep list (the user's and
    the built-in one), numerals to digits, replacements, full-width comma,
    exclamation-to-period, collapse, CJK-Latin spacing. Numerals come after OpenCC because their
    rules are written in Traditional characters, and before the replacements so that a
    replacement's output is never changed. The comma comes after the replacements so a rule
    sees the model's own ',' and before collapse so a run of marks it makes is reduced to one;
    spacing is last so it finds the final marks. A missing option leaves its step off.
    """
    text = text.replace('�', '').strip()

    opencc_config = options.get('opencc_config', 'off')
    if opencc_config and opencc_config != 'off':
        text = convert_keeping(text, opencc_config, options.get('opencc_keep'))
    if options.get('numerals_to_digits'):
        text = numerals_to_digits(text, options.get('opencc_keep'))
    text = apply_replacements(text, options.get('replacements'), max_chars=max_chars)
    if options.get('fullwidth_comma'):
        text = fullwidth_comma(text)
    if options.get('exclamation_to_period'):
        text = exclamation_to_period(text)
    if options.get('collapse_punctuation'):
        text = collapse_punctuation(text)
    if options.get('cjk_latin_spacing'):
        text = cjk_latin_spacing(text)
    return text
