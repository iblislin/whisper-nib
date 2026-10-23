"""
How the correction popup's text reaches the target window: replace in place, or paste.

Kept out of main.py so it can be tested with a stub InputSimulator; main.py only supplies
the real simulator and the `announce` callback that shows the user what happened.
"""
from input_simulation import ReplaceRequest


def paste_correction(simulator, text, target, submission, add_trailing_space, announce):
    """
    Insert corrected `text` into window `target`.

    submission: the popup's Submission (verified / row / original), or None.
    announce(kind, message): kind is 'replaced' or 'plain'. Called only for Shift+Enter,
        the one path that tries to replace, so Enter stays quiet as it always was.

    Plain Enter never replaces. Shift+Enter replaces only if every guard in
    LastPaste.replace_blocker passes, and the same guard runs again right before the first
    BackSpace; whichever guard fails is named in the message.
    """
    if add_trailing_space:
        text += ' '
    simulator.target_window_id = target

    if submission is None or not submission.verified:
        simulator.typewrite(text)
        return

    last = simulator.last_paste
    expected = submission.original + (' ' if add_trailing_space else '')

    def guard():
        return last.replace_blocker(expected, target, submission.row)

    blocker = guard()
    if blocker is not None:
        simulator.typewrite(text)
        announce('plain', f'plain paste (reason: {blocker})')
        return

    # The guard has just proved last.text == expected, so this is the pasted length.
    result = simulator.typewrite(text, replace=ReplaceRequest(len(expected), guard))
    if result.replaced and result.pasted:
        announce('replaced', f'replaced {result.replaced} chars')
    elif result.replaced:
        # The BackSpaces went out and the paste did not: say so rather than claim success.
        announce('plain', f'deleted {result.replaced} chars but the paste failed; the corrected '
                          'text is on the clipboard, press Ctrl+V')
    elif result.pasted:
        announce('plain', f'plain paste (reason: {result.note or "replace was not attempted"})')
    else:
        announce('plain', 'nothing was pasted (the paste keystroke failed)')
