# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Why a transcript failed, in the user's language (#271): the words for the `error` that the store keeps
(transcripts.failure says which forms it has), and what the user can do when there is something.

What happens to dictations too is said in the same words, those of error_log. The stored text is never
shown as the reason: `detail` gives it to the page, which has it as a tooltip, for a bug report.
"""
import sys
from typing import NamedTuple

from whispernib import error_log
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.transcripts import failure

CONTEXT = 'transcripts'

NO_FFMPEG_LINUX = QT_TRANSLATE_NOOP(
    'transcripts', 'Reading recordings needs FFmpeg. Install the ffmpeg package of your '
                   'distribution, then restart the program.')
NO_FFMPEG_WINDOWS = QT_TRANSLATE_NOOP(
    'transcripts', 'Reading recordings needs FFmpeg, which the installer includes. Reinstall '
                   'the program to restore it.')

GENERAL = QT_TRANSLATE_NOOP('transcripts', 'An unexpected error stopped the transcription.')
MEMORY = QT_TRANSLATE_NOOP(
    'transcripts', 'The computer ran out of memory. Close other programs and try again.')
NOT_WRITTEN = QT_TRANSLATE_NOOP(
    'transcripts', 'A temporary file could not be written. Check that the disk has room.')
WHAT_AND_ADVICE = QT_TRANSLATE_NOOP('transcripts', '{what}. {advice}.')
DETAIL_HINT = QT_TRANSLATE_NOOP(
    'transcripts', 'Rest the mouse here to see the details; add them when you report a problem.')
# a failed transcript is also in the diagnostics page's list, an interrupted one is not
FAILED_DETAIL_HINT = QT_TRANSLATE_NOOP(
    'transcripts', 'Rest the mouse here to see the details. To report a problem, copy them from '
    'the Diagnostics page, under Recent errors.')

# code: sentence. tests/test_failure_words.py finds the codes in src/ and wants each of them here.
SENTENCES = {
    failure.ENGINE_LOST: QT_TRANSLATE_NOOP(
        'transcripts', 'The speech engine ended, and starting it again did not help. The computer may '
        'have run out of memory.'),
    failure.SOURCE_CHANGED: QT_TRANSLATE_NOOP(
        'transcripts', 'The file changed while it waited, so its text was not added to this one.'),
    # the sound of a file
    'no_audio': QT_TRANSLATE_NOOP('transcripts', 'There is no sound in it, so there is nothing to transcribe.'),
    'decode_failed': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound of this file could not be read. The file may be damaged, or of a kind '
        'that is not supported. Convert it to MP3 or WAV and add it again.'),
    'no_ffmpeg': NO_FFMPEG_LINUX,       # on Windows another one: no_ffmpeg_text
    # the sound file of a recording
    'bad_file': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound file of this recording is damaged and cannot be read.'),
    'io': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound file of this recording could not be read or written. Check that the '
        'disk is connected and has room.'),
    'disk_full': QT_TRANSLATE_NOOP(
        'transcripts', 'The disk is full, so nothing was recorded. Free some space and record again.'),
    'file_full': QT_TRANSLATE_NOOP(
        'transcripts', 'The disk does not take a file of this size, so nothing was recorded. Use '
        'another disk.'),
    # a recording that ended before it had any sound
    'limit': QT_TRANSLATE_NOOP(
        'transcripts', 'The longest time for a recording was over before there was any sound.'),
    'capture_failed': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound of the program could not be recorded. Check that it is open and plays '
        'sound, then record again.'),
    # (Windows; ui/capture_block.py says these three before a recording too)
    'capture_unsupported': QT_TRANSLATE_NOOP(
        'transcripts', 'This version of Windows cannot record a single program. Install the updates of Windows, '
        'then try again.'),
    'capture_service': QT_TRANSLATE_NOOP(
        'transcripts', 'The "Windows Audio" service is not running. Restart the computer, then try again.'),
    'capture_blocked': QT_TRANSLATE_NOOP(
        'transcripts', 'app-audio-helper.exe, which does the recording, is missing or was stopped. Check your '
        'virus scanner, or install the program again.'),
    'format': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound of the program has a format that cannot be recorded.'),
    'target_exited': QT_TRANSLATE_NOOP(
        'transcripts', 'The program was closed before it played any sound.'),
    'violation': QT_TRANSLATE_NOOP(
        'transcripts', 'The sound did not come from the program that you chose, so the recording was '
        'stopped at once and nothing was kept.'),
}


# Why a recording with sound in it ended although nobody stopped it (live_session.STOP_*): what happened,
# and what the user can do when there is something.
_CAPTURE_ENDED = (
    QT_TRANSLATE_NOOP('transcripts', 'The sound of the program no longer arrives, so the recording has stopped'),
    QT_TRANSLATE_NOOP('transcripts', 'To go on, start a new recording.'))
ENDED = {
    'target_exited': (
        QT_TRANSLATE_NOOP('transcripts', 'The recorded program was closed, so the recording has stopped'), None),
    'limit': (
        QT_TRANSLATE_NOOP('transcripts', 'The longest time is over, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'You can set a longer time in the settings, under Misc.')),
    'disk_full': (
        QT_TRANSLATE_NOOP('transcripts', 'The disk is nearly full, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'Free some space before you record again.')),
    'file_full': (
        QT_TRANSLATE_NOOP('transcripts', 'The disk takes no larger file, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'To go on, start a new recording.')),
    'io': (
        QT_TRANSLATE_NOOP('transcripts', 'The disk could not be written, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'Check that the disk is connected and has room.')),
    'capture_failed': _CAPTURE_ENDED,
    'format': _CAPTURE_ENDED,
    'capture_unsupported': (
        QT_TRANSLATE_NOOP('transcripts', 'Windows no longer lets the program record, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'Restart the computer before you record again.')),
    'capture_service': (
        QT_TRANSLATE_NOOP('transcripts', 'The "Windows Audio" service has stopped, and the recording with it'),
        QT_TRANSLATE_NOOP('transcripts', 'Restart the computer before you record again.')),
    'capture_blocked': (
        QT_TRANSLATE_NOOP('transcripts', 'app-audio-helper.exe was stopped, and the recording with it'),
        QT_TRANSLATE_NOOP('transcripts', 'Check whether your virus scanner stops it.')),
    'violation': (
        QT_TRANSLATE_NOOP(
            'transcripts', 'Sound came from a program that you did not choose, so the recording has stopped'),
        QT_TRANSLATE_NOOP('transcripts', 'That sound was not kept.')),
}
KEPT = QT_TRANSLATE_NOOP('transcripts', 'What was recorded is kept and made into a transcript.')
KEPT_WAITS = QT_TRANSLATE_NOOP(
    'transcripts', 'What was recorded is kept. For its transcript, press Resume at the end of its row in the list.')
NOTHING_RECORDED = QT_TRANSLATE_NOOP('transcripts', 'No sound was recorded')


class Ended(NamedTuple):
    header: str
    text: str
    wrong: bool         # something went wrong, so it is said in orange


def ended_words(reason, status):
    """The Ended of a recording that has ended for `reason`; `status` is that of its transcript now.
    None for an end that the user asked for."""
    if reason not in ENDED:
        return None
    if status == 'failed':          # it had no sound
        return Ended(translate(CONTEXT, NOTHING_RECORDED), failure_text(reason), True)
    header, advice = ENDED[reason]
    kept = translate(CONTEXT, KEPT_WAITS if status == 'interrupted' else KEPT)
    return Ended(translate(CONTEXT, header),
                 '\n'.join([kept] + ([translate(CONTEXT, advice)] if advice else [])),
                 reason not in ('target_exited', 'limit'))


def recording_end(store, tid, reason):
    """ended_words for the transcript `tid` of the store; None also when it was deleted meanwhile."""
    try:
        return ended_words(reason, store.head(tid).status)
    except (KeyError, OSError, ValueError):
        return None


def no_ffmpeg_text():
    return translate(CONTEXT, NO_FFMPEG_WINDOWS if sys.platform == 'win32' else NO_FFMPEG_LINUX)


def failure_text(error):
    """What the user is told about the stored `error` of a transcript. Whatever it is: a sentence, never
    the stored text."""
    code = failure.code_of(error)
    if code == 'no_ffmpeg':
        return no_ffmpeg_text()
    if code == 'decode_failed' and error.startswith(f'{code}: no output was written'):
        return translate(CONTEXT, NOT_WRITTEN)
    if code in SENTENCES:
        return translate(CONTEXT, SENTENCES[code])
    if error and error.startswith('MemoryError'):
        return translate(CONTEXT, MEMORY)
    category, known = error_log.classify(RuntimeError(error or ''))
    if category == error_log.GPU:
        return translate(CONTEXT, WHAT_AND_ADVICE).format(what=error_log.code_summary(known),
                                                          advice=error_log.code_advice(known))
    return translate(CONTEXT, GENERAL)


def detail(error):
    """The stored text when it says more than the sentence, '' otherwise."""
    return '' if not error or error in SENTENCES else error
