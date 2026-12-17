#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Commit text as an input method through ibus (issue #49, question 2).

    ibus_commit.py [--delay S] TEXT

Registers a component with one engine at run time (nothing is installed), makes it the global
engine for a moment, commits TEXT when ibus enables it for the focused text field, and puts the
engine back that was there before. No clipboard, no key events, no permission. Needs the IBus
typelib (python3-gobject + ibus) because it is a probe; the protocol is plain D-Bus.
"""
import argparse
import time

import gi
gi.require_version('IBus', '1.0')
from gi.repository import GLib, IBus  # noqa: E402

ENGINE = 'whispernib-dictation'
START = time.monotonic()


def say(*words):
    print(f'{time.monotonic() - START:7.3f}', *words, flush=True)


class DictationEngine(IBus.Engine):
    """Commits the waiting text once, as soon as it has the focus of a text field."""
    __gtype_name__ = 'WhisperNibDictationEngine'
    waiting = None
    done = None

    def _commit(self, why):
        cls = DictationEngine
        if cls.waiting is None:
            return
        text, cls.waiting = cls.waiting, None
        self.commit_text(IBus.Text.new_from_string(text))
        say('committed on', why)
        GLib.timeout_add(50, cls.done)

    def do_enable(self):
        say('engine enabled')
        GLib.timeout_add(30, lambda: self._commit('enable') or False)

    def do_focus_in(self):
        say('engine focus in')
        self._commit('focus in')

    def do_process_key_event(self, _value, _code, _state):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--delay', type=float, default=0)
    parser.add_argument('--linger', type=float, default=0.5,
                        help='stay this long after the old engine is back')
    parser.add_argument('text')
    args = parser.parse_args()
    IBus.init()
    bus = IBus.Bus()
    if not bus.is_connected():
        raise SystemExit('ibus does not run')
    loop = GLib.MainLoop()
    factory = IBus.Factory.new(bus.get_connection())
    factory.add_engine(ENGINE, DictationEngine)
    component = IBus.Component(name='org.freedesktop.IBus.WhisperNib', description='WhisperNib',
                               version='0', license='Apache-2.0', author='', homepage='',
                               command_line='', textdomain='')
    component.add_engine(IBus.EngineDesc(name=ENGINE, longname='WhisperNib dictation',
                                         description='', language='other', license='Apache-2.0',
                                         author='', icon='', layout='default'))
    say('registered:', bus.register_component(component))
    time.sleep(args.delay)
    before = bus.get_global_engine()
    say('engine before:', before.get_name() if before else None)
    DictationEngine.waiting = args.text.replace('\\n', '\n')

    def finish():
        if before:
            bus.set_global_engine(before.get_name())
        GLib.timeout_add(int(args.linger * 1000), leave)
        return False

    def leave():
        after = bus.get_global_engine()
        say('engine after:', after.get_name() if after else None)
        loop.quit()
        return False

    DictationEngine.done = finish
    say('switching')
    # not the blocking call: ibus asks OUR main loop to create the engine before it answers
    bus.set_global_engine_async(ENGINE, -1, None, lambda b, result: say(
        'switched:', b.set_global_engine_async_finish(result)))

    def give_up():
        if DictationEngine.waiting is not None:
            say('nobody took the text')
            finish()
        return False

    GLib.timeout_add(3000, give_up)
    loop.run()
    raise SystemExit(0 if DictationEngine.waiting is None else 1)


if __name__ == '__main__':
    main()
