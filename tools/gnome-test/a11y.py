#!/usr/bin/python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Read and press what is on the screen of the container's GNOME through accessibility (AT-SPI), as a
screen reader would (#49, tools/gnome-test). Used for the desktop's 「Remote Desktop」 dialog and
for the program's settings window, which have no other way in without a person.

    a11y.py tree [APP]                    the accessible tree of every application (or of APP)
    a11y.py wait APP ROLE NAME [SECONDS]  until an element is there; exit 1 when it is not
    a11y.py press APP ROLE NAME           its first action (a button's click, a switch's toggle)
    a11y.py state APP ROLE NAME           its states (checked, sensitive, showing, ...)
    a11y.py text APP ROLE NAME            its name and text

APP is an application name as AT-SPI lists it (`xdg-desktop-portal-gnome`, `python3.14`), ROLE a
role name (`button`, `switch`, `check box`, `label`, `dialog`), NAME the element's
accessible name, matched exactly, or a substring when it starts with `~`.
Run with the system Python (python3-gobject), in the session's environment (session.sh env).
"""
import sys
import time

import gi
gi.require_version('Atspi', '2.0')
from gi.repository import Atspi  # noqa: E402


def applications(name=None):
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is not None and (name is None or app.get_name() == name):
            yield app


def walk(node, depth=0):
    yield node, depth
    try:
        count = node.get_child_count()
    except Exception:
        return
    for i in range(count):
        try:
            child = node.get_child_at_index(i)
        except Exception:
            continue
        if child is not None:
            yield from walk(child, depth + 1)


def matches(node, role, name):
    try:
        if node.get_role_name() != role:
            return False
        own = node.get_name() or ''
    except Exception:
        return False
    return name[1:] in own if name.startswith('~') else own == name


def find_all(app, role, name):
    for top in applications(app):
        for node, _depth in walk(top):
            if matches(node, role, name):
                yield node


def find(app, role, name):
    return next(find_all(app, role, name), None)


def actionable(app, role, name):
    """The first match that has an action (GTK 4 nests a switch inside a row of the same name)."""
    for node in find_all(app, role, name):
        action = node.get_action_iface()
        if action is not None and action.get_n_actions() > 0:
            return node, action
    return None, None


def states(node):
    state_set = node.get_state_set()
    return sorted(s.value_nick for s in Atspi.StateType.__enum_values__.values()
                  if state_set.contains(s))


def main(argv):
    command = argv[1] if len(argv) > 1 else ''
    if command == 'tree':
        for top in applications(argv[2] if len(argv) > 2 else None):
            for node, depth in walk(top):
                try:
                    print('  ' * depth + f'[{node.get_role_name()}] {node.get_name()!r}')
                except Exception as error:
                    print('  ' * depth + f'<{error}>')
        return 0
    if command == 'wait':
        deadline = time.monotonic() + (float(argv[5]) if len(argv) > 5 else 10)
        while time.monotonic() < deadline:
            if find(*argv[2:5]) is not None:
                print('found')
                return 0
            time.sleep(0.2)
        print('not found', file=sys.stderr)
        return 1
    if command in ('press', 'state', 'text'):
        node = find(*argv[2:5])
        if node is None:
            print('not found', file=sys.stderr)
            return 1
        if command == 'press':
            node, action = actionable(*argv[2:5])
            if node is None:
                print('no action', file=sys.stderr)
                return 1
            print('action', action.get_action_name(0), action.do_action(0))
        elif command == 'state':
            print(' '.join(states(node)))
        else:
            text = node.get_text_iface()
            content = text.get_text(0, text.get_character_count()) if text else ''
            print(f'{node.get_name()!r} {content!r}')
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv))
