# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The interface of this package for the rest of the program.

The calls, all from the thread that pastes (typing_worker.py), only while the setting is on:

1. After EVERY paste that went out, a dictation's or a correction's, with exactly what was pasted
   and the window it went to (it returns at once):

       replacer.pasted(text, target)

2. For Shift+Enter, in place of the BackSpace burst, with the target window in front again and the
   user's modifier keys released (`old` is what last_paste.expected_for() says):

       answer = replacer.select(old, target)
       if answer.action == rules.SELECTED:
           put rules.core(new) on the clipboard, wait the usual 0.15 s
           inside last_paste.synthetic(guard): Ctrl+V. The guard refuses unless target is still the
               window in front, no key or click came since select(), and replacer.still_selected()
           if the guard refused or no key was sent:   replacer.cancel(); treat it as rules.PLAIN
           elif replacer.arrived(new, untouched):     put the old clipboard back; replaced (and with
                                                      rules.CARET_BEHIND: say where the caret is)
           else:                                      as rules.NOTIFY
       elif answer.action == rules.BACKSPACE:         what the program does today, with its guards
       elif answer.action == rules.PLAIN:             a plain paste; never a BackSpace
       elif answer.action == rules.NOTIFY:            send no key at all; `new` stays on the
                                                      clipboard; ask the user to check the text

   arrived() waits up to 3 s, so the old clipboard goes back only when the program has read the new
   text (Word took 1.7 s; today's fixed 0.4 s made it paste the OLD clipboard). It has remembered
   `new` as the last paste: do not call pasted() for it again.

3. When the setting is switched off and at exit: replacer.close().

`answer.reason` is one of the words of rules.ACTIONS: it may be shown and logged. Nothing else that
comes from here may, and nothing else does come: all text stays on this package's own thread.
"""
import queue
import sys
import threading

from whisperwriter.accessibility.rules import Answer, Refused

# More than the longest wait of the backend plus one unanswered call.
CALL_S = 5.0


def _default_backend():
    if sys.platform != 'win32':
        raise Refused('not-available')
    from whisperwriter.accessibility.uia import Backend
    return Backend()


class _Go:
    """Whether select() may still change something: asked by the backend before it does, and shut by
    the caller when the time is up. Exactly one of the two comes first."""

    def __init__(self):
        self._lock, self._state = threading.Lock(), None

    def __call__(self):
        with self._lock:
            self._state = self._state or 'begun'
            return self._state == 'begun'

    def shut(self):
        """True: nothing was changed, and nothing will be."""
        with self._lock:
            self._state = self._state or 'shut'
            return self._state == 'shut'


class Replacer:
    """See the module. `backend`: makes the backend, on the thread that uses it."""

    def __init__(self, backend=_default_backend, call_s=CALL_S):
        self._make, self._call_s = backend, call_s
        self._backend = None
        self._jobs = queue.SimpleQueue()
        self._thread = None
        self._closed = False
        self._start = threading.Lock()

    # -- the thread ------------------------------------------------------------------------------

    def _submit(self, work):
        """Run work(backend) on the thread; (event, box), box = ['ok', value] or ['refused', reason]."""
        done, box = threading.Event(), []
        with self._start:
            if self._closed:
                box[:] = ['refused', 'not-available']
                done.set()
                return done, box
            self._jobs.put((work, done, box))
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name='accessibility')
                self._thread.start()
        return done, box

    def _run(self):
        while True:
            job = self._jobs.get()
            if job is None:
                self._backend = None        # on the thread that made it
                return
            work, done, box = job
            try:
                if self._backend is None:
                    try:
                        self._backend = self._make()
                    except Exception:
                        raise Refused('not-available') from None
                box[:] = ['ok', work(self._backend)]
            except Refused as error:
                box[:] = ['refused', error.reason]
            except Exception:               # COM: the message may carry the other program's text
                box[:] = ['refused', 'no-answer']
            finally:
                del work, job
                done.set()

    def _ask(self, work, fallback):
        """work(backend)'s value; `fallback` when it was refused or took too long."""
        done, box = self._submit(work)
        return box[1] if done.wait(self._call_s) and box[0] == 'ok' else fallback

    # -- the interface ---------------------------------------------------------------------------

    def starts(self):
        """Does the backend come up on this computer? For the selftest; reads nothing."""
        return bool(self._ask(lambda backend: True, False))

    def pasted(self, text, window):
        """`text` was pasted into `window`. Returns at once."""
        self._submit(lambda backend: backend.remember(text, window))

    def forget(self):
        """The last paste is not one of ours any more. Returns at once."""
        self._submit(lambda backend: backend.forget())

    def select(self, old, window):
        """Select the last paste, if it is `old`; an Answer."""
        go = _Go()
        done, box = self._submit(lambda backend: backend.select(old, window, go))
        if not done.wait(self._call_s):
            return Answer('too-slow' if go.shut() else 'unknown-state')
        return Answer('selected' if box[0] == 'ok' else box[1])

    def still_selected(self):
        return bool(self._ask(lambda backend: backend.still_selected(), False))

    def arrived(self, new, untouched=lambda: True):
        """`new` was pasted over the selection; waits for it. False: it was not seen. True: it is
        there and the caret is back. rules.CARET_BEHIND: it is there, and the caret behind it.
        untouched(), asked on this package's thread: no key or click of the user came since select()."""
        return self._ask(lambda backend: backend.arrived(new, untouched), False)

    def cancel(self):
        """Nothing was pasted over the selection: undo it."""
        self._ask(lambda backend: backend.cancel(), None)

    def close(self):
        """End the thread; everything after it is refused. Does not wait."""
        with self._start:
            if not self._closed:
                self._closed = True
                self._jobs.put(None)
