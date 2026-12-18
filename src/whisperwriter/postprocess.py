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
import json
import os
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
    (IP，  3。  A＋B; _SPACING_MARKS), and no space is added next to any punctuation (ASCII
    ones included: 10%以上, 中文,abc). Only U+0020 spaces are removed around the marks. Spaces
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
    (spec quirk, kept) Private-use characters already present in the text are taken for
    placeholders and come back as kept words.
    """
    # At most 4096 user words: their placeholders must stay below the built-in ones (U+F000).
    users = [(word, _simplified_form(word))
             for word in _list_items(keep_spec)[:_BUILTIN_PLACEHOLDER_BASE - _PLACEHOLDER_BASE]]
    builtin = OPENCC_BUILTIN_KEEP if _converts_to_traditional(opencc_config) else ()
    entries = [(_PLACEHOLDER_BASE + i, word, simplified) for i, (word, simplified) in enumerate(users)]
    entries += [(_BUILTIN_PLACEHOLDER_BASE + i, word, simplified)
                for i, (word, simplified) in enumerate(builtin)]
    owner = {}
    for number, word, simplified in entries:
        for form in (word, simplified):
            owner.setdefault(form, number)
    for form in sorted(owner, key=len, reverse=True):
        text = text.replace(form, chr(owner[form]))
    text = convert_with_opencc(text, opencc_config)
    for number, word, _ in entries:
        text = text.replace(chr(number), word)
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
# Chinese numerals to Arabic digits (#5 layer 3)
# ---------------------------------------------------------------------------------------------

_NUMERAL_CHARS = '零〇一二兩三四五六七八九十百千萬億'
_DIGIT_VALUE = {'零': 0, '〇': 0, '一': 1, '二': 2, '兩': 2, '三': 3, '四': 4, '五': 5,
                '六': 6, '七': 7, '八': 8, '九': 9}
_SMALL_UNIT = {'十': 10, '百': 100, '千': 1000}
_NUMERAL_RUN = re.compile(f'[{_NUMERAL_CHARS}]+')


def _parse_section(text):
    """The value (0-9999) of a numeral without 萬/億, or None when it is not one well-formed
    number: 十九, 一百二十, 一百零五, 兩千, and the spoken shortening 一百二 (120)."""
    if not text:
        return None
    value, i, n = 0, 0, len(text)
    last_unit = 10000
    zero_before = False
    if text[0] == '十':
        value, i, last_unit = 10, 1, 10
    while i < n:
        ch = text[i]
        if ch in ('零', '〇'):
            if zero_before or i == 0 or i == n - 1:
                return None
            zero_before = True
            i += 1
            continue
        digit = _DIGIT_VALUE.get(ch)
        if digit is None or digit == 0:
            return None
        unit_char = text[i + 1] if i + 1 < n else ''
        unit = _SMALL_UNIT.get(unit_char)
        if unit is None:
            if unit_char:                           # two digits in a row: 兩三, 二十一二
                return None
            if ch == '兩' and i > 0:
                return None                         # 十兩 is a weight, not twelve
            if last_unit == 10000 or last_unit == 10 or zero_before:
                return value + digit
            return value + digit * last_unit // 10  # 一百二 = 120, 兩千五 = 2500
        if unit >= last_unit or (ch == '兩' and unit == 10):
            return None
        value += digit * unit
        last_unit = unit
        zero_before = False
        i += 2
    return value


def parse_chinese_numeral(text):
    """The value of a Chinese numeral (十九, 一百二十, 三萬五千, 兩億), or None when the text is
    not exactly one well-formed number (兩三, 三四十, 十幾 are ranges and approximations)."""
    value = 0
    rest = text
    for big, scale in (('億', 10 ** 8), ('萬', 10 ** 4)):
        if big in rest:
            head, rest = rest.split(big, 1)
            head_value = _parse_section(head)
            if head_value is None or head_value == 0:
                return None
            value += head_value * scale
            if rest.startswith(('零', '〇')):
                rest = rest[1:]
                if not rest:
                    return None
            elif rest and len(rest) == 1 and rest in _DIGIT_VALUE:
                return value + _DIGIT_VALUE[rest] * scale // 10    # 一萬二 = 12000
    if rest:
        tail = _parse_section(rest)
        if tail is None:
            return None
        value += tail
    return value if text else None


def _numeral_digits(run, value):
    """How a converted count is written: digits, except that a run ending in a round 萬 or 億
    keeps it, as Taiwanese text does (十五萬 -> 15萬, 三萬 -> 3萬; 三萬五千 -> 35000)."""
    for big, scale in (('億', 10 ** 8), ('萬', 10 ** 4)):
        if run.endswith(big) and value % scale == 0:
            return f'{value // scale}{big}'
    return str(value)


# Measure words. A numeral of 10 and above followed by one of them becomes digits (rule 3).
_GENERAL_MEASURES = (
    '個', '次', '份', '條', '種', '位', '人', '名', '張', '台', '臺', '支', '隻', '本', '件',
    '筆', '床', '項', '步', '句', '段', '篇', '行', '列', '欄', '章', '節', '題', '組',
    '套', '輪', '層', '塊', '元', '倍', '歲', '度', '間', '家', '所', '座', '棟', '樓', '號',
    '片', '顆', '根', '包', '箱', '瓶', '杯', '碗', '盒', '封', '則', '款', '類', '部', '集',
    '首', '場', '局', '回', '趟', '遍', '聲', '批', '群', '對', '雙', '排', '格', '級', '年級',
    '區', '例', '案', '頓', '餐', '粒', '袋', '罐', '卷', '冊', '版', '期', '屆', '代', '道',
    '門', '科', '線', '枝', '幅', '扇', '輛', '架', '艘', '招', '筆')
# Time and measurement units: these turn 2-9 and 兩 into digits too (rule 2's exception).
_UNIT_MEASURES = (
    '秒', '秒鐘', '毫秒', '微秒', '分鐘', '小時', '個小時', '鐘頭', '個鐘頭', '天', '週', '周',
    '個禮拜', '個星期', '個月', '年', '頁', '公里', '公尺', '公分', '公斤', '公克', '毫米',
    '釐米', '厘米')
_MEASURES = {word: 'general' for word in _GENERAL_MEASURES}
_MEASURES.update({word: 'unit' for word in _UNIT_MEASURES})
_MEASURE_LENGTHS = sorted({len(word) for word in _MEASURES}, reverse=True)
# What 第 N refers to when it is a place in a document (rule 4): 第 6 頁, 第 3 章, 第 5 行.
_DOCUMENT_POSITIONS = frozenset('頁章節行列欄段篇冊卷集版')
# Units written in Latin letters, after optional spaces (八 GB, 八GB); a letter after the unit
# means it is part of a longer word.
_ASCII_UNIT = re.compile(r' *(?:[KMGTP]B|[KMG]Hz|Hz|ms|fps|[KMG])(?![A-Za-z])')


def _measure_after(text, end):
    """('unit' | 'general', the measure word) right after position end, longest first, or
    (None, '')."""
    for length in _MEASURE_LENGTHS:
        word = text[end:end + length]
        kind = _MEASURES.get(word) if len(word) == length else None
        if kind:
            return kind, word
    match = _ASCII_UNIT.match(text, end)
    if match:
        return 'unit', match.group(0)
    return None, ''


# Approximations and ranges stay Chinese (rule 6): 十幾萬, 二十多頁, 幾十個, 數十次, 二到三個.
_APPROXIMATE_AFTER = frozenset('幾多餘來')
_APPROXIMATE_BEFORE = frozenset('幾數')
# 、 joins an enumeration (四、五、六頁), which stays like a range.
_RANGE_WORDS = frozenset('到至～~、')
_NUMERAL_SET = frozenset(_NUMERAL_CHARS)


def _approximate_or_range(text, start, end):
    """True when the numeral run text[start:end] is an approximation or one end of a range."""
    before = text[start - 1:start]
    after = text[end:end + 1]
    if after in _APPROXIMATE_AFTER or before in _APPROXIMATE_BEFORE:
        return True
    if after in _RANGE_WORDS and text[end + 1:end + 2] in _NUMERAL_SET:
        return True
    return before in _RANGE_WORDS and text[start - 2:start - 1] in _NUMERAL_SET


def _decimal_or_fraction(text, start, end):
    """True when the numeral run text[start:end] is a side of a decimal (三點五) or of a
    fraction (三分之二)."""
    if text[start - 1:start] == '點' and text[start - 2:start - 1] in _NUMERAL_SET:
        return True
    if text[end:end + 1] == '點' and text[end + 1:end + 2] in _NUMERAL_SET:
        return True
    return text[end:end + 2] == '分之' or text[start - 2:start] == '分之'


# Dates and times (rule 5). A weekday stays: 禮拜五, 週二, 星期三 (the run comes right after
# one of these characters).
_WEEKDAY_BEFORE = frozenset('拜期週周')
# A part of the day right before an hour makes it a time even without 半 / 分 after it.
_PARTS_OF_DAY = ('早上', '上午', '中午', '下午', '晚上', '凌晨', '傍晚', '半夜', '清晨', '早晨',
                 '夜裡')
_AFTER_THE_HOUR = frozenset('半整鐘')


def _minutes(run):
    """The minutes of a time as digits (十五 -> 15, 零五 -> 05), or None."""
    if len(run) == 2 and run[0] in '零〇' and _DIGIT_VALUE.get(run[1], 0) > 0:
        return '0' + str(_DIGIT_VALUE[run[1]])
    value = parse_chinese_numeral(run)
    return str(value) if value is not None and value < 60 else None


def _marked_as_a_time(text, after_dot):
    """True when what follows an hour's 點 (at after_dot) makes it a time by itself: 半, 整, 鐘,
    or minutes with 分."""
    if text[after_dot:after_dot + 1] in _AFTER_THE_HOUR:
        return True
    minutes = _NUMERAL_RUN.match(text, after_dot)
    return bool(minutes) and text[minutes.end():minutes.end() + 1] == '分'


def _time_changes(text, start, end, value, in_context=False):
    """The changes for an hour at text[start:end] followed by 點, with its minutes, or []:
    早上十點 -> 早上10點, 三點半 -> 3點半, 十點十五分 -> 10點15分. Without a part of the day before
    it, 點 must be followed by 半, 整, 鐘 or minutes with 分, else it is no time (兩點, 十點六七).
    The start of a range of times counts as a time when its end does (四點到四點半), and so
    does the end when its start did (in_context)."""
    if text[end:end + 1] != '點' or value > 24:
        return []
    after_dot = end + 1
    minutes = _NUMERAL_RUN.match(text, after_dot)
    # endswith with an end index: slicing text[:start] would copy the text once per hour
    with_context = in_context or text.endswith(_PARTS_OF_DAY, 0, start)
    changes = [(start, end, str(value), 'rule5')]
    if minutes:
        digits = _minutes(minutes.group(0))
        with_fen = text[minutes.end():minutes.end() + 1] == '分'
        if with_fen and digits is not None:
            return changes + [(minutes.start(), minutes.end(), digits, 'rule5')]
        # Without 分 only two-digit minutes are minutes (下午三點二十); 下午三點一起 is an hour
        # and a word.
        if (with_context and digits is not None and len(digits) == 2
                and not _measure_after(text, minutes.end())[0]):
            return changes + [(minutes.start(), minutes.end(), digits, 'rule5')]
        return changes if with_context else []
    if with_context or text[after_dot:after_dot + 1] in _AFTER_THE_HOUR:
        return changes
    if text[after_dot:after_dot + 1] in '到至':
        other = _NUMERAL_RUN.match(text, after_dot + 1)
        if (other and text[other.end():other.end() + 1] == '點'
                and _marked_as_a_time(text, other.end() + 1)):
            return changes
    return []


def _date_change(text, start, end, value):
    """The change for a month (三月, 十二月) or a day (五號, 月 ... 十日), or None."""
    after = text[end:end + 1]
    if after == '月' and 1 <= value <= 12:
        return (start, end, str(value), 'rule5')
    if 1 <= value <= 31 and (after == '號' or (after == '日' and text[start - 1:start] == '月')):
        return (start, end, str(value), 'rule5')
    return None


_PERCENT = re.compile(f'百分之([{_NUMERAL_CHARS}]+)(?:點([零〇一二三四五六七八九]+))?')


def _percent_change(text, start):
    """The change for 百分之 X at text[start:] (rule 8: 百分之五 -> 5%, 百分之三點五 -> 3.5%), or
    None when X is not one number (百分之二三十, 百分之幾)."""
    match = _PERCENT.match(text, start)
    if not match:
        return None
    whole = match.group(1)
    value = 100 if whole == '百' else parse_chinese_numeral(whole)
    if value is None or _approximate_or_range(text, match.start(1), match.end(1)):
        return None
    digits = str(value)
    if match.group(2):
        digits += '.' + ''.join(str(_DIGIT_VALUE[ch]) for ch in match.group(2))
    return (start, match.end(), digits + '%', 'rule8')


# Digits read one by one (rule 7): three or more of 〇 一 ... 九 in a row, nothing else.
_SPOKEN_DIGITS = frozenset('零〇一二三四五六七八九')
_DIGITS_IN_A_ROW = 3


def _spoken_digit_string(run):
    """The digits of a run read one by one (六三七 -> 637), or None. Counting up (一二三,
    一二三四, 四五六) is an enumeration, not a number, and stays (rule 6)."""
    if len(run) < _DIGITS_IN_A_ROW or not set(run) <= _SPOKEN_DIGITS:
        return None
    values = [_DIGIT_VALUE[ch] for ch in run]
    if all(b == a + 1 for a, b in zip(values, values[1:])):
        return None
    return ''.join(str(v) for v in values)


# Words whose numerals are never touched, wherever they stand: idioms and set phrases that a rule
# above would otherwise reach (rule 1: fixed words keep Chinese). 這兩天 / 前兩天 mean "these
# days" / "the other day", not a count of two. 這一 / 那一 / 哪一 keep their 一 out of the
# numeral after them.
NUMERAL_FIXED_WORDS = ('五四三', '七七八八', '四周', '十字', '這兩天', '那兩天', '前兩天',
                       '過兩天', '這一', '那一', '哪一')
_FIXED_WORD = re.compile('|'.join(sorted(NUMERAL_FIXED_WORDS, key=len, reverse=True)))


def _fixed_mask(text, keep_words=()):
    """A bytearray as long as text: 1 at every character inside a fixed word or one of
    keep_words. One pass over the text per keep word that has a numeral in it (the others cannot
    matter), so a stranger's text and list cost the gateway linear time."""
    mask = bytearray(len(text))
    for match in _FIXED_WORD.finditer(text):
        mask[match.start():match.end()] = b'\x01' * (match.end() - match.start())
    for word in keep_words:
        if not _NUMERAL_SET.intersection(word):
            continue
        index = text.find(word)
        while index >= 0:
            mask[index:index + len(word)] = b'\x01' * len(word)
            index = text.find(word, index + len(word))
    return mask


