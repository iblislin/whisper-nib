# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Timed subtitle cues and the four export formats of the offline transcriber (plan Task 1).

A Cue is one piece of text with absolute times in the source file. shape_cue splits a cue that is
too long in time or too wide for two lines; wrap_lines lays one cue out in at most two lines; the
writers render cues as SRT, WebVTT, ASS (picture formats) or TXT (no times). encode() returns the
bytes, UTF-8 with a BOM where FORMATS asks for one. Nothing here touches the file system.

A `Style` (text colour, background colour and opacity, font size; #103) is what an export looks
like. `support()` says which of the four a format can carry (ASS and WebVTT all, SRT the text
colour, TXT none); `encode()` writes the style as far as the format can, and a default style writes
exactly what an export without one always wrote.
"""
import bisect
import codecs
import itertools
import math
import os
import re
from collections import namedtuple
from typing import NamedTuple

Cue = namedtuple('Cue', 'start end text')

# -- the style of an export (#103) ----------------------------------------------------------------
SIZES = ('small', 'medium', 'large')
ASS_FONT_SIZE = {'small': 44, 'medium': 54, 'large': 70}        # PlayResY 1080; medium is the old 54
VTT_FONT_PERCENT = {'small': 80, 'medium': 100, 'large': 130}   # of the player's own cue size
_HEX_COLOUR = re.compile(r'^#[0-9A-Fa-f]{6}$')


class Style(NamedTuple):
    """How an export looks: the colour of the text, the colour and opacity (0 to 100 %) of the box
    behind it, and the font size, one of SIZES. Which of them a format can carry is `support()`."""
    text_colour: str = '#FFFFFF'
    background_colour: str = '#000000'
    opacity: int = 0
    size: str = 'medium'

    @classmethod
    def from_mapping(cls, mapping):
        """A style from a remembered mapping, field by field: a field that is missing or not
        valid is the default's. Anything that is not a mapping is the default style."""
        if not isinstance(mapping, dict):
            return DEFAULT_STYLE
        values = {}
        for field in cls._fields:
            value = mapping.get(field)
            default = getattr(DEFAULT_STYLE, field)
            if field.endswith('colour'):
                ok = isinstance(value, str) and _HEX_COLOUR.match(value)
                value = value.upper() if ok else default
            elif field == 'opacity':
                ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100
                value = value if ok else default
            else:
                value = value if value in SIZES else default
            values[field] = value
        return cls(**values)

    def to_mapping(self):
        return self._asdict()


DEFAULT_STYLE = Style()


class Support(NamedTuple):
    """What a format can carry of a style."""
    colour: bool
    background: bool
    size: bool


SUPPORT = {
    'ass': Support(True, True, True),       # PrimaryColour, BackColour with alpha, Fontsize
    'vtt': Support(True, True, True),       # a STYLE block: ::cue { color; background; font-size }
    'srt': Support(True, False, False),     # <font color> only; the player decides the rest
    'txt': Support(False, False, False),    # plain text
}


def support(fmt):
    return SUPPORT[fmt]


def effective(fmt, style):
    """`style` as far as `fmt` can carry it; what it cannot is the default's (so a file does not
    change because of an option its format ignores)."""
    style = DEFAULT_STYLE if style is None else style
    can = SUPPORT[fmt]
    return Style(style.text_colour if can.colour else DEFAULT_STYLE.text_colour,
                 style.background_colour if can.background else DEFAULT_STYLE.background_colour,
                 style.opacity if can.background else DEFAULT_STYLE.opacity,
                 style.size if can.size else DEFAULT_STYLE.size)


def _rgb(colour):
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def _ass_colour(colour, opacity=100):
    """`&HAABBGGRR`: the bytes run blue, green, red, and the alpha is inverted (00 is opaque)."""
    red, green, blue = _rgb(colour)
    alpha = int((100 - opacity) / 100 * 255 + 0.5)
    return f'&H{alpha:02X}{blue:02X}{green:02X}{red:02X}'

MAX_CUE_S = 7.0          # the longest time one cue may cover
LINE_WIDTH = 20.0        # full-width characters per line; an ASCII character counts half
MAX_LINES = 2            # a cue is laid out in at most two lines
PARAGRAPH_GAP_S = 2.0    # TXT: a pause longer than this starts a new paragraph

# Characters after which a line or a cue piece may break.
BREAK_CHARS = '，。！？、；：,.!?;:'

_EPS = 1e-9                          # float tolerance for the seven-second and width comparisons
_WIDTH_LIMIT = MAX_LINES * LINE_WIDTH

# -- what must not be cut apart (#492) -------------------------------------------------------------
# A Latin (or Hangul, Greek ...) word or a number, with what stands inside or around it: 3.2, 1,250,
# 12:30, km/h, example.com, -3.5%, $100. Han and kana are not letters here.
_LETTER = r'(?:(?![\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff])[^\W_])'
_TOKEN = re.compile(rf'[+\-−±$＄]?{_LETTER}+(?:(?:://|[./\-_\'’&@]|(?<=\d)[,:](?=\d)){_LETTER}+)*'
                    r'[+#%％‰℃°]*')
# after a number: its sign of percent, or a short unit in Latin letters (km, GB, mmHg, km/h)
_NUMBER_TAIL = re.compile(r' ?(?:[%％‰℃°]|(?=[^\W\d_])([A-Za-z/]+)(?![A-Za-z0-9]))')
_CHINESE_NUMBER = re.compile('[〇零一二兩三四五六七八九十百千萬億點]{2,}')
# half-width text without a space, up to the punctuation at its end: .env, abc.com/s?q=1
_RUN = re.compile(r'[!-~]*[!-~](?<![,.!?;:])')
_PARTICLES = '的了嗎呢吧'       # as words of their own they belong to what stands before them
_NOT_FIRST = '」』）)】》〉”’' + BREAK_CHARS    # a part does not begin with one of these,
_NOT_LAST = '「『（(【《〈“‘'                   # and does not end with one of these

_installed = None        # the getter of the dictionary, made at the first long cue or line


def _dictionary():
    """The dictionary for cutting words (lexicon.Words), or None when it cannot be had: then cues and
    lines are cut as before #492. Imported here: a short text never loads it."""
    global _installed
    try:
        if _installed is None:
            from whispernib.homophone_candidates import InstalledLexicon
            _installed = InstalledLexicon().get
        return _installed()
    except Exception as error:      # an export must not fail for the sake of a nicer cut
        print(f'subtitles: words are not looked for ({type(error).__name__})')
        return None


def _units(text, lexicon):
    """[(start, end)] of what is one thing: each word, and each number with its unit."""
    from whispernib.word_cutting import is_han, segment
    units, words, at = [], {}, 0      # words: start -> end of each dictionary word
    while at < len(text):
        if not is_han(text[at]):
            at += 1
            continue
        end = at + 1
        while end < len(text) and is_han(text[end]):
            end += 1
        for length in segment(lexicon, text[at:end]):
            words[at] = at + length
            units.append((at, at + length))
            at += length
    units += [m.span() for m in _RUN.finditer(text)]
    numbers = [m.span() for m in _CHINESE_NUMBER.finditer(text)]
    for match in _TOKEN.finditer(text):
        units.append(match.span())
        if match.group()[-1].isdigit() or match.group()[-1] in '%％‰':
            numbers.append(match.span())
    for start, end in numbers:
        units.append((start, end))
        tail = _NUMBER_TAIL.match(text, end)
        if tail and (tail[1] is None or len(tail[1]) <= 4 or '/' in tail[1]):
            units.append((start, tail.end()))
            continue
        after = end + 1 if text[end:end + 1] == ' ' else end
        if after in words:
            units.append((start, words[after]))
    return units


def _places(text, units, fits):
    """(marks, allowed): where a part may end after punctuation, and where it may end at all. A unit
    that does not fit the limits by itself (`fits(start, end)`) is no unit: it is cut as before."""
    inside = set()
    for start, end in units:
        if fits(start, end):
            inside.update(range(start + 1, end))
    bound = {start for start, end in units if end - start == 1 and text[start] in _PARTICLES
             and text[start - 1:start] not in tuple(BREAK_CHARS)}
    allowed = [p for p in range(1, len(text)) if p not in inside and p not in bound
               and text[p] not in _NOT_FIRST and text[p - 1] not in _NOT_LAST]
    marks = [p for p in range(1, len(text)) if text[p - 1] in BREAK_CHARS and p not in inside
             and p - 1 not in inside]
    return marks, allowed


def _lonely(text, cut, start, separators):
    """Whether a cut at `cut` leaves a single character alone: between it and the start of its part,
    the end of the text, or the nearest punctuation or space."""
    before = max([p for p in separators if start < p < cut], default=start)
    after = min([p for p in separators if p > cut], default=len(text))
    return len(text[before:cut].strip()) == 1 or len(text[cut:after].strip()) == 1


def _nearest(text, places, target, start, separators):
    """The place nearest `target`; the one beside it when it would leave a character alone."""
    at = min(range(len(places)), key=lambda i: (abs(places[i] - target), places[i]))
    if _lonely(text, places[at], start, separators):
        beside = [places[i] for i in (at - 1, at + 1)
                  if 0 <= i < len(places) and not _lonely(text, places[i], start, separators)]
        if beside:
            return min(beside, key=lambda p: (abs(p - target), p))
    return places[at]


def _separators(text, marks):
    return sorted(set(marks) | {i for i, ch in enumerate(text) if ch == ' '}
                  | {i + 1 for i, ch in enumerate(text) if ch == ' '})

# ASS header with one default style: bottom-centre (Alignment 2 is the 19th field, index 18).
ASS_HEADER = (
    '[Script Info]\n'
    'ScriptType: v4.00+\n'
    'PlayResX: 1920\n'
    'PlayResY: 1080\n'
    'WrapStyle: 0\n'
    '\n'
    '[V4+ Styles]\n'
    'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, '
    'Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, '
    'Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n'
    'Style: Default,Microsoft JhengHei,54,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,'
    '0,0,0,0,100,100,0,0,1,2,0,2,10,10,40,1\n'
    '\n'
    '[Events]\n'
    'Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
)
ASS_BOX_PADDING = 6      # BorderStyle 3 draws the box this far around the text (the Outline field)


def ass_header(style=None):
    """The ASS header. A default style is `ASS_HEADER` exactly; otherwise the Default style takes the
    text colour (PrimaryColour), the font size and the background: BackColour with its alpha, and
    BorderStyle 3 (an opaque box) when there is any opacity. The box is drawn in the outline colour
    by VSFilter and in the back colour by other renderers, so both carry the background; without
    opacity the text keeps its black outline."""
    style = effective('ass', style)
    if style == DEFAULT_STYLE:
        return ASS_HEADER
    back = _ass_colour(style.background_colour, style.opacity)
    box = style.opacity > 0
    fields = ['Default', 'Microsoft JhengHei', str(ASS_FONT_SIZE[style.size]),
              _ass_colour(style.text_colour), '&H000000FF', back if box else '&H00000000', back,
              '0', '0', '0', '0', '100', '100', '0', '0', '3' if box else '1',
              str(ASS_BOX_PADDING if box else 2), '0', '2', '10', '10', '40', '1']
    old_line = next(line for line in ASS_HEADER.split('\n') if line.startswith('Style: Default,'))
    return ASS_HEADER.replace(old_line, 'Style: ' + ','.join(fields))


def _char_width(ch):
    return 0.5 if ord(ch) < 128 else 1.0


def text_width(text):
    """Width of `text` in full-width units; an ASCII character counts half a unit."""
    return sum(_char_width(ch) for ch in text)


def _widths(text):
    """`widths[i]` is the width of text[:i]."""
    return list(itertools.accumulate((_char_width(ch) for ch in text), initial=0.0))


def _fits(piece, seconds):
    return seconds <= MAX_CUE_S + _EPS and text_width(piece) <= _WIDTH_LIMIT


def _split_points(text, pieces, use_punctuation, punctuation):
    """Interior boundaries that cut `text` into `pieces` parts, or None when they cannot be strictly
    increasing inside the text.

    Boundary k aims at the proportional character position k * len / pieces. With use_punctuation
    it moves to the nearest of `punctuation` (positions), among those after the previous boundary;
    without punctuation ahead, or with use_punctuation False, it is the exact (rounded) position.
    """
    length = len(text)
    bounds = []
    previous = 0
    for k in range(1, pieces):
        target = length * k / pieces
        ahead = [p for p in punctuation if p > previous] if use_punctuation else []
        if ahead:
            boundary = min(ahead, key=lambda p: (abs(p - target), p))
        else:
            boundary = max(previous + 1, round(target))
        if boundary >= length:
            return None
        bounds.append(boundary)
        previous = boundary
    return bounds


def _timed(start, end, text, edges):
    """Cues for the pieces of `text` between `edges` (0, the boundaries, len(text)); the times are
    shared out by character count, and the first start and last end are exactly `start` and `end`.
    """
    length = len(text)
    span = end - start
    last = len(edges) - 2
    cues = []
    for i in range(last + 1):
        a, b = edges[i], edges[i + 1]
        cue_start = start if i == 0 else start + span * a / length
        cue_end = end if i == last else start + span * b / length
        # A cut after "a," leaves the next piece starting with the space; CJK has none to strip.
        cues.append(Cue(cue_start, cue_end, text[a:b].strip()))
    return [cue for cue in cues if cue.text] or cues    # a piece of only spaces is no cue


def _split_as_before(text, span, punctuation):
    """(edges, pieces) of the split by punctuation and exact position: the whole rule until #492, and
    still the rule where every cut falls on punctuation or there is no dictionary."""
    length = len(text)
    fewest = max(1,
                 math.ceil(span / MAX_CUE_S - _EPS),
                 math.ceil(text_width(text) / _WIDTH_LIMIT - _EPS))
    for pieces in range(fewest, length + 1):
        for use_punctuation in (True, False):
            bounds = _split_points(text, pieces, use_punctuation, punctuation)
            if bounds is None:
                continue
            edges = [0] + bounds + [length]
            if all(_fits(text[a:b], span * (b - a) / length) for a, b in zip(edges, edges[1:])):
                return edges, pieces
    return list(range(length + 1)), length


def _split_between_words(text, span, marks, allowed, units, at_least):
    """Edges of `at_least` or more cues whose cuts are punctuation or else between words, each cue
    fitting the limits in time and, on two lines cut between words, in width. None when there are
    no such edges."""
    length = len(text)
    widths = _widths(text)
    places = [0] + allowed + [length]
    # what is wider than a line and still one unit cannot be helped on its line
    long_words = [(a, b) for a, b in units if widths[b] - widths[a] > LINE_WIDTH]

    def good(a, b):
        total = widths[b] - widths[a]
        if not (span * (b - a) / length <= MAX_CUE_S + _EPS and total <= _WIDTH_LIMIT):
            return False
        if total <= LINE_WIDTH or any(a <= x and y <= b for x, y in long_words):
            return True
        return any(widths[p] - widths[a] <= LINE_WIDTH and widths[b] - widths[p] <= LINE_WIDTH
                   for p in places[bisect.bisect_right(places, a):bisect.bisect_left(places, b)])

    # need[p]: the fewest cues that the text from p can be cut into
    need = {length: 0}
    for i in range(len(places) - 2, -1, -1):
        best = math.inf
        for q in places[i + 1:]:
            if span * (q - places[i]) / length > MAX_CUE_S + _EPS or widths[q] - widths[places[i]] > _WIDTH_LIMIT:
                break
            if need[q] + 1 < best and good(places[i], q):
                best = need[q] + 1
        need[places[i]] = best
    if need[0] == math.inf:
        return None
    pieces = max(need[0], min(at_least, len(places) - 1))
    separators = _separators(text, marks)
    edges = [0]
    for k in range(1, pieces):
        start, rest = edges[-1], pieces - k
        first = bisect.bisect_right(places, start)
        ahead = [q for i, q in enumerate(places[first:-1], first)
                 if need[q] <= rest <= len(places) - 1 - i and good(start, q)]
        target = length * k / pieces
        marked = [q for q in ahead if q in marks]
        edges.append(min(marked, key=lambda p: (abs(p - target), p)) if marked
                     else _nearest(text, ahead, target, start, separators))
    return edges + [length]


def shape_cue(start, end, text):
    """Split one timed text into the fewest cues that each fit MAX_CUE_S and two lines.

    Break points are the punctuation nearest the proportional character position, and where there is
    none, the nearest boundary of a word (#492; see _split_between_words, which may need one cue
    more than a cut inside a word would). Without the dictionary it is the exact position. Times are
    shared out by character count (spec 5.3). A text that no split can fit (for example a single
    character longer than MAX_CUE_S) comes back one character per cue.
    """
    span = end - start
    if not text or (span <= MAX_CUE_S + _EPS and text_width(text) <= _WIDTH_LIMIT):
        return [Cue(start, end, text)]
    length = len(text)
    lexicon = _dictionary()
    if lexicon is None:
        marks = [i + 1 for i, ch in enumerate(text) if ch in BREAK_CHARS and i + 1 < length]
        return _timed(start, end, text, _split_as_before(text, span, marks)[0])
    units = _units(text, lexicon)
    marks, allowed = _places(text, units,
                             lambda a, b: _fits(text[a:b].strip(), span * (b - a) / length))
    edges, pieces = _split_as_before(text, span, marks)
    if not set(edges[1:-1]) <= set(marks):
        edges = _split_between_words(text, span, marks, allowed, units, pieces) or edges
    return _timed(start, end, text, edges)


def wrap_lines(text):
    """At most MAX_LINES lines: break after the punctuation nearest the middle, else at the boundary
    of a word nearest to the end of the first LINE_WIDTH."""
    total = text_width(text)
    if total <= LINE_WIDTH:
        return [text]
    middle = total / 2
    widths = _widths(text)
    lexicon = _dictionary()
    if lexicon is None:
        units, allowed = [], []
        marks = [i + 1 for i, ch in enumerate(text[:-1]) if ch in BREAK_CHARS]
    else:
        units = _units(text, lexicon)
        marks, allowed = _places(text, units,
                                 lambda a, b: text_width(text[a:b].strip()) <= LINE_WIDTH)
    if marks:
        cut = min(marks, key=lambda p: (abs(widths[p] - middle), p))
    else:
        cut = max([p for p in range(1, len(text)) if widths[p] <= LINE_WIDTH], default=1)
        most = max(LINE_WIDTH, total - widths[cut])
        between = [p for p in allowed
                   if widths[p] <= LINE_WIDTH and total - widths[p] <= most]
        if between:
            cut = _nearest(text, between, cut, 0, _separators(text, marks))
    return [text[:cut], text[cut:]]


def _ticks(cue, per_second):
    """Start and end of `cue` as whole ticks (ms or cs), rounded half up; end never before start."""
    start = max(0, math.floor(cue.start * per_second + 0.5))
    end = max(start, math.floor(cue.end * per_second + 0.5))
    return start, end


def _clock(ms, sep):
    """HH:MM:SS<sep>mmm, with sep ',' for SRT and '.' for WebVTT."""
    hours, rest = divmod(ms, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f'{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}'


def _ass_clock(cs):
    """H:MM:SS.cc, the ASS time form: one-digit hours, centiseconds."""
    hours, rest = divmod(cs, 360000)
    minutes, rest = divmod(rest, 6000)
    seconds, centis = divmod(rest, 100)
    return f'{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}'


def to_srt(cues, style=None):
    """SRT carries the text colour only, as `<font color>` round every line (a player may ignore
    it); a default text colour writes no tag at all."""
    colour = effective('srt', style).text_colour
    tagged = colour != DEFAULT_STYLE.text_colour
    blocks = []
    for number, cue in enumerate(cues, 1):
        start, end = _ticks(cue, 1000)
        lines = wrap_lines(cue.text)
        if tagged:
            lines = [f'<font color="{colour}">{line}</font>' for line in lines]
        blocks.append(f'{number}\n{_clock(start, ",")} --> {_clock(end, ",")}\n'
                      + '\n'.join(lines) + '\n\n')
    return ''.join(blocks)


def vtt_style_block(style):
    """The `STYLE` block of a WebVTT file for `style`, or '' for the default style. It holds one
    `::cue` rule with the three properties WebVTT players take (a desktop player may ignore it)."""
    style = effective('vtt', style)
    if style == DEFAULT_STYLE:
        return ''
    red, green, blue = _rgb(style.background_colour)
    return ('STYLE\n::cue {\n'
            f'  color: {style.text_colour};\n'
            f'  background: rgba({red}, {green}, {blue}, {style.opacity / 100:g});\n'
            f'  font-size: {VTT_FONT_PERCENT[style.size]}%;\n'
            '}\n\n')


def to_vtt(cues, style=None):
    blocks = ['WEBVTT\n\n' + vtt_style_block(style)]
    for cue in cues:
        start, end = _ticks(cue, 1000)
        blocks.append(f'{_clock(start, ".")} --> {_clock(end, ".")}\n'
                      + '\n'.join(wrap_lines(cue.text)) + '\n\n')
    return ''.join(blocks)


def to_ass(cues, style=None):
    lines = [ass_header(style)]
    for cue in cues:
        start, end = _ticks(cue, 100)
        text = '\\N'.join(wrap_lines(cue.text))
        lines.append(f'Dialogue: 0,{_ass_clock(start)},{_ass_clock(end)},Default,,0,0,0,,{text}\n')
    return ''.join(lines)


def to_txt(cues, style=None):
    """One line per cue, no times; a blank line before a cue that starts more than PARAGRAPH_GAP_S
    after the previous one ended. Plain text has no style: `style` is accepted and ignored."""
    lines = []
    previous_end = None
    for cue in cues:
        if previous_end is not None and cue.start - previous_end > PARAGRAPH_GAP_S:
            lines.append('\n')
        lines.append(cue.text + '\n')
        previous_end = cue.end
    return ''.join(lines)


# format -> (writer, file extension, whether the file starts with a UTF-8 BOM)
FORMATS = {
    'srt': (to_srt, 'srt', True),
    'vtt': (to_vtt, 'vtt', False),
    'ass': (to_ass, 'ass', True),
    'txt': (to_txt, 'txt', False),
}


def encode(fmt, cues, style=None):
    """The file's bytes. `style` (a `Style`) is applied as far as `fmt` can carry it; none, or the
    default style, writes what an export always wrote."""
    writer, _extension, bom = FORMATS[fmt]
    data = writer(cues, style).encode('utf-8')
    return codecs.BOM_UTF8 + data if bom else data


def _hhmmss(seconds):
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours:02d}{minutes:02d}{secs:02d}'


def default_export_name(source_name, fmt, cues, whole):
    """`<stem>.<ext>`; a range export adds `_HHMMSS-HHMMSS` from the first cue's start to the last
    cue's end. An empty range has no times to name it by, so it gets the plain name."""
    stem = os.path.splitext(source_name)[0]
    extension = FORMATS[fmt][1]
    if whole or not cues:
        return f'{stem}.{extension}'
    return f'{stem}_{_hhmmss(cues[0].start)}-{_hhmmss(cues[-1].end)}.{extension}'
