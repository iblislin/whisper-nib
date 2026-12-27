# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Chinese numerals to Arabic digits: the post-processing step `numerals_to_digits` (#5 layer 3).

The rules are the maintainer's of 2026-12-18 (issue #5, docs/rewrite-specs/transcription.md):
1. 一 with a measure word stays (一個, 一次), and so do fixed words (一下, 一些, 這一段, 兩邊).
2. 2-9 and 兩 with a general measure word stay (兩個, 五條); with a unit of time or measure they
   become digits (五分鐘 -> 5分鐘, 三天 -> 3天, 兩頁 -> 2頁, 八 GB -> 8 GB). Not for 一 (一分鐘).
3. 10 and above with a measure word become digits (十九床 -> 19床, 一百二十頁 -> 120頁).
4. List ordinals stay (第一個, 第二點); places in a document become digits (第六頁 -> 第6頁).
5. Dates and times become digits (十二月五號 -> 12月5號, 早上十點 -> 早上10點, 三點半 -> 3點半);
   weekdays stay (禮拜五, 週二).
6. Approximations and ranges stay (兩三秒, 一兩天, 十幾萬, 二到三個).
7. Digits read one by one, three or more, become digits (六三七 -> 637).
8. 百分之 X becomes X% (百分之五 -> 5%).

Added for #319:
9. A number that stands alone becomes digits (二十九 -> 29, 兩百 -> 200, 超過一百八 -> 180) unless
   _standing_hold() names a reason, or another number of its clause stays. Behind a word that
   announces a number (ticket 四百二 -> 420) the rest of the clause does not hold it; 井字號四百二
   becomes #420. What follows must show that the number ends there (_runs_on): 兩百一起 stays.
   A version with dots becomes digits beside 版本, 版, rc, r or v (版本三點二 -> 版本3.2).

Written as our own whitelist, not with cn2an: a numeral changes only in a context a rule names.
The words and characters the rules look for are data here, which is why this module holds Han
literals (tests/test_i18n_coverage.py skips it as data, like ui/status_phrases.py).