def _counted_enumeration(text, start, end, word):
    """True when the count text[start:end] + word stands in a list of counts of the same word
    (一天兩天三天): it stays, like a range (rule 6)."""
    before = start - len(word)
    if before > 0 and text[before:start] == word and text[before - 1] in _NUMERAL_SET:
        return True
    after = end + len(word)
    return (text[after:after + 1] in _NUMERAL_SET
            and (following := _NUMERAL_RUN.match(text, after)) is not None
            and text[following.end():following.end() + len(word)] == word)


def numeral_changes(text, keep_words=()):
    """[(start, end, digits, rule)]: what numerals_to_digits would replace, in text order.
    keep_words are left alone like the fixed words."""
    changes = []
    claimed = 0         # the minutes of a time are taken with their hour
    fixed = _fixed_mask(text, keep_words)
    for match in _NUMERAL_RUN.finditer(text):
        run, start, end = match.group(0), match.start(), match.end()
        if start < claimed or any(fixed[start:end]):
            continue
        if run == '百':
            percent = _percent_change(text, start)
            if percent:
                changes.append(percent)
                claimed = percent[1]
                continue
        digits = _spoken_digit_string(run)
        if digits is not None:
            changes.append((start, end, digits, 'rule7'))
            continue
        value = parse_chinese_numeral(run)
        if (value is None or _approximate_or_range(text, start, end)
                or text[start - 1:start] in _WEEKDAY_BEFORE):
            continue
        if text[start - 1:start] != '第':
            after_a_time = (bool(changes) and changes[-1][3] == 'rule5'
                            and text[changes[-1][1]:start] in ('點到', '點至'))
            times = _time_changes(text, start, end, value, after_a_time)
            if times:
                changes += times
                claimed = times[-1][1]
                continue
            date = _date_change(text, start, end, value)
            if date:
                changes.append(date)
                continue
        if _decimal_or_fraction(text, start, end):
            continue
        kind, word = _measure_after(text, end)
        if text[start - 1:start] == '第':
            # Ordinals (rule 4): a place in a document becomes digits, a list ordinal stays.
            # 第四第五頁: the first ordinal is a place too.
            position = text[end:end + 1]
            if position == '第':
                following = _NUMERAL_RUN.match(text, end + 1)
                position = text[following.end():following.end() + 1] if following else ''
            if position in _DOCUMENT_POSITIONS:
                changes.append((start, end, str(value), 'rule4'))
        elif kind and _counted_enumeration(text, start, end, word):
            continue
        elif kind and value >= 10:
            changes.append((start, end, _numeral_digits(run, value), 'rule3'))
        elif kind == 'unit' and 2 <= value <= 9:
            changes.append((start, end, str(value), 'rule2'))
    return changes


def numerals_to_digits(text, keep_spec=None):
    """Write Chinese numerals as Arabic digits where the maintainer's rules (#5, 2026-12-18)
    say so; everything else stays as it is (docs/rewrite-specs/transcription.md has the rules).

    keep_spec is the user's OpenCC keep list (a list, a legacy comma-separated string, or
    None): a numeral inside one of its words is not touched. The changes are logged in one line.
    """
    changes = numeral_changes(text, _list_items(keep_spec))
    if not changes:
        return text
    pieces, last = [], 0
    for start, end, digits, _ in changes:
        pieces += [text[last:start], digits]
        last = end
    _say('numerals to digits: ' + ', '.join(
        f'{text[start:end]!r} -> {digits!r} (rule {rule[4:]})'
        for start, end, digits, rule in changes))
    return ''.join(pieces) + text[last:]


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
