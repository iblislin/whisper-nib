# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The audio of each transcript segment, as a file of its own (#123).

The cue times of `transcript.json` are the cut points; FFmpeg cuts each clip from the SOURCE
media file (`media.cut_clip`: decoded, so it starts on the exact sample), as WAV (16-bit PCM, the
default: it plays everywhere) or FLAC (lossless), always at the source's sample rate and channel
count. Audio only: no video and no source container.

What is written depends on how many segments the range holds:

    one      a single file at the path the user chose (`export_single`)
    several  a NEW folder `<media stem> <audio folder word>` inside the folder the user chose
             (`unique_folder`: `... (2)`, `... (3)`, never an existing one), holding
             `0001_<HH-MM-SS.mmm>.<ext>` and so on, and `segments.csv` (`export_many`)

A clip's number is the cue's place in the whole transcript (the first cue is 1), whatever the
range, so a file name still points at the same sentence after an export of a selection. The time
in a name is the cue's start in the SOURCE, `HH-MM-SS.mmm` (a colon is not allowed in a Windows
file name).

Failure and cancel leave nothing half done. A single file is cut to `<name>.part` (another name when
there is a file of that one) and renamed over
the target only when FFmpeg finished (a file of that name the user agreed to replace stays until
then); a folder that was started is emptied of what this run wrote and removed again. Nothing here
touches Qt, the transcript store or the correction files.
"""
import csv
import os
from typing import NamedTuple

from whispernib.transcripts import media

FORMATS = ('wav', 'flac')
DEFAULT_FORMAT = 'wav'
CSV_NAME = 'segments.csv'
CSV_COLUMNS = ('file', 'start', 'end', 'text')
MIN_CLIP_S = 0.1            # a cue shorter than this (or with no length) still gets this much
NUMBER_DIGITS = 4           # 0001; a transcript of more than 9999 cues widens it
PART_SUFFIX = '.part'


class Clip(NamedTuple):
    """One segment to write: its number (1-based place in the transcript), its times in the
    source in seconds, its current text (an edit when there is one) and the number of lines of
    the transcript (0: not known), which sets the zero padding."""
    number: int
    start: float
    end: float
    text: str
    total: int = 0

    @property
    def duration(self):
        return max(MIN_CLIP_S, self.end - self.start)


def _split(seconds):
    millis = max(0, int(round(seconds * 1000)))
    hours, rest = divmod(millis, 3600 * 1000)
    minutes, rest = divmod(rest, 60 * 1000)
    secs, millis = divmod(rest, 1000)
    return hours, minutes, secs, millis


def file_stamp(seconds):
    """`HH-MM-SS.mmm`, the form a file name carries."""
    return '{:02d}-{:02d}-{:02d}.{:03d}'.format(*_split(seconds))


def csv_stamp(seconds):
    """`HH:MM:SS.mmm`, the form `segments.csv` carries."""
    return '{:02d}:{:02d}:{:02d}.{:03d}'.format(*_split(seconds))


def number_text(number, total=0):
    """Line `number` of a transcript of `total` lines, zero padded: what the sentence list shows
    and what the exported file names carry, so the two agree (#226)."""
    width = max(NUMBER_DIGITS, len(str(max(number, total))))
    return f'{number:0{width}d}'


def single_name(stem, clip, fmt):
    """`<media stem>_<NNNN>_<HH-MM-SS.mmm>.<ext>`: the suggested name of a one-segment export."""
    return f'{stem}_{number_text(clip.number, clip.total)}_{file_stamp(clip.start)}.{fmt}'


def folder_clip_name(clip, fmt):
    """`<NNNN>_<HH-MM-SS.mmm>.<ext>`: a clip inside the export folder."""
    return f'{number_text(clip.number, clip.total)}_{file_stamp(clip.start)}.{fmt}'


def unique_folder(parent, name):
    """Create `name` inside `parent`, or `name (2)`, `name (3)` ... when that exists, and return
    its path. `mkdir` is the test, so two exports at once cannot take the same one, and an
    existing folder or file is never entered or replaced."""
    candidate, attempt = name, 1
    while True:
        path = os.path.join(parent, candidate)
        try:
            os.mkdir(path)
        except FileExistsError:
            attempt += 1
            candidate = f'{name} ({attempt})'
            continue
        return path


def free_name(path):
    """`path`, or `name (2).ext`, `name (3).ext` ... when there is something of that name."""
    stem, ext = os.path.splitext(path)
    candidate, attempt = path, 1
    while os.path.lexists(candidate):
        attempt += 1
        candidate = f'{stem} ({attempt}){ext}'
    return candidate


def _new_part(target):
    """An empty file of ours beside `target`, for FFmpeg to write over: the user can have a file of the
    name `<target>.part`, a download for one (#359)."""
    while True:
        part = free_name(target + PART_SUFFIX)
        try:
            os.close(os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666))
        except FileExistsError:
            continue            # somebody was faster
        return part


