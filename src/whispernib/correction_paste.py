# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How the correction popup's text reaches the target window: replace in place, or paste.

Kept out of main.py so it can be tested with a stub InputSimulator; main.py only supplies
the real simulator and the `announce` callback that shows the user what happened.
"""
import functools

from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.input_simulation import (EXACT_CARET_BEHIND, EXACT_DONE, EXACT_UNKNOWN,
                                            INTERRUPTED, NO_WINDOW, PasteOvertaken, ReplaceRequest)
from whispernib.last_paste import NOT_SUPPORTED, SESSION_MISMATCH, TEXT_MISMATCH
from whispernib.notice import PRESS_CTRL_V, Notice

PART_MISSING = QT_TRANSLATE_NOOP(
    'correction_paste', 'a part of this continuous recording is missing; the rest was pasted')
UNSUPPORTED = QT_TRANSLATE_NOOP(
    'correction_paste', 'replace is not supported here; delete the old text by hand')
OTHER_RECORDING = QT_TRANSLATE_NOOP(
    'correction_paste', 'not replaced: the last paste is not this recording with all its parts; delete the '
                        'old text by hand')
UNCERTAIN = QT_TRANSLATE_NOOP(
    'correction_paste', 'check the text: nobody can tell whether it was replaced. The corrected text is on '
                        'the clipboard')
REPLACED = QT_TRANSLATE_NOOP('correction_paste', 'replaced {count} chars')
CARET_BEHIND = QT_TRANSLATE_NOOP(
    'correction_paste', 'replaced {count} chars; the cursor is now behind the corrected text')
NOTHING_PASTED = QT_TRANSLATE_NOOP('correction_paste', 'nothing was pasted (the paste keystroke failed)')
OVERTAKEN = QT_TRANSLATE_NOOP(
    'correction_paste', 'deleted {count} chars but the paste failed; something else is on the clipboard, the '
                        'corrected text is in the correction window')
DELETED_TEXT_GONE = QT_TRANSLATE_NOOP(
    'correction_paste', 'deleted {count} chars but the paste failed; the corrected text is in the correction '
                        'window')
STOPPED = QT_TRANSLATE_NOOP(
    'correction_paste', 'stopped while the old text was being deleted; look how much of it is left. The '
                        'corrected text is on the clipboard, press Ctrl+V')
DELETED = QT_TRANSLATE_NOOP(
    'correction_paste', 'deleted {count} chars but the paste failed; the corrected text is on the clipboard, '
                        'press Ctrl+V')
PLAIN = QT_TRANSLATE_NOOP('correction_paste', 'plain paste (reason: {reason})')

_IN_THE_WINDOW = QT_TRANSLATE_NOOP(
    'correction_paste', 'the paste failed; the corrected text is in the correction window')
# Everything `announce` says, and the short sentence that stands beside the recording label during a take
# (#434): it still says what to do. None: the message is short enough in every language
# (tests/test_message_label.py measures all of them).
MESSAGES = {
    PART_MISSING: None,
    UNSUPPORTED: None,
    OTHER_RECORDING: QT_TRANSLATE_NOOP('correction_paste', 'not replaced; delete the old text by hand'),
    UNCERTAIN: QT_TRANSLATE_NOOP('correction_paste', 'check the text; the corrected one is on the clipboard'),
    REPLACED: None,
    CARET_BEHIND: None,
    NOTHING_PASTED: None,
    OVERTAKEN: _IN_THE_WINDOW,
    DELETED_TEXT_GONE: _IN_THE_WINDOW,
    STOPPED: QT_TRANSLATE_NOOP('correction_paste', 'stopped while deleting; check the text, then press Ctrl+V'),
    DELETED: PRESS_CTRL_V,
    PLAIN: QT_TRANSLATE_NOOP('correction_paste', 'not replaced, only pasted'),
}


def notice(source, **values):
    """The Notice of a message of MESSAGES, in the interface language."""
    short = MESSAGES[source]
    return Notice(translate('correction_paste', source).format(**values),
                  short and translate('correction_paste', short).format(**values))


class ReplaceRefused(Exception):
    """Shift+Enter did not replace the last paste: the corrected text went in as a plain paste.

    Never raised. It is what `report` hands to error_log, which records it as a paste event
    (the diagnostics page's 「最近的錯誤」); the message is the true reason, in English.
    """

    replace_refused = True


def paste_correction(simulator, text, target, submission, add_trailing_space, announce,
                     report=None):
    """
    Insert corrected `text` into window `target`, or into the one that its entry was dictated in (_window_for,
    #289). When that one is closed, does not come to the front, or is not known, nothing is pasted.

    submission: the popup's Submission, or None. One of a whole continuous recording (#321, its
        `session_id` is set) has its spaces already, those of its segments, and may replace the last
        paste only when that was this very recording with exactly this text. When a part of it is
        `missing`, the user is told.
    announce(kind, message): kind is 'replaced', 'plain' or 'failed' (the old text is gone and the new one
        did not arrive; the message says what to do); on any thread. Called only for Shift+Enter, the one
        path that tries to replace, so Enter stays quiet as it always was.
    report(error): called with a ReplaceRefused whenever Shift+Enter fell back to a plain
        paste; main.py hands it to error_log.

    On Windows and X11 this runs on the typing worker, behind the dictations before it. Whether the last paste can be
    replaced is judged here, when the pastes before it are done: a correction of a dictation that was still
    being pasted finds it.

    Plain Enter never replaces. Shift+Enter replaces only if every guard in
    LastPaste.replace_blocker passes, and the same guard runs again right before the first
    BackSpace; whichever guard fails is named in the message.

    With the exact replacement on (#85) the text is looked for in its field first; the BackSpaces are
    what is left when nothing is known about it.

    PasteNotSent and TargetWindowGone go on to the caller, which tells the user as it does for a dictation; the
    text is on the clipboard then. An error whose message was announced here is marked `told`: only here are
    both known, why it failed and that the old text is gone, so the label needs no second message (#434).
    """
    session = None if submission is None else submission.session_id
    space = ' ' if add_trailing_space and session is None else ''
    text += space
    target, own = _window_for(simulator, text, submission, target)
    # (not through target_window_id: that is the window of a dictation that may be under way)
    typewrite = functools.partial(simulator.typewrite, target=target, **({} if own is None else {'only_there': own}))

    last = simulator.last_paste

    def remember_correction(result):
        # Whatever the popup pasted is now on screen as the correction of this entry, so a
        # second Shift+Enter on the same entry must delete THAT, not the original dictation.
        if submission is not None and result is not None and getattr(result, 'pasted', False):
            last.mark_correction_of(submission.original, session, submission.segments)

    def refused(reason, message):
        announce('plain', message)
        if report is not None:
            report(ReplaceRefused(reason))

    def failed(count, error):
        error.told = True
        announce('failed', _deleted_only(count, error))

    if submission is None or not submission.verified:
        remember_correction(typewrite(text))
        if submission is not None and submission.missing:
            announce('plain', notice(PART_MISSING))
        return

    expected = last.expected_for(submission.original, submission.original + space)

    def guard():
        return last.replace_blocker(expected, target, submission.row, session)

    # #85, off by default: find the pasted text again and replace it where it is. That may also be done
    # when a BackSpace may not (the user typed on, or moved the caret).
    exact = (simulator.exact_replace_on() is True
             and last.exact_blocker(expected, target, submission.row, session) is None)
    blocker = guard()
    if blocker is not None and not exact:
        remember_correction(typewrite(text))
        if blocker.startswith(NOT_SUPPORTED):
            refused(blocker, notice(UNSUPPORTED))
        elif session is not None and blocker.startswith((SESSION_MISMATCH, TEXT_MISMATCH)):
            refused(blocker, notice(OTHER_RECORDING))
        else:
            refused(blocker, notice(PLAIN, reason=blocker))
        return

    # Either guard has just proved last.text == expected, so this is the pasted length. The BackSpace
    # guard is asked again before the first one, so a caret that moved gets none.
    try:
        result = typewrite(
            text, replace=ReplaceRequest(len(expected), guard, expected if exact else None))
    except Exception as error:
        # (#352) The caller tells of the failure; only here is it known that the old text is gone.
        if getattr(error, 'replaced', 0):
            failed(error.replaced, error)
        raise
    remember_correction(result)
    if result.exact == EXACT_UNKNOWN:
        refused(result.note, notice(UNCERTAIN))
        return
    if result.exact == EXACT_DONE:
        announce('replaced', notice(REPLACED, count=result.replaced))
        return
    if result.exact == EXACT_CARET_BEHIND:
        announce('replaced', notice(CARET_BEHIND, count=result.replaced))
        return
    # The fixed wording is translated; a guard's reason (last_paste.py) is a diagnostic and
    # stays as it is.
    if result.replaced and result.pasted:
        def ended(error):
            if error is None:
                announce('replaced', notice(REPLACED, count=result.replaced))
            else:
                failed(result.replaced, error)
        if result.ending is None:
            ended(None)
        else:
            result.ending.then(ended)       # (perhaps later, on another thread)
    elif result.pasted:
        reason = result.note or 'replace was not attempted'
        refused(reason, notice(PLAIN, reason=result.note or translate('correction_paste',
                                                                      'replace was not attempted')))
    else:
        announce('failed', notice(NOTHING_PASTED))


def _window_for(simulator, text, submission, target):
    """(the window this correction goes into, its EntryWindow or None) (#289).

    `target` is what the correction window was opened for: the window in front, which the user means for the
    entry on top. An older entry stands in another window, and to an `unrelated` one `target` was not meant for:
    their text goes into the window that the entry was dictated in."""
    if submission is None or submission.wav is None or not text.strip():     # (blank: typewrite() skips it)
        return target, None
    windows = simulator.entry_windows
    own = windows.get(submission.wav)
    if own is None:                     # from before the start of the program
        return NO_WINDOW, None
    named = own.identity is not None
    on_top = submission.on_top if submission.on_top is not None else windows.is_on_top(submission.wav)
    if on_top and not submission.unrelated and (not named or own.window != target):
        return target, None
    if named:
        return own.window, own
    # The desktop did not name it. The newest text went into whatever was in front, and so does its correction.
    return (target if windows.is_newest(submission.wav) else NO_WINDOW), None


def _deleted_only(count, error):
    if isinstance(error, PasteOvertaken):       # (#301)
        return notice(OVERTAKEN, count=count)
    if getattr(error, 'text_gone', False):
        return notice(DELETED_TEXT_GONE, count=count)
    if getattr(error, 'paste_blocked', None) == INTERRUPTED:
        # (#353) no number: the user's own key may have deleted or brought back some, Ctrl+Z for example
        return notice(STOPPED)
    return notice(DELETED, count=count)
