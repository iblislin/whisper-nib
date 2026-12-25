# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Why a transcript failed, as its `error` in the store says it, and whether it can go on (#271).

`error` has one of three forms:

    engine_lost                 the engine ended in a sentence, and once more after its restart
    source_changed              the file was another one when its turn to go on came
    <code> or <code>: <detail>  the sound could not be read or recorded: media.MediaError
                                (`no_audio`, `decode_failed`, `no_ffmpeg`), recording_files
                                (`bad_file`, ...), live_session (`capture_failed`, ...)
    <ExceptionName>: <message>  anything else. Up to 0.3.6 also a lost engine: it is known by its message

A code is lower case and an exception's name is not, so they cannot be taken for each other.

No Qt here. The words for the user are in ui/failure_words.py.
"""
import os
import re
import traceback

from whisperwriter.transcripts import store as transcript_store

ENGINE_LOST = 'engine_lost'
SOURCE_CHANGED = 'source_changed'       # while it waited to go on (#359); it is interrupted, not failed

# whispercpp_backend's messages of a lost engine, which were stored as they are.
_LOST_BEFORE = re.compile(r'WhisperCppError: whisper-server '
                          r'(?:failed again after a restart|died and could not be restarted)')
# Errors that the same sentence brings again at once: a request that the server refuses, and a
# fault of the program. Not in it: what the state of the computer can cause (memory, the GPU, a
# server that failed at a request).
_COMES_AGAIN = re.compile(r'(?:WhisperCppError: whisper-server answered HTTP 4'
                          r'|(?:TypeError|ValueError|KeyError|IndexError|AttributeError|NameError'
                          r'|AssertionError|ImportError|ModuleNotFoundError|NotImplementedError)\b)')


class Stored(str):
    """The stored text of a job's failure, carrying the traceback of its exception to the error list
    (error_log.report_transcript). It is stored and compared as the text. The traceback goes as
    text: the exception would keep the frames, and with them the job's mapped temporary file."""

    trace = ''

    def __new__(cls, text, exc=None):       # a copy is made without `exc`
        stored = super().__new__(cls, text)
        if exc is not None:
            stored.trace = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        return stored


def error_of(exc):
    """What the store keeps of an exception that ended a job."""
    from whisperwriter.whispercpp_backend import ServerLost
    if isinstance(exc, ServerLost):
        return Stored(ENGINE_LOST, exc)
    return Stored(f'{type(exc).__name__}: {exc}', exc)


def detail(exc):
    """An exception and its causes for the log: kinds and places. Not the messages, which can hold
    a path or recognised text."""
    parts, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        frames = traceback.extract_tb(exc.__traceback__)
        place = f' at {os.path.basename(frames[-1].filename)}:{frames[-1].lineno}' if frames else ''
        parts.append(f'{type(exc).__name__}{place}')
        exc = exc.__cause__ or exc.__context__
    return ' from '.join(parts)


def is_engine_lost(error):
    """Also for a transcript that failed before the code existed."""
    return bool(error) and (error == ENGINE_LOST or _LOST_BEFORE.match(error) is not None)


def code_of(error):
    """The code of a stored error, None for the text of an exception or for none."""
    if is_engine_lost(error):
        return ENGINE_LOST
    match = re.match(r'([a-z][a-z0-9_]*)(?::|$)', error or '')
    return match.group(1) if match else None


def _may_go_on(error):
    if is_engine_lost(error):
        return True
    return bool(error) and error[0].isupper() and not _COMES_AGAIN.match(error)


def can_continue(store, transcript):
    """Whether `queue.resume` takes this transcript; the page offers 「繼續」 for exactly these.

    One that was interrupted, or that failed before its end for a reason that can pass. A recording
    needs its sound, and a file the source that its text is from: with another one of that name, the text
    of two recordings would be joined (#359). `source_state` compares size and time, which cost
    one look at the disk. The length needs FFmpeg, and adds nothing when both are the same. A file whose
    time alone changed (copied to another disk) the user can choose again: `store.relocate` compares size
    and length."""
    recording = transcript.kind == transcript_store.KIND_RECORDING
    failed = transcript.status == transcript_store.FAILED
    if not failed and transcript.status != transcript_store.INTERRUPTED:
        return False
    if failed:
        length = transcript.duration_s
        complete = length is not None and transcript.processed_s >= length and not transcript.pending
        if complete or not _may_go_on(transcript.error):
            return False
    if recording:
        return store.find_sound(transcript) is not None     # under either name: see there
    return store.source_state(transcript) == 'ok'