def write_segments_csv(path, rows):
    """`rows`: (file name, Clip) each. UTF-8 with a BOM, which is what makes Excel read the
    Chinese text right; columns `CSV_COLUMNS`, times as `HH:MM:SS.mmm`."""
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(CSV_COLUMNS)
        for name, clip in rows:
            writer.writerow([name, csv_stamp(clip.start), csv_stamp(clip.end), clip.text])


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def read_source(source, read, find=lambda: None):
    """`read(path)` with the source where it is now; returns what `read` returns.

    The sound of a recording gets another name once, when it has become a FLAC, and nobody waits for
    a reader (recording_files.FlacKeeper, #571). `find()` is its path as it is now, None when there is
    none and for every other source, which is read at `source`. It is asked before the read, and again
    after one that failed, because the WAV can go before FFmpeg has opened it. Only another path is
    read then, and only once: a sound that is really gone fails with the first error."""
    path = find() or source
    try:
        return read(path)
    except media.MediaError as error:
        moved = None if error.kind == 'cancelled' else find()
        if moved is None or moved == path:
            raise
    return read(moved)


def export_single(clip, source, ffmpeg, fmt, target, cancelled=lambda: False, low_priority=True,
                  find=lambda: None):
    """Cut `clip` of `source` to `target`; returns [target]. The file appears only when it is
    whole. Raises media.MediaError ('cancelled', 'decode_failed', ...) or OSError. `find`: see
    `read_source`."""
    def cut(path):
        part = _new_part(target)
        try:
            media.cut_clip(path, ffmpeg, clip.start, clip.duration, part, fmt, cancelled, low_priority)
            os.replace(part, target)
        except BaseException:
            _remove(part)
            raise

    read_source(source, cut, find)
    return [target]


def export_many(clips, source, ffmpeg, fmt, parent, folder_name, on_progress=lambda done, total: None,
                cancelled=lambda: False, low_priority=True, find=lambda: None):
    """Cut every clip of `clips` into a new folder of `parent` named after `folder_name`, then
    write `segments.csv`. Returns the paths written, the clips in order and the csv last.
    `on_progress(done, total)` after each clip. On cancel or failure everything this run wrote,
    the folder included, is removed again and the error is raised. `find`: see `read_source`."""
    folder = unique_folder(parent, folder_name)
    written, rows = [], []
    try:
        on_progress(0, len(clips))
        for done, clip in enumerate(clips):
            if cancelled():
                raise media.MediaError('cancelled')
            name = folder_clip_name(clip, fmt)
            path = os.path.join(folder, name)
            read_source(source, lambda sound: media.cut_clip(
                sound, ffmpeg, clip.start, clip.duration, path, fmt, cancelled, low_priority), find)
            written.append(path)
            rows.append((name, clip))
            on_progress(done + 1, len(clips))
        csv_path = os.path.join(folder, CSV_NAME)
        written.append(csv_path)
        write_segments_csv(csv_path, rows)
    except BaseException:
        discard(folder, written)
        raise
    return written


def discard(folder, written):
    """Take back a folder an export started: the files it wrote, then the folder (only when it is
    empty then, so nothing the user put there meanwhile is touched)."""
    for path in written:
        _remove(path)
    try:
        os.rmdir(folder)
    except OSError:
        pass
