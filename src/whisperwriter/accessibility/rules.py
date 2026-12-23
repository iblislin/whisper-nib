# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What may be replaced, and what to do when it may not.

One-sided like last_paste.py: a wrong "no" costs a plain paste, a wrong "yes" the user's text.
"""
import time
from dataclasses import dataclass

# What the caller does next (Answer.action)
SELECTED = 'selected'       # the old text is selected: paste the new one over it, then arrived()
BACKSPACE = 'backspace'     # we know nothing: today's BackSpace, with its own checks
PLAIN = 'plain'             # we know that a BackSpace count would be wrong: paste, replace nothing
NOTIFY = 'notify'           # we do not know what is on the screen: send nothing more, tell the user

# What arrived() says when the new text is there and the caret is not back where the user had it. True
# like the plain True: the text is right.
CARET_BEHIND = 'caret-behind'

# Every reason there is, and what it means for the caller. A reason is shown and logged by others,
# so it is one of these words and never a text.
ACTIONS = {
    'selected': SELECTED,
    # nothing is known about the text
    'not-available': BACKSPACE,         # no backend on this system, or it did not start
    'not-remembered': BACKSPACE,        # this text was not the last paste we were told about
    'empty': BACKSPACE,
    'several-lines': BACKSPACE,         # programs disagree about what a line break is
    'no-focus': BACKSPACE,
    'no-answer': BACKSPACE,             # the program gave an error
    'too-slow': BACKSPACE,              # no answer in time, and nothing was selected
    'password': BACKSPACE,
    'unknown-field': BACKSPACE,         # it does not say whether it is a password field
    'program-not-listed': BACKSPACE,
    'not-editable': BACKSPACE,
    'no-text-pattern': BACKSPACE,
    # the text is known not to be there as it was pasted
    'not-in-front-of-caret': PLAIN,     # right after the paste: the program made something else of it
    'changed': PLAIN,
    'more-than-one': PLAIN,
    'another-field': PLAIN,
    'another-window': PLAIN,
    'selection-failed': PLAIN,
    # selecting had begun when the time was up
    'unknown-state': NOTIFY,
}


class Refused(Exception):
    """The text may not be replaced. `reason` is a key of ACTIONS, never any text."""

    def __init__(self, reason):
        if reason not in ACTIONS:
            raise ValueError('not a reason')        # without quoting what it was given
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Answer:
    reason: str

    @property
    def action(self):
        return ACTIONS[self.reason]


def core(text):
    """The part of a pasted text that is looked for and replaced: without the spaces around it.

    The space the program adds behind a dictation comes back as a no-break space from a web page,
    and Word may drop it. It stays where it is; what is pasted over the selection has none."""
    return text.replace('\u00a0', ' ').strip()


def wanted(text):
    """core(text), or Refused if it cannot be looked for."""
    part = core(text)
    if not part:
        raise Refused('empty')
    if '\n' in part or '\r' in part:
        raise Refused('several-lines')
    return part


def settled(answer, seconds, poll=0.01):
    """Ask answer() until it says something true, at most `seconds`; its last word."""
    end = time.monotonic() + seconds
    while True:
        value = answer()
        if value or time.monotonic() >= end:
            return value
        time.sleep(poll)