Pure: no import from the application, no logging (postprocess.numerals_to_digits logs), linear
in the text (the gateway runs it on a stranger's text; tests/test_numerals.py LinearTime).
"""
import bisect
import re

_NUMERAL_CHARS = '零〇一二兩三四五六七八九十百千萬億'
# The same before OpenCC, where they may be Simplified (the live preview, preview_text.py)
RAW_NUMERAL_CHARS = _NUMERAL_CHARS + '两万亿'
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
        if unit >= last_unit or (ch == '兩' and unit == 10) or (zero_before and unit * 10 == last_unit):
            return None                             # the last: 三百零五 + 十分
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
            elif rest and len(rest) == 1 and rest in _DIGIT_VALUE and rest != '兩':     # 三萬 + 兩個
                return value + _DIGIT_VALUE[rest] * scale // 10    # 一萬二 = 12000
            elif rest and '千' not in rest and '百' not in rest and '萬' not in rest:
                return None                         # 三萬 + 二十個; with 零 it is one number
    if rest:
        tail = _parse_section(rest)
        if tail is None:
            return None
        value += tail
    return value if text else None


def _numeral_digits(run, value):
    """How a converted count is written: digits, except that a run ending in a round 萬 or 億
    keeps it, as Taiwanese text does (十五萬 -> 15萬, 三萬 -> 3萬; 三萬五千 -> 35000), and one of 億 and a
    round 萬 keeps both (一億兩千萬 -> 1億2000萬, #472)."""
    hundred_millions, rest = divmod(value, 10 ** 8)
    if hundred_millions and rest and rest % 10 ** 4 == 0:
        return f'{hundred_millions}億{rest // 10 ** 4}萬'
    for big, scale in (('億', 10 ** 8), ('萬', 10 ** 4)):
        if run.endswith(big) and value % scale == 0:
            return f'{value // scale}{big}'
    return str(value)


# A run is greedy: it takes the 一 of 一定 from the words behind it (房間兩百一定要打掃). A change that
# would cut one of these words in two is not made. Found with the word lists of CC-CEDICT and of the
# Ministry of Education (used to search; nothing of them is copied): 5,695 of 221,123 words begin with
# a numeral. Most of them need no entry, because rule 9 only accepts what _AFTER_A_NUMBER names.
_WORDS_FROM_A_DIGIT = (
    '一定', '一起', '一直', '一樣', '一般', '一些', '一下', '一會', '一旦', '一再', '一向', '一律', '一切', '一概', '一同',
    '一邊', '一致', '一時', '一開始', '一方面', '一面倒', '一心', '一口', '一半', '一併', '一路上', '一連', '一共', '一部分',
    '一旁', '一帶', '一流', '一番', '一輩子', '一瞬', '一味', '一應', '一早', '一大早', '一大堆', '一塌', '一模一樣',
    '一了百了', '一國兩制', '一席之地', '一席話', '一字一', '一字不', '一字排', '一字千', '一票難求', '一分一', '一分為', '一分錢',
    '一分子', '一分耕', '一班人', '二手', '二話', '二胡', '二分法', '三明治', '三角', '三不五時', '三分球', '三分熟', '三分頭',
    '三國演義', '三國志', '三國時代', '三班制', '三字經', '三和弦', '四處', '四周', '四季', '四分衛', '四分五裂', '四分音符',
    '四字成語', '五金', '五官', '五分熟', '五項全能', '六神', '六字真言', '七夕', '七分熟', '七和弦', '七項全能', '八卦',
    '八國聯軍', '八分熟', '八分音符', '八字沒', '八字還', '八字鬍', '八字眉', '八字腳', '八字命', '九宮',
    '十有', '十項全能', '百分之', '百分比', '百分百', '百分點', '百分制', '百分率', '百分數', '百分位', '百分號', '百會', '百看',
    '百裡', '百貨', '百科', '千了', '千分之', '千字文', '千斤頂', '萬分', '萬有')


def _cuts_a_word(text, end):
    """Whether the last character of the numeral that ends at end begins one of those words."""
    return text.startswith(_WORDS_FROM_A_DIGIT, end - 1)


def _short_form(text, start, end):
    """Whether the numeral ends the short way: 四百二 (420), 三萬五. Before a measure word it is two
    numbers instead: 十萬一個月, 一百三個."""
    return end - start > 2 and text[end - 1] in _DIGIT_VALUE and text[end - 2] in '百千萬億'


# Measure words. A numeral of 10 and above followed by one of them becomes digits (rule 3).
_GENERAL_MEASURES = (
    '個', '次', '份', '條', '種', '位', '人', '名', '張', '台', '臺', '支', '隻', '本', '件',
    '筆', '床', '項', '步', '句', '段', '篇', '行', '列', '欄', '章', '節', '題', '組',
    '套', '輪', '層', '塊', '元', '倍', '歲', '度', '間', '家', '所', '座', '棟', '樓', '號',
    '片', '顆', '根', '包', '箱', '瓶', '杯', '碗', '盒', '封', '則', '款', '類', '部', '集',
    '首', '場', '局', '回', '趟', '遍', '聲', '批', '群', '對', '雙', '排', '格', '級', '年級',
    '區', '例', '案', '頓', '餐', '粒', '袋', '罐', '卷', '冊', '版', '期', '屆', '代', '道',
    '門', '科', '線', '枝', '幅', '扇', '輛', '架', '艘', '招')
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
# 、 joins an enumeration (七、八、九章), which stays like a range.
_RANGE_WORDS = frozenset('到至～~、')
_TO = _RANGE_WORDS - {'、'}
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
    it, 點 must be followed by 半, 整, 鐘 or minutes with 分, else it is no time (兩點, 八點二五).
    The start of a range of times counts as a time when its end does (九點到九點半), and so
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
                and not _cuts_a_word(text, minutes.end())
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
    if (value is None or '萬' in whole or _approximate_or_range(text, match.start(1), match.end(1))
            or _short_form(text, match.start(1), match.end(1))
            or len(match.group(0)) > 4 and _cuts_a_word(text, match.end())      # not 百分之一部分
            or whole[-1] == '十' and text[match.end():match.end() + 1] in ('分', '足', '字')):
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
                       '過兩天', '這一', '那一', '哪一',
                       # a proverb that a measure word would turn into digits (#319)
                       '五十步笑百步')
_FIXED_WORD = re.compile('|'.join(sorted(NUMERAL_FIXED_WORDS, key=len, reverse=True)))


# Rule 9 (#319): a number that stands alone, without a measure word, a date or a place, round or not.
# Digits are the rule and Chinese numerals the exception (the maintainer, 2026-12-26): a word stays
# only where digits would be wrong or could not be read. Each says where it comes from, and the words
# are asked by rule 9 alone.
_IDIOM = 'an idiom or a title, wrong in digits'
_NAME = 'a name'
STANDING_WORDS = {
    **dict.fromkeys((
        '十八般', '二百五', '兩百五', '三十而立', '四十不惑', '五十知天命', '六十耳順', '七十古來稀',
        '十二分', '十二萬分', '十萬火急', '十萬八千里', '九彎十八拐', '三千寵愛', '七十二變', '一千零一夜',
        '二十四孝', '三十六計', '四十而不惑', '五十而知天命', '六十而耳順', '七十而從心所欲', '五十肩', '十萬火速',
        '十八的姑娘'), _IDIOM),
    **dict.fromkeys((
        '十八羅漢', '十八銅人', '十八相送', '十八王公', '十二生肖', '十二指腸', '十二金釵', '十二時辰',
        '十二使徒', '十三經', '十一奉獻', '二十四史', '七十二烈士', '一百零八好漢', '十二建設',
        '十二大建設', '十二寮', '十二夜', '十五連庄', '十五連莊', '八百壯士', '十八尖山', '十萬大山', '十三太保',
        '十六國春秋'), _NAME),
}
# 二百五 is a word; 兩百五十 is a number that begins like it
_STANDING_WORD = re.compile('|'.join(
    word + ('(?![十幾百千萬億多])' if word.endswith('百五') else '')
    for word in sorted(STANDING_WORDS, key=len, reverse=True)))
# Right after the number these make it a name: a relative or a nickname, a group of villages, a road,
# and 世 behind a pope or a king
_NAMED_BY = frozenset('姨郎哥叔爺娘嬸姑妹莊庄路街')
# A word that announces a number: what follows is a ticket's or a code's number, whatever else stands
# in the clause. Not 版本.
_ANNOUNCES = re.compile(r'(?:(?<![A-Za-z])(?i:ticket|issue|PR|MR)|井字號|編號|號碼)(?:是|號)?[ \-#：:]*$')
# 井字號 with a number right behind it is written '#420'; before 次, 下 or 個 it is the sign itself
_HASH = '井字號'
_HASH_BEFORE_DIGITS = re.compile(f'{_HASH}(?=[0-9]+(?![0-9下次個邊側種條格欄行顆樣]))')
# The live preview: a text that ends in the sign, or in a part of it, may still change with what follows
SIGN_AT_THE_END = re.compile('井(?:字(?:[號号][0-9]{0,8})?)?$')
# A number in the middle of a clause says what it counts, by a counter after it or a name before it;
# else it stays (下面十一那邊). One that opens a clause is what is spoken of (二十九你可以測).
_COUNTS_AFTER = (
    '世紀', '學分', '職等', '公頃', '海浬', '鄉鎮', '學年', '席', '班', '處', '坪', '國', '分', '票', '樣', '趴',
    '港', '堂', '強', '字', '噸', '戶', '員', '隊', '碼', '斤', '甲', '項', '版', '％', '%', '萬', '億', '以上',
    '以下', '以內', '左右', '這個數字')
# A name with a number: 附件十四. What follows it can be a word of its own, 附件三 + 千萬不要.
_LABELS = (
    '附件', '提案', '序號', '序號是', '編號', '編號是', '代號', '代號是', '號碼', '號碼是', '房間', '房間是', '房號',
    '房號是', '版本', '分機', '分機是', '密碼', '密碼是')
_NAMES_BEFORE = _LABELS + (
    '智商', '身高', '超過', '達到', '目標值', '共有', '總共', '預算是', '預算')
# Names whose own number may come first: 方案一 + 百萬預算. They announce nothing by themselves.
_LABELS_TOO = _LABELS + ('方案', '專案', '計畫', '選項', '階段', '案例', '圖', '表', '步驟', '組', '附錄', '情境',
                         '條件', '類型', '題', '版', '章', '節')
_POINTS_AT = ('那邊', '這邊', '那裡', '這裡')
_CLAUSE_MARK = re.compile('[，。；：！？,;:!?\n]')
_OPENS = frozenset('，。；：！？,;:!?\n 「『（(')
_JOINED = re.compile(f'[或跟和][{_NUMERAL_CHARS}]+')

# What may stand right behind a number that rule 9 changes, besides a mark, a space, a Latin letter,
# the end or one of _COUNTS_AFTER. A closed list on purpose: before any other character the last
# numeral may be the beginning of a word (五十肩, 八百壯士, 兩百一起), and then the number stays.
_AFTER_A_NUMBER = frozenset('的了都也就是在有要會可還才已再又很太嗎吧呢啊喔你我他她它您這那沒被跟和或改先看跑裡給打')
# behind 一 fewer: 一有空, 一是 ... 二是, 一看就懂, 一會兒
_AFTER_A_ONE = frozenset('的了都也就已很嗎吧呢啊喔你我他她它您跟和或')
# behind 十分 (二十分 or 十分重要) these make it points
_AFTER_POINTS = frozenset('了都也就以左嗎吧呢啊')
# A noun may follow a number of 萬 or 億 (五百萬選民), but not these: 萬 + one of them is a word
_AFTER_WAN = frozenset('丈不世乘事仞代全劫化卷古壑壽夫安家寧山幸念急惡應戶方曆望機歲死水法流源無物狀用目眾福科種端'
                       '箭籟紅紫綠維緒緣聖能般花苦華葉言語變象貫載邦里重金鈞隆難靈頃頭馬有分國那把青火')
# 三千萬不要: 30 million, or a 三 and "by no means"
_BY_NO_MEANS = re.compile('[一二兩三四五六七八九]千萬')
_AFTER_BY_NO_MEANS = frozenset('不別要記小得注保可勿莫請拜留當先再把被讓給叫跟沒有')
# 唯一, 統一, 其一: this 一 begins no number
_ENDS_IN_ONE = frozenset('唯統專單萬逐不之其某同劃')


def _is_han(char):
    return '\u4e00' <= char <= '\u9fff'


def _runs_on(text, start, end):
    """Why the numeral text[start:end] may end earlier than its last character, or None when what
    stands behind it shows that the number ends there."""
    after = text[end:end + 1]
    label = (text.endswith(_LABELS_TOO, 0, start) or text.endswith(('是', ' '), 0, start) and (
        text[start - 2:start - 1].isascii() or text.endswith(_LABELS, 0, start - 1)))
    if label and ('萬' in text[start:end] or '億' in text[start:end]):
        return 'the number of a name, or 千萬 and the like'     # 附件三千萬不要, 方案一百萬預算
    if not after or not _is_han(after):
        return None
    if _cuts_a_word(text, end):
        return 'half of a word'
    last, short = text[end - 1], _short_form(text, start, end)
    if last == '一' and short:
        return 'half of a word'                 # 三百一直, 三萬一年
    if after in (_AFTER_A_ONE if last == '一' else _AFTER_A_NUMBER):
        by_no_means = after in _AFTER_BY_NO_MEANS and _BY_NO_MEANS.fullmatch(text, start, end)
        if last not in '萬億' or not (by_no_means or after in _AFTER_WAN):
            return None
    elif text.startswith(_COUNTS_AFTER, end):
        points = text[end + 1:end + 2]
        if not short and (last != '十' or after != '分' or not _is_han(points) or points in _AFTER_POINTS):
            return None                         # not 附件二十分重要
    elif last in '萬億' and after not in _AFTER_WAN and after not in _AFTER_BY_NO_MEANS:
        return None
    return 'what follows may belong to it'


def _day_of_a_month(text, start, value):
    """Whether 月 before the number makes it a day: 三月十四, 上個月十四; not 歲月."""
    return (value <= 31 and text[start - 1:start] == '月'
            and (text[start - 2:start - 1] in _NUMERAL_SET or text[start - 2:start - 1].isdecimal()
                 or text.endswith(('上個月', '下個月', '這個月', '本月', '當月'), 0, start)))


def _says_what(text, start, end, value):
    """Whether the words beside the number text[start:end] say what it is (see above)."""
    if text.startswith(_POINTS_AT, end):
        return False
    before = text[start - 1:start]
    if text[start] == '一' and before in _ENDS_IN_ONE:
        return False
    if text[end:end + 1] == '班' and before in '國高小大' and start:
        return False                            # 國三十五班: the fifteenth of the third year
    if start == 0 or before in _OPENS or text[end - 1] in '萬億':
        return True
    other = _JOINED.match(text, end)            # 十六或十七這個數字: one says it for both
    return (text.startswith(_COUNTS_AFTER, end) or text.endswith(_NAMES_BEFORE, 0, start)
            or _day_of_a_month(text, start, value)
            or bool(other) and text.startswith(_COUNTS_AFTER, other.end())
            or before in '或跟和' and text[start - 2:start - 1] in _NUMERAL_SET)


def _announced(text, start):
    return bool(_ANNOUNCES.search(text, max(0, start - 12), start))


_COUNTING_CHARS = frozenset('零〇一二兩三四五六七八九十')


def _without_mixed_clauses(text, changes, fixed, standing):
    """changes, without rule 9's in a clause where another number stays in Chinese: 十五加五 and
    五下、十下、十五下 stay whole. 一 alone (一下, 一個) and the set words do not count."""
    marks = [m.start() for m in _CLAUSE_MARK.finditer(text)]
    mine = {bisect.bisect(marks, start) for start, _, _, rule in changes if rule == 'rule9'}
    if not mine:
        return changes
    mixed, next_change = set(), 0
    for match in _NUMERAL_RUN.finditer(text):
        start, end = match.span()
        while next_change < len(changes) and changes[next_change][1] <= start:
            next_change += 1
        covered = next_change < len(changes) and changes[next_change][0] < end
        if covered or match.group(0) == '一' or any(fixed[start:end]) or any(standing[start:end]):
            continue
        if set(match.group(0)) & _COUNTING_CHARS:
            mixed.add(bisect.bisect(marks, start))
    return [c for c in changes
            if c[3] != 'rule9' or bisect.bisect(marks, c[0]) not in mixed or _announced(text, c[0])]


def _standing_hold(text, start, end, value, standing):
    """Why rule 9 leaves the number text[start:end], beside which no other rule found anything, or
    None when it writes it in digits. standing: the mask of STANDING_WORDS."""
    if end - start < 2:
        return 'ten by itself'
    announced = _announced(text, start)
    if (_short_form(text, start, end)
            and text.endswith(('版本', '版本是'), 0, start)):
        return 'a short form that may be a version'     # 版本四百二: 420 or 4.2
    if '億' in text[start:end] and value % 10 ** 8:
        return '億 with a rest'                  # 一億兩千萬 is not written 12000萬
    after = text[end:end + 1]
    if after in _NAMED_BY or (after == '世' and text[end + 1:end + 2] != '紀'):
        return 'a name'                         # 十三姨, 十五庄, 二十一路, 良十四世
    if (text[start - 1:start] in ('初', '《', '〈')
            or text.endswith(('正月', '臘月'), 0, start)):
        return 'a lunar day or a title'
    if after == '、' and not announced and (start == 0 or text[start - 1] in _OPENS):
        return 'the number of a heading or a list'      # 十一、就業
    # nobody calls a ticket a fool, but PR 十萬火急 stays
    if any(standing[start:end]) and not (announced and text[start:end] in ('二百五', '兩百五')):
        return 'a set word'
    if not announced and not _says_what(text, start, end, value):
        return 'nothing says what it counts'
    counter = next((word for word in _COUNTS_AFTER if text.startswith(word, end)), '')
    if (counter and (text[start - 1:start] in _TO or text[end + len(counter):end + len(counter) + 1] in _TO)
            and _counted_enumeration(text, start, end, counter)):
        return 'one end of a range'             # 從一分到一百分
    return _runs_on(text, start, end)


def _ordinal_from_a_hundred(text, start, end):
    """Whether 第 + text[start:end], 100 or more, is one number (第兩百九十一張, 第一百名) and not 第一 with
    a word behind it (第一百貨公司, 第一千萬不要)."""
    after = text[end:end + 1]
    if after and _is_han(after):
        if _short_form(text, start, end) or _cuts_a_word(text, end):
            return False
        if text[end - 1] in '千萬億':
            return after in '個名次位號筆件張人份條天台臺'
        if text[end - 1] == '百' and after in '度家步代科':
            return False                        # 百度, 百家
        return after in ('的' if text[end - 1] == '一' else '的是') or after != '分' and bool(
            _measure_after(text, end)[0] or text.startswith(_COUNTS_AFTER, end))
    return not _BY_NO_MEANS.fullmatch(text, start, end)


def _ticket_digits(run):
    """The digits of a ticket's number: read one by one (四零九, 一二三四) or as a number (四百二 -> 420)."""
    if len(run) > 1 and set(run) <= _SPOKEN_DIGITS:
        return ''.join(str(_DIGIT_VALUE[ch]) for ch in run)
    value = parse_chinese_numeral(run)
    return None if value is None else str(value)


def _hash_change(text, start, end):
    """The change for 井字號 and the numeral text[start:end] right behind it, or None."""
    if not text.endswith(_HASH, 0, start):
        return None
    digits, after = _ticket_digits(text[start:end]), text[end:end + 1]
    if (digits is None or _approximate_or_range(text, start, end) or _decimal_or_fraction(text, start, end)
            or text.startswith(('下', '次', '個'), end) or text[end - 1] == '兩' or '萬' in text[start:end]):
        return None
    if after and _is_han(after):
        # the sign without a number is a word: 井字號一定要加, 井字號兩邊, 井字號十分重要
        allowed = _AFTER_A_NUMBER if text[end - 1] != '一' else '的也' if end - start == 1 else _AFTER_A_ONE
        if after not in allowed or _cuts_a_word(text, end) or (
                text[end - 1] == '一' and _short_form(text, start, end)):
            return None
    return (start - len(_HASH), end, '#' + digits, 'hash')


# A version (#319): 版本三點二, r八點一, 零點五點零 rc. At most three dots of four characters: it is
# looked for from every numeral, so it must not read a long chain each time.
_VERSION_PARTS = re.compile(f'(?:點[{_NUMERAL_CHARS}]{{1,4}}){{1,3}}')
_VERSION_BEFORE = re.compile(r'(?:(版本?)|(?<![A-Za-z])(?:rc|RC|[rRvV])) ?$')
_VERSION_AFTER = re.compile(r' ?(?:版(?![面權畫圖])|(?:rc|RC)(?![A-Za-z]))')
# A time is no version: 正式版九點三十上線. Beside 版 or 版本 two parts that can be read as a time stay.
_MINUTES = re.compile('[二三四五]?十五?|[零〇][一二三四五六七八九]')


def _version_part(run):
    """The digits of one part of a version: read one by one (一四 -> 14) or as a number."""
    if set(run) <= _SPOKEN_DIGITS:
        return ''.join(str(_DIGIT_VALUE[ch]) for ch in run)
    value = parse_chinese_numeral(run)
    return None if value is None else str(value)


def _version_change(text, start, end):
    """The change for a version that starts with the numeral text[start:end], or None."""
    parts = _VERSION_PARTS.match(text, end)
    if not parts:
        return None
    stop, runs = parts.end(), [text[start:end], *parts.group(0).split('點')[1:]]
    if any(set(run) & set('百千萬億') for run in runs):
        return None
    before = _VERSION_BEFORE.search(text, max(0, start - 4), start)
    behind = _VERSION_AFTER.match(text, stop)
    after = text[stop:stop + 1]
    if not (before or behind) or text.endswith(_PARTS_OF_DAY, 0, start):
        return None
    if _measure_after(text, stop)[0] and not behind:
        return None                             # 新版三點三個人來測
    if after and _is_han(after) and not behind:
        weak = before.group(1) == '版' and text[stop - 1] == '一'      # 新版一點一是
        if after not in (_AFTER_A_ONE if weak else _AFTER_A_NUMBER):
            return None                         # 新版一點一滴, 三點一起, 三點二十分
    if _cuts_a_word(text, stop) or after in _NUMERAL_SET or after == '點':
        return None
    if (len(runs) == 2 and not (before and not before.group(1)) and text[stop:stop + 3].strip()[:2].lower() != 'rc'
            and (_MINUTES.fullmatch(runs[1]) and runs[1] != '十' or runs[0] == '兩' and not (
                before and before.group(1) == '版本'))):
        return None
    digits = [_version_part(run) for run in runs]
    if None in digits:
        return None
    return (start, stop, '.'.join(digits), 'version')


def _mask(words, text):
    """A bytearray as long as text: 1 at every character inside a match of the pattern `words`."""
    mask = bytearray(len(text))
    for match in words.finditer(text):
        mask[match.start():match.end()] = b'\x01' * (match.end() - match.start())
    return mask


def _fixed_mask(text, keep_words=()):
    """A bytearray as long as text: 1 at every character inside a fixed word or one of
    keep_words. One pass over the text per keep word that has a numeral in it (the others cannot
    matter), so a stranger's text and list cost the gateway linear time."""
    mask = _mask(_FIXED_WORD, text)
    for word in keep_words:
        if not _NUMERAL_SET.intersection(word):
            continue
        index = text.find(word)
        while index >= 0:
            mask[index:index + len(word)] = b'\x01' * len(word)
            index = text.find(word, index + len(word))
    return mask


def _counted_enumeration(text, start, end, word):
    """True when the count text[start:end] + word stands in a list or a range of counts of the
    same word (三週四週五週, 三天到五天, 一個鐘頭至兩個鐘頭): it stays, like a range (rule 6)."""
    before = start - len(word)
    if text[start - 1:start] in _RANGE_WORDS:
        before -= 1
    if before > 0 and text[before:before + len(word)] == word and text[before - 1] in _NUMERAL_SET:
        return True
    after = end + len(word)
    if text[after:after + 1] in _RANGE_WORDS:
        after += 1
    return (text[after:after + 1] in _NUMERAL_SET
            and (following := _NUMERAL_RUN.match(text, after)) is not None
            and text[following.end():following.end() + len(word)] == word)


def numeral_changes(text, keep_words=()):
    """[(start, end, digits, rule)]: what the step replaces, in text order.
    keep_words are left alone like the fixed words."""
    changes = []
    claimed = 0         # the minutes of a time are taken with their hour
    fixed = _fixed_mask(text, keep_words)
    standing = _mask(_STANDING_WORD, text)
    for match in _NUMERAL_RUN.finditer(text):
        run, start, end = match.group(0), match.start(), match.end()
        if start < claimed or any(fixed[start:end]):
            continue
        ticket = _hash_change(text, start, end)
        if ticket:
            changes.append(ticket)
            continue
        version = _version_change(text, start, end)
        if version and not any(fixed[start:version[1]]):
            changes.append(version)
            claimed = version[1]
            continue
        if run == '百':
            percent = _percent_change(text, start)
            if percent:
                changes.append(percent)
                claimed = percent[1]
                continue
        digits = _spoken_digit_string(run)
        if digits is not None:
            if not _cuts_a_word(text, end):
                changes.append((start, end, digits, 'rule7'))
            continue
        value = parse_chinese_numeral(run)
        if (value is None or _approximate_or_range(text, start, end)
                or text[start - 1:start] in _WEEKDAY_BEFORE):
            continue
        if text[start - 1:start] != '第':
            # bounded look-back: the two characters between the last change and this run
            after_a_time = (bool(changes) and changes[-1][3] == 'rule5'
                            and start - changes[-1][1] == 2
                            and text[start - 2:start] in ('點到', '點至'))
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
            # 第七第八章: the first ordinal is a place too.
            position = text[end:end + 1]
            if position == '第':
                following = _NUMERAL_RUN.match(text, end + 1)
                position = text[following.end():following.end() + 1] if following else ''
            # from 100 on it is no item of a list: 第兩百九十一張 is a number that is looked up (#319)
            if position in _DOCUMENT_POSITIONS and not _short_form(text, start, end):
                changes.append((start, end, str(value), 'rule4'))
            elif value >= 100 and _ordinal_from_a_hundred(text, start, end):
                changes.append((start, end, _numeral_digits(run, value), 'rule4'))
        elif kind and (_short_form(text, start, end) and not text.startswith(('台幣', '臺幣'), end)
                       or _cuts_a_word(text, end)):
            continue                            # 十萬一個月, 一百三個
        elif kind and _counted_enumeration(text, start, end, word):
            continue
        elif kind and value >= 10:
            changes.append((start, end, _numeral_digits(run, value), 'rule3'))
        elif kind == 'unit' and 2 <= value <= 9:
            changes.append((start, end, str(value), 'rule2'))
        elif not kind and value >= 10 and _standing_hold(text, start, end, value, standing) is None:
            changes.append((start, end, _numeral_digits(run, value), 'rule9'))
    changes = _without_mixed_clauses(text, changes, fixed, standing)
    signs = [(m.start(), m.end(), '#', 'hash') for m in _HASH_BEFORE_DIGITS.finditer(text)]
    return sorted(changes + signs) if signs else changes


def apply(text, keep_words=()):
    """(text with the changes made, the changes) for text; keep_words are left alone."""
    changes = numeral_changes(text, keep_words)
    if not changes:
        return text, changes
    pieces, last = [], 0
    for start, end, digits, _ in changes:
        pieces += [text[last:start], digits]
        last = end
    return ''.join(pieces) + text[last:], changes
