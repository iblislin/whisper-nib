# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Timed subtitle cues and the four export formats of the offline transcriber (plan Task 1).

A Cue is one piece of text with absolute times in the source file. shape_cue splits a cue that is
too long in time or too wide for two lines; wrap_lines lays one cue out in at most two lines; the
writers render cues as SRT, WebVTT, ASS (picture formats) or TXT (no times). encode() returns the
bytes, UTF-8 with a BOM where FORMATS asks for one. Nothing here touches the file system.
"""
import codecs
import math
import os
from collections import namedtuple

Cue = namedtuple('Cue', 'start end text')

MAX_CUE_S = 7.0          # the longest time one cue may cover
LINE_WIDTH = 20.0        # full-width characters per line; an ASCII character counts half
MAX_LINES = 2            # a cue is laid out in at most two lines
PARAGRAPH_GAP_S = 2.0    # TXT: a pause longer than this starts a new paragraph

# Characters after which a line or a cue piece may break.
BREAK_CHARS = '，。！？、；：,.!?;:'

_EPS = 1e-9                          # float tolerance for the seven-second and width comparisons
_WIDTH_LIMIT = MAX_LINES * LINE_WIDTH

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


def _char_width(ch):
    return 0.5 if ord(ch) < 128 else 1.0


def text_width(text):
    """Width of `text` in full-width units; an ASCII character counts half a unit."""
    return sum(_char_width(ch) for ch in text)


def _fits(piece, seconds):
    return seconds <= MAX_CUE_S + _EPS and text_width(piece) <= _WIDTH_LIMIT


def _split_points(text, pieces, use_punctuation):
    """Interior boundaries that cut `text` into `pieces` parts, or None when they cannot be strictly
    increasing inside the text.

    Boundary k aims at the proportional character position k * len / pieces. With use_punctuation
    it moves to the punctuation nearest that position, among those after the previous boundary;
    without punctuation ahead, or with use_punctuation False, it is the exact (rounded) position.
    """
    length = len(text)
    punctuation = [i + 1 for i, ch in enumerate(text) if ch in BREAK_CHARS and i + 1 < length]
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


def shape_cue(start, end, text):
    """Split one timed text into the fewest cues that each fit MAX_CUE_S and two lines.

    Break points are the punctuation nearest the proportional character position. When that split
    does not fit at a given piece count, the exact-position split is tried before adding a piece.
    Times are shared out by character count (spec 5.3). A text that no split can fit (for example a
    single character longer than MAX_CUE_S) comes back one character per cue.
    """
    span = end - start
    if not text or (span <= MAX_CUE_S + _EPS and text_width(text) <= _WIDTH_LIMIT):
        return [Cue(start, end, text)]
    length = len(text)
    fewest = max(1,
                 math.ceil(span / MAX_CUE_S - _EPS),
                 math.ceil(text_width(text) / _WIDTH_LIMIT - _EPS))
    for pieces in range(fewest, length + 1):
        for use_punctuation in (True, False):
            bounds = _split_points(text, pieces, use_punctuation)
            if bounds is None:
                continue
            edges = [0] + bounds + [length]
            if all(_fits(text[a:b], span * (b - a) / length) for a, b in zip(edges, edges[1:])):
                return _timed(start, end, text, edges)
    return _timed(start, end, text, list(range(length + 1)))


def wrap_lines(text):
    """At most MAX_LINES lines: break after the punctuation nearest the middle, else at LINE_WIDTH."""
    total = text_width(text)
    if total <= LINE_WIDTH:
        return [text]
    middle = total / 2
    best = None                       # (distance from the middle, boundary)
    acc = 0.0
    for i, ch in enumerate(text[:-1]):
        acc += _char_width(ch)
        if ch in BREAK_CHARS:
            distance = abs(acc - middle)
            if best is None or distance < best[0]:
                best = (distance, i + 1)
    if best is not None:
        cut = best[1]
    else:
        cut = 1
        acc = 0.0
        for i, ch in enumerate(text[:-1]):
            acc += _char_width(ch)
            if acc > LINE_WIDTH:
                break
            cut = i + 1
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


def to_srt(cues):
    blocks = []
    for number, cue in enumerate(cues, 1):
        start, end = _ticks(cue, 1000)
        blocks.append(f'{number}\n{_clock(start, ",")} --> {_clock(end, ",")}\n'
                      + '\n'.join(wrap_lines(cue.text)) + '\n\n')
    return ''.join(blocks)


def to_vtt(cues):
    blocks = ['WEBVTT\n\n']
    for cue in cues:
        start, end = _ticks(cue, 1000)
        blocks.append(f'{_clock(start, ".")} --> {_clock(end, ".")}\n'
                      + '\n'.join(wrap_lines(cue.text)) + '\n\n')
    return ''.join(blocks)


def to_ass(cues):
    lines = [ASS_HEADER]
    for cue in cues:
        start, end = _ticks(cue, 100)
        text = '\\N'.join(wrap_lines(cue.text))
        lines.append(f'Dialogue: 0,{_ass_clock(start)},{_ass_clock(end)},Default,,0,0,0,,{text}\n')
    return ''.join(lines)


def to_txt(cues):
    """One line per cue, no times; a blank line before a cue that starts more than PARAGRAPH_GAP_S
    after the previous one ended."""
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


def encode(fmt, cues):
    writer, _extension, bom = FORMATS[fmt]
    data = writer(cues).encode('utf-8')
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
