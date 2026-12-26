# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85: src/whisperwriter/accessibility/ with a fake UI Automation tree. What it must never do:
replace text that is not exactly what we pasted, read a password field or a program that is not on
the list, let anything it read out of the package, or load COM where it is not wanted.

The real programs are tried on a Windows test machine with tools/a11y-probe/uia_module.py.

Run:  python -m unittest tests.test_accessibility -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import contextlib
import io
import json
import logging
import subprocess
import threading
import traceback
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
PACKAGE = os.path.join(REPO, 'src', 'whisperwriter', 'accessibility')

from whisperwriter.accessibility import programs, rules, uia, uia_com  # noqa: E402
from whisperwriter.accessibility.replacer import Replacer  # noqa: E402
from whisperwriter.accessibility.rules import ACTIONS, Refused  # noqa: E402

PASTED, FIXED = 'pasted words', 'the corrected words'
SECRET = 'SECRET-typed-by-the-user'
WINDOW, OTHER_WINDOW = 100, 200
REAL_SELECT_S = uia.SELECT_S            # the tests make it short


class ComError(Exception):
    """As comtypes' COMError: its message is the other program's."""


class Range:
    """A text range over the text its pattern had when it was given out; Select acts on the field."""

    def __init__(self, field, text, start, end):
        self.field, self.text, self.ends = field, text, [start, end]

    def Clone(self):
        return Range(self.field, self.text, *self.ends)

    def CompareEndpoints(self, mine, other, theirs):
        return self.ends[mine] - other.ends[theirs]

    def MoveEndpointByUnit(self, end, unit, count):
        self.ends[end] = min(max(0, self.ends[end] + count), len(self.text))

    def MoveEndpointByRange(self, end, other, theirs):
        self.ends[end] = other.ends[theirs]
        self.ends[1 - end] = (max if end == 0 else min)(self.ends)

    def Move(self, unit, count):
        at = min(max(0, self.ends[0] + count), len(self.text))
        self.ends = [at, min(at + 1, len(self.text))]       # as some programs do: a character

    def GetText(self, most):
        self.field.reads += 1
        text = self.text[slice(*self.ends)]
        return text if most < 0 else text[:most]

    def FindText(self, text, backward, ignore_case):
        self.field.reads += 1
        at = (self.text.rfind if backward else self.text.find)(text)
        return Range(self.field, self.text, at, at + len(text)) if at >= 0 else None

    def Select(self):
        if self.field.takes_selections:
            self.field.selected = tuple(self.ends)


class Field:
    """A text field, and the element and the value pattern of it."""

    def __init__(self, text='', pid=1, **values):
        self.text, self.selected = text, (len(text), len(text))
        self.takes_selections, self.reads, self.patterns = True, 0, 0
        self.CurrentIsPassword, self.CurrentProcessId = 0, pid
        self.CurrentControlType, self.CurrentClassName = uia.EDIT, 'Edit'
        self.CurrentIsReadOnly = 0
        for name, value in values.items():
            setattr(self, name, value)

    def pattern(self):
        self.patterns += 1
        text, selected = self.text, self.selected
        return SimpleNamespace(
            DocumentRange=Range(self, text, 0, len(text)),
            GetSelection=lambda: SimpleNamespace(
                Length=1, GetElement=lambda n: Range(self, text, *selected)))

    # the user, and the paste
    def put(self, text):
        start, end = self.selected
        self.text = self.text[:start] + text + self.text[end:]
        self.selected = (start + len(text),) * 2

    def caret(self, at):
        self.selected = (at, at)

    def shown(self):
        """The text with a | where the caret is (or [ ] around what is selected)."""
        start, end = self.selected
        if start == end:
            return self.text[:start] + '|' + self.text[start:]
        return f'{self.text[:start]}[{self.text[start:end]}]{self.text[end:]}'


class System:
    """What uia.System does, for one focused field."""

    def __init__(self, field, program='notepad.exe'):
        self.field, self.name, self.windows = field, program, {WINDOW: 1, OTHER_WINDOW: 2}

    def focused(self):
        return self.field

    def same(self, one, other):
        return one is other

    def text_pattern(self, element):
        return element.pattern()

    def value_pattern(self, element):
        return element

    def window_process(self, window):
        return self.windows.get(window, 0)

    def program(self, pid):
        return self.name


class Quick(unittest.TestCase):
    """No waiting: nothing the fake tree says comes late, unless a test makes it so."""

    def setUp(self):
        for name in ('SEEN_S', 'FOCUS_S', 'SELECT_S'):
            patch = mock.patch.object(uia, name, 0.02)
            patch.start()
            self.addCleanup(patch.stop)

    def refused(self, reason, function, *args):
        with self.assertRaises(Refused) as caught:
            function(*args)
        self.assertEqual(caught.exception.reason, reason)

    def pasted(self, before='before ', text=PASTED, **values):
        """(field, system, backend) after `text` was pasted behind `before`."""
        field = Field(before, **values)
        system = System(field)
        backend = uia.Backend(system)
        field.put(text)
        backend.remember(text, WINDOW)
        return field, system, backend


class Rules(Quick):
    def test_every_reason_has_an_action_and_no_other_word_gets_out(self):
        self.assertEqual(set(ACTIONS.values()),
                         {rules.SELECTED, rules.BACKSPACE, rules.PLAIN, rules.NOTIFY})
        with self.assertRaises(ValueError) as caught:
            Refused(SECRET)
        self.assertNotIn(SECRET, repr(caught.exception))

    def test_a_backspace_only_where_nothing_is_known(self):
        # what says "the text is not as it was pasted" must never lead to counting characters
        for reason in ('changed', 'more-than-one', 'another-field', 'another-window',
                       'not-in-front-of-caret', 'selection-failed', 'unknown-state'):
            self.assertNotEqual(ACTIONS[reason], rules.BACKSPACE, reason)

    def test_every_reason_the_package_uses_is_in_the_list(self):
        used = set()
        for name in os.listdir(PACKAGE):
            if name.endswith('.py'):
                with open(os.path.join(PACKAGE, name), encoding='utf-8') as f:
                    tree = ast.parse(f.read())
                used |= {node.args[0].value for node in ast.walk(tree)
                         if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'Refused'
                         and isinstance(node.args[0], ast.Constant)}
        self.assertGreater(len(used), 10, 'control: the scan finds the refusals')
        self.assertLessEqual(used, set(ACTIONS))

    def test_what_is_looked_for(self):
        self.assertEqual(rules.wanted(' two words\u00a0'), 'two words')
        self.refused('empty', rules.wanted, ' \u00a0')
        self.refused('several-lines', rules.wanted, 'one\ntwo')

    def test_the_list_of_programs(self):
        self.assertTrue(programs.listed('NOTEPAD.EXE', 'Edit'))
        self.assertFalse(programs.listed('notepad.exe', 'RichEditD2DPT'), 'the new one: not measured')
        self.assertTrue(programs.listed('chrome.exe', 'whatever the page says'))
        for program in ('Code.exe', 'WindowsTerminal.exe', '', None):
            self.assertFalse(programs.known(program), program)


class Replacing(Quick):
    def replace(self, field, backend, new=FIXED):
        backend.select(PASTED, WINDOW)
        self.assertTrue(backend.still_selected())
        field.put(rules.core(new))
        return backend.arrived(new)

    def test_only_the_pasted_text_changes_and_the_caret_stays_with_its_text(self):
        for move, want in (
                (lambda f: None, f'before {FIXED}|'),
                (lambda f: f.put(' and on'), f'before {FIXED} and on|'),
                (lambda f: (f.caret(0), f.put('xy')), f'xy|before {FIXED}'),
                (lambda f: f.caret(3), f'bef|ore {FIXED}'),
                (lambda f: f.caret(9), f'before {FIXED}|')):          # inside the old text
            with self.subTest(want):
                field, _system, backend = self.pasted()
                move(field)
                self.assertIs(self.replace(field, backend), True, 'nothing to say about the caret')
                self.assertEqual(field.shown(), want)

    def test_the_space_behind_a_dictation_stays(self):
        for space in (' ', '\u00a0'):       # a web page makes a no-break space of it
            with self.subTest(space=ascii(space)):
                field = Field('before ')
                backend = uia.Backend(System(field))
                field.put(PASTED + space)
                backend.remember(PASTED + ' ', WINDOW)
                backend.select(PASTED + ' ', WINDOW)
                self.assertEqual(field.shown(), f'before [{PASTED}]{space}')
                field.put(FIXED)
                self.assertTrue(backend.arrived(FIXED + ' '))
                self.assertEqual(field.shown(), f'before {FIXED}{space}|')

    def test_a_correction_can_be_corrected_again(self):
        field, _system, backend = self.pasted()
        self.assertTrue(self.replace(field, backend))
        self.refused('not-remembered', backend.select, PASTED, WINDOW)
        backend.select(FIXED, WINDOW)
        self.assertEqual(field.shown(), f'before [{FIXED}]')

    def test_text_that_is_not_as_it_was_pasted_is_left_alone(self):
        def edit(field):
            field.text = field.text.replace('words', 'wordz')

        def twice(field):
            field.put(' ' + PASTED)

        for reason, change in (('changed', edit), ('more-than-one', twice)):
            with self.subTest(reason):
                field, _system, backend = self.pasted()
                change(field)
                before = field.shown()
                self.refused(reason, backend.select, PASTED, WINDOW)
                self.assertEqual(field.shown(), before)

    def test_an_older_equal_text_is_left_alone_after_an_undo(self):
        # #353: the same words stood there before; the user undoes the paste, and only the older ones are left
        field, _system, backend = self.pasted(before=f'{PASTED} and ')
        field.text = f'{PASTED} and '
        field.caret(len(field.text))
        self.refused('more-than-one', backend.select, PASTED, WINDOW)
        self.assertEqual(field.shown(), f'{PASTED} and |')

    def test_the_same_after_a_correction(self):
        field, _system, backend = self.pasted(before=f'{FIXED} and ')
        self.assertTrue(self.replace(field, backend))
        field.text = f'{FIXED} and '
        field.caret(len(field.text))
        self.refused('more-than-one', backend.select, FIXED, WINDOW)

    def test_a_program_whose_idea_of_equal_is_wider_is_not_believed(self):
        field, _system, backend = self.pasted()
        field.text = field.text.upper()
        with mock.patch.object(Range, 'FindText',
                               lambda r, *_: Range(r.field, r.text, 7, 7 + len(PASTED))):
            self.refused('changed', backend.select, PASTED, WINDOW)

    def test_another_field_or_window_is_left_alone(self):
        field, system, backend = self.pasted()
        self.refused('another-window', backend.select, PASTED, OTHER_WINDOW)
        system.field = Field('before ' + PASTED)
        self.refused('another-field', backend.select, PASTED, WINDOW)
        self.assertEqual(system.field.reads, 0, 'the other field was not read')

    def test_only_the_last_paste(self):
        field, _system, backend = self.pasted()
        self.refused('not-remembered', backend.select, 'another text', WINDOW)
        backend.forget()
        self.refused('not-remembered', backend.select, PASTED, WINDOW)

    def test_a_paste_the_program_changed_is_not_remembered(self):
        field = Field('before Pasted Words')
        backend = uia.Backend(System(field))
        self.refused('not-in-front-of-caret', backend.remember, PASTED, WINDOW)
        # the same answer later: 'not-remembered' would end in BackSpaces for text we know is not there
        self.refused('not-in-front-of-caret', backend.select, PASTED, WINDOW)
        self.refused('not-remembered', backend.select, 'another text', WINDOW)
        field.text = 'before '
        field.caret(7)
        field.put(PASTED)
        backend.remember(PASTED, WINDOW)            # the next paste starts afresh
        backend.select(PASTED, WINDOW)

    def test_an_older_copy_is_not_taken_for_a_paste_that_never_came(self):
        field = Field(PASTED + ' and more')
        backend = uia.Backend(System(field))
        self.refused('not-in-front-of-caret', backend.remember, PASTED, WINDOW)

    def test_a_selection_that_did_not_happen_puts_nothing_in_danger(self):
        field, _system, backend = self.pasted()
        field.takes_selections = False
        self.refused('selection-failed', backend.select, PASTED, WINDOW)
        self.assertFalse(backend.still_selected())

    def test_an_error_after_the_selection_began_never_asks_for_a_backspace(self):
        field, _system, backend = self.pasted()

        def select(chosen):
            chosen.field.selected = tuple(chosen.ends)
            raise ComError(SECRET)

        with mock.patch.object(Range, 'Select', select):
            self.refused('selection-failed', backend.select, PASTED, WINDOW)

    def test_a_key_of_the_user_ends_the_selection(self):
        field, _system, backend = self.pasted()
        backend.select(PASTED, WINDOW)
        field.put('k')
        self.assertFalse(backend.still_selected())

    def test_a_paste_that_did_not_go_in_is_not_a_success(self):
        # Notepad, 3 of 100: the selection is gone and nothing is in its place
        field, _system, backend = self.pasted()
        backend.select(PASTED, WINDOW)
        field.put('')
        self.assertFalse(backend.arrived(FIXED))
        self.refused('not-remembered', backend.select, FIXED, WINDOW)

    def test_an_old_clipboard_text_is_not_a_success(self):
        field, _system, backend = self.pasted()     # Word, when it reads the clipboard too late
        backend.select(PASTED, WINDOW)
        field.put('what was on the clipboard')
        self.assertFalse(backend.arrived(FIXED))

    def test_a_late_paste_is_waited_for(self):
        field, _system, backend = self.pasted()
        backend.select(PASTED, WINDOW)
        real, asked = field.pattern, []

        def pattern():
            asked.append(1)
            if len(asked) == 4:
                field.put(FIXED)
            return real()

        field.pattern = pattern
        with mock.patch.object(uia, 'SEEN_S', 30):
            self.assertTrue(backend.arrived(FIXED))

    def test_cancel_puts_the_caret_back(self):
        field, _system, backend = self.pasted()
        field.put(' and on')
        backend.select(PASTED, WINDOW)
        backend.cancel()
        self.assertEqual(field.shown(), f'before {PASTED} and on|')

    def test_a_caret_that_cannot_be_put_back_is_still_a_replacement_and_said(self):
        for how, select in (('an error', mock.Mock(side_effect=ComError(SECRET))),
                            ('nothing happens', mock.Mock())):
            for typed, want in ((' and on', rules.CARET_BEHIND), ('', True)):
                with self.subTest(how, typed=typed):
                    field, _system, backend = self.pasted()
                    field.put(typed)
                    backend.select(PASTED, WINDOW)
                    field.put(FIXED)
                    with mock.patch.object(Range, 'Select', select):
                        self.assertEqual(backend.arrived(FIXED), want)
                    self.assertEqual(field.shown(), f'before {FIXED}|{typed}')
                    backend.select(FIXED, WINDOW)       # it is the last paste all the same

    def caret_goes_back(self, takes, untouched=lambda: True, again=(0, 0), limit=30):
        """The replacement of a text the user typed on behind, in a program that obeys the n-th Select() after
        the paste when takes(n, field); (its answer, the field, how often the caret was asked for)."""
        field, _system, backend = self.pasted()
        field.put(' and on')
        backend.select(PASTED, WINDOW)
        field.put(FIXED)
        real, asked = Range.Select, []

        def select(place):
            asked.append(tuple(place.ends))
            if takes(len(asked), field):
                real(place)

        with mock.patch.object(uia, 'SELECT_S', limit), mock.patch.object(uia, 'AGAIN_S', again), \
                mock.patch.object(Range, 'Select', select):
            answer = backend.arrived(FIXED, untouched)
        self.assertEqual(field.text, f'before {FIXED} and on')
        self.assertEqual(len(set(asked)), 1, 'always the same place')
        return answer, field.shown(), len(asked)

    def test_a_caret_that_goes_back_at_once_is_asked_for_once(self):
        self.assertEqual(self.caret_goes_back(lambda n, field: True), (True, f'before {FIXED} and on|', 1))

    def test_a_request_without_effect_is_made_again(self):              # #280
        for works in (2, 3):
            with self.subTest(works=works):
                self.assertEqual(self.caret_goes_back(lambda n, field: n == works),
                                 (True, f'before {FIXED} and on|', works))

    def test_a_program_that_never_obeys_is_asked_three_times_and_it_is_said(self):
        self.assertEqual(self.caret_goes_back(lambda n, field: False, limit=0.2),
                         (rules.CARET_BEHIND, f'before {FIXED}| and on', 3))

    def test_it_is_not_asked_again_before_its_time_nor_after_the_limit(self):
        # the control for "again" is the test above
        self.assertEqual(self.caret_goes_back(lambda n, field: False, again=(60, 90), limit=0.05),
                         (rules.CARET_BEHIND, f'before {FIXED}| and on', 1))
        self.assertLess(max(uia.AGAIN_S), REAL_SELECT_S)

    def test_a_user_who_moved_the_caret_keeps_it(self):
        def moves_it(n, field):
            field.caret(3)
            return False
        self.assertEqual(self.caret_goes_back(moves_it), (True, f'bef|ore {FIXED} and on', 1))

    def test_after_a_key_or_a_click_it_is_not_asked_again(self):
        # also when the caret stands behind the new text, for example after a click just there
        self.assertEqual(self.caret_goes_back(lambda n, field: False, untouched=lambda: False, limit=0.2),
                         (rules.CARET_BEHIND, f'before {FIXED}| and on', 1))

    def test_an_error_at_the_first_request_does_not_keep_the_second_away(self):
        def error_first(n, field):
            if n == 1:
                raise ComError(SECRET)
            return True
        self.assertEqual(self.caret_goes_back(error_first), (True, f'before {FIXED} and on|', 2))

    def test_a_caret_that_shows_late_is_waited_for(self):
        field, _system, backend = self.pasted()
        field.put(' and on')
        backend.select(PASTED, WINDOW)
        field.put(FIXED)
        real, asked, late = field.pattern, [], []

        def pattern():
            if late:
                asked.append(1)
                if len(asked) == 4:
                    field.selected = late[0]
            return real()

        field.pattern = pattern
        with mock.patch.object(uia, 'SELECT_S', 30), \
                mock.patch.object(Range, 'Select', lambda place: late.append(tuple(place.ends))):
            self.assertIs(backend.arrived(FIXED), True)
        self.assertEqual(field.shown(), f'before {FIXED} and on|')

    def test_a_caret_whose_place_cannot_be_measured_is_said(self):
        def no_selection(field):
            real = field.pattern
            field.pattern = lambda: SimpleNamespace(DocumentRange=real().DocumentRange,
                                                    GetSelection=lambda: None)
            return lambda: setattr(field, 'pattern', real)

        def odd_count(field):       # no length we try ends at the caret
            patch = mock.patch.object(Range, 'Move', lambda place, unit, count: None)
            patch.start()
            self.addCleanup(patch.stop)
            return patch.stop

        for how in (no_selection, odd_count):
            with self.subTest(how.__name__):
                field, _system, backend = self.pasted()
                field.put(' and on')
                again = how(field)
                with mock.patch.object(backend, 'still_selected', lambda: True):
                    backend.select(PASTED, WINDOW)
                again()
                field.put(FIXED)
                self.assertEqual(backend.arrived(FIXED), rules.CARET_BEHIND)
                self.assertEqual(field.shown(), f'before {FIXED}| and on')

    def test_how_far_the_caret_is_away_is_what_the_program_counts(self):
        behind, moves = '\r\n\U0001f600ab', Range.Move
        for line_break in (1, 2):               # characters to move over it
            for emoji in (1, 2):                # WordPad: 2
                with self.subTest(line_break=line_break, emoji=emoji):
                    def move(place, unit, count):
                        if count < 0:
                            return moves(place, unit, count)
                        at, text = place.ends[0], place.text
                        while count > 0 and at < len(text):
                            if text.startswith('\r\n', at) and line_break == 1:
                                at, count = at + 2, count - 1
                            else:
                                count -= emoji if text[at] == '\U0001f600' else 1
                                at += 1
                        place.ends = [at, min(at + 1, len(text))]

                    field, _system, backend = self.pasted()
                    field.put(behind)
                    field.text += ' and more'       # a wrong count is not stopped by the end
                    with mock.patch.object(Range, 'Move', move):
                        self.assertTrue(self.replace(field, backend))
                    self.assertEqual(field.shown(), f'before {FIXED}{behind}| and more')


class WhoIsRead(Quick):
    """A field that may not be read is not asked for a text pattern, let alone for text."""

    def unread(self, reason, field, program='notepad.exe'):
        backend = uia.Backend(System(field, program))
        self.refused(reason, backend.remember, PASTED, WINDOW)
        self.assertEqual((field.reads, field.patterns), (0, 0))

    def test_password_fields_and_unlisted_programs(self):
        control = Field(PASTED)
        uia.Backend(System(control)).remember(PASTED, WINDOW)
        self.assertGreater(control.reads, 0, 'control: an ordinary field is read')
        self.unread('password', Field(PASTED, CurrentIsPassword=1))
        self.unread('program-not-listed', Field(PASTED), 'Code.exe')
        self.unread('program-not-listed', Field(PASTED), None)
        self.unread('program-not-listed', Field(PASTED, CurrentClassName='RichEditD2DPT'))
        self.unread('not-editable', Field(PASTED, CurrentControlType=50020))
        self.unread('not-editable', Field(PASTED, CurrentIsReadOnly=1))
        self.unread('another-window', Field(PASTED, pid=2))

    def test_a_field_that_does_not_say_whether_it_is_a_password(self):
        class Silent(Field):
            CurrentIsPassword = property(lambda self: (_ for _ in ()).throw(ComError(SECRET)),
                                         lambda self, value: None)
        self.unread('unknown-field', Silent(PASTED))

    def test_a_field_that_turned_into_a_password_field(self):
        field, _system, backend = self.pasted()
        field.reads = 0
        field.CurrentIsPassword = 1
        self.refused('password', backend.select, PASTED, WINDOW)
        self.assertEqual(field.reads, 0)

    def test_what_will_not_change_is_not_waited_for(self):
        for reason, program, values in (
                ('program-not-listed', 'Code.exe', {}),
                ('program-not-listed', 'Code.exe', {'CurrentControlType': 50033}),
                ('password', 'notepad.exe', {'CurrentIsPassword': 1})):
            with self.subTest(reason, **values):
                system, asked = System(Field(PASTED, **values), program), []
                real = system.focused
                system.focused = lambda: asked.append(1) or real()
                self.refused(reason, uia.Backend(system).remember, PASTED, WINDOW)
                self.assertEqual(len(asked), 1)

    def test_a_selection_is_not_a_caret(self):
        field = Field(PASTED)
        field.selected = (3, len(PASTED))
        self.refused('not-in-front-of-caret', uia.Backend(System(field)).remember, PASTED, WINDOW)

    def test_a_browser_that_is_still_making_its_objects_is_waited_for(self):
        field, asked = Field(PASTED), []
        system = System(field, 'chrome.exe')

        def focused():
            asked.append(1)
            return Field(CurrentControlType=50033) if len(asked) < 4 else field

        system.focused = focused
        with mock.patch.object(uia, 'SEEN_S', 30):
            uia.Backend(system).remember(PASTED, WINDOW)


class Interface(Quick):
    """replacer.Replacer: its thread, its time limits, and what it answers."""

    def replacer(self, system, **how):
        replacer = Replacer(lambda: uia.Backend(system), **how)

        def end():
            replacer.close()
            if replacer._thread is not None:
                replacer._thread.join(10)
                self.assertFalse(replacer._thread.is_alive())

        self.addCleanup(end)
        return replacer

    def test_a_whole_replacement(self):
        field = Field('before ')
        replacer = self.replacer(System(field))
        field.put(PASTED)
        replacer.pasted(PASTED, WINDOW)
        answer = replacer.select(PASTED, WINDOW)
        self.assertEqual((answer.action, answer.reason), (rules.SELECTED, 'selected'))
        self.assertTrue(replacer.still_selected())
        field.put(FIXED)
        self.assertTrue(replacer.arrived(FIXED))
        self.assertEqual(field.shown(), f'before {FIXED}|')

    def test_a_caret_that_stays_behind_is_told_to_the_caller(self):
        field = Field('before ')
        replacer = self.replacer(System(field))
        field.put(PASTED)
        replacer.pasted(PASTED, WINDOW)
        replacer.still_selected()               # answers when pasted() is done
        field.put(' and on')
        self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.SELECTED)
        field.put(FIXED)
        field.takes_selections = False
        self.assertEqual(replacer.arrived(FIXED), rules.CARET_BEHIND)

    def test_a_refusal_says_what_to_do(self):
        field = Field('before ')
        replacer = self.replacer(System(field))
        self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.BACKSPACE)
        field.put(PASTED)
        replacer.pasted(PASTED, WINDOW)
        field_text = field.text
        self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.SELECTED)
        replacer.cancel()
        field.text = field_text.replace('words', 'wordz')
        self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.PLAIN)

    def test_no_backend_is_an_answer_and_not_an_error(self):
        def broken():
            raise ComError(SECRET)
        replacer = Replacer(broken)
        self.addCleanup(replacer.close)
        replacer.pasted(PASTED, WINDOW)
        answer = replacer.select(PASTED, WINDOW)
        self.assertEqual((answer.action, answer.reason), (rules.BACKSPACE, 'not-available'))
        self.assertFalse(replacer.arrived(FIXED))

    def hanging(self, where):
        """A system whose `where` does not answer until the test is over."""
        field = Field('before ')
        field.put(PASTED)
        system = System(field)
        replacer = self.replacer(system, call_s=0.2)
        replacer.pasted(PASTED, WINDOW)
        self.assertEqual(replacer.select(PASTED, WINDOW).reason, 'selected', 'control: it answers')
        replacer.cancel()
        release = threading.Event()
        self.addCleanup(release.set)
        return field, system, replacer, release

    def test_a_program_that_hangs_before_the_selection_selects_nothing_later(self):
        field, system, replacer, release = self.hanging('focused')
        real = system.focused
        system.focused = lambda: release.wait(30) and real()
        self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.BACKSPACE)
        release.set()
        self.assertFalse(replacer.still_selected())     # also: the late job is over
        self.assertEqual(field.shown(), f'before {PASTED}|')

    def test_a_program_that_hangs_in_the_selection_gets_no_more_keys(self):
        field, system, replacer, release = self.hanging('Select')
        real = Range.Select

        def select(chosen):
            release.wait(30)
            real(chosen)

        with mock.patch.object(Range, 'Select', select):
            self.assertEqual(replacer.select(PASTED, WINDOW).action, rules.NOTIFY)
            release.set()
            replacer.still_selected()

    def test_everything_happens_on_one_thread_of_its_own(self):
        seen = set()
        field = Field(PASTED)
        system = System(field)
        real = system.focused
        system.focused = lambda: seen.add(threading.current_thread()) or real()
        replacer = self.replacer(system)
        replacer.pasted(PASTED, WINDOW)
        replacer.select(PASTED, WINDOW)
        replacer.cancel()
        self.assertEqual(seen, {replacer._thread})
        self.assertNotIn(threading.current_thread(), seen)

    def test_after_close_everything_is_refused(self):
        replacer = self.replacer(System(Field(PASTED)))
        replacer.close()
        self.assertEqual(replacer.select(PASTED, WINDOW).reason, 'not-available')


class NothingGetsOut(Quick):
    """What the user typed is in the field, in every error of the program, and nowhere else."""

    def everything_that_can_happen(self):
        """Answers and exceptions of every way through the package, around SECRET."""
        out = []

        def attempt(function, *args):
            try:
                out.append(function(*args))
            except Exception as error:
                out.extend([repr(error), str(error), ''.join(traceback.format_exception(error)),
                            repr(error.__context__), repr(error.__cause__)])

        def broken(*_args):
            raise ComError(SECRET)

        for change in (lambda f, s: None,
                       lambda f, s: setattr(f, 'text', SECRET),
                       lambda f, s: f.put(SECRET + PASTED),
                       lambda f, s: setattr(f, 'takes_selections', False),
                       lambda f, s: setattr(f, 'CurrentIsPassword', 1),
                       lambda f, s: setattr(f, 'pattern', broken),
                       lambda f, s: setattr(s, 'focused', broken),
                       lambda f, s: setattr(s, 'program', broken),
                       lambda f, s: setattr(s, 'value_pattern', broken)):
            field = Field(SECRET + ' ')
            system = System(field)
            backend = uia.Backend(system)
            replacer = Replacer(lambda: backend)
            field.put(PASTED)
            attempt(backend.remember, PASTED, WINDOW)
            field.put(SECRET)
            change(field, system)
            attempt(backend.select, PASTED, WINDOW)
            out.append(repr(vars(backend)['_mark']))
            attempt(replacer.select, PASTED, WINDOW)
            attempt(replacer.still_selected)
            attempt(replacer.arrived, FIXED)
            attempt(replacer.pasted, PASTED, WINDOW)
            attempt(replacer.select, PASTED, WINDOW)
            attempt(replacer.cancel)
            replacer.close()
            replacer._thread.join(10)
        return out

    def test_not_in_an_answer_an_error_a_log_or_the_output(self):
        log, printed = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log)
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(1)
        self.addCleanup(root.setLevel, level)
        self.addCleanup(root.removeHandler, handler)
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            logging.getLogger('control').debug('control-line')
            print('control-print')
            out = self.everything_that_can_happen()
        self.assertIn('control-line', log.getvalue(), 'control: the log is heard')
        self.assertIn('control-print', printed.getvalue(), 'control: the output is heard')
        self.assertGreater(sum('Refused' in str(o) for o in out), 5, 'control: refusals happened')
        for text in (SECRET, PASTED, FIXED):
            self.assertNotIn(text, log.getvalue())
            self.assertNotIn(text, printed.getvalue())
            self.assertNotIn(text, repr(out))

    def test_the_package_has_nothing_to_write_with(self):
        found = []
        for name in sorted(os.listdir(PACKAGE)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(PACKAGE, name), encoding='utf-8') as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, 'id', '') in ('print', 'open'):
                    found.append((name, node.func.id))
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ''] if isinstance(node, ast.ImportFrom) else []
                found += [(name, n) for n in names
                          if n.split('.')[0] in ('logging', 'traceback', 'pickle', 'tempfile')
                          or n.startswith(('whisperwriter.', 'comtypes.'))
                          and not n.startswith('whisperwriter.accessibility')]
        self.assertEqual(found, [])


class NoComWhereItIsNotWanted(unittest.TestCase):
    def test_nothing_of_windows_is_imported_until_a_paste_is_reported(self):
        code = ('import sys; sys.path.insert(0, sys.argv[1])\n'
                'import whisperwriter.accessibility.replacer as r, whisperwriter.accessibility.uia\n'
                'replacer = r.Replacer()\n'
                'print(sorted(m for m in sys.modules if m.split(".")[0] in '
                '("comtypes", "PySide6", "pynput")), replacer._thread)\n')
        out = subprocess.run([sys.executable, '-B', '-c', code, os.path.join(REPO, 'src')],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), '[] None')

    def test_com_is_initialised_on_every_thread_that_asks(self):
        # comtypes does it at its first import and never again: the second thread is the setting
        # switched off and on
        class Interface(type):
            """Takes _methods_ after the class was made, as comtypes' does."""

        flags = []
        com = SimpleNamespace(
            IUnknown=Interface('IUnknown', (), {}), GUID=str, BSTR=object, COINIT_MULTITHREADED=0,
            COMMETHOD=lambda *a: a, STDMETHOD=lambda *a: a, _shutdown=lambda *a: None,
            CoInitializeEx=flags.append)
        with mock.patch.dict(sys.modules, {'comtypes': com}), \
                mock.patch.object(uia_com, '_declare', lambda com: {}), \
                mock.patch.object(uia_com, 'atexit'):
            uia_com.load()
        self.assertEqual(flags, [0])
        self.assertFalse(hasattr(sys, 'coinit_flags'), 'put back as it was')

    @unittest.skipIf(sys.platform == 'win32', 'the other systems')
    def test_other_systems_answer_not_available_without_comtypes(self):
        replacer = Replacer()
        self.addCleanup(replacer.close)
        with mock.patch.dict(sys.modules, {'comtypes': None}):
            self.assertEqual(replacer.select(PASTED, WINDOW).reason, 'not-available')

    def test_one_place_of_the_program_uses_it(self):
        # That it is not imported while the setting is off: tests/test_exact_replace.py
        users = []
        for folder, _dirs, names in os.walk(os.path.join(REPO, 'src', 'whisperwriter')):
            for name in names:
                path = os.path.join(folder, name)
                if name.endswith('.py') and folder != PACKAGE and name != 'selftest.py':
                    with open(path, encoding='utf-8') as f:
                        if 'whisperwriter.accessibility' in f.read():
                            users.append(name)
        self.assertEqual(users, ['input_simulation.py'])


class FrozenApp(unittest.TestCase):
    """The MSI has the backend and comtypes, and nothing that writes into the install folder."""

    @classmethod
    def setUpClass(cls):
        folder = os.path.join(REPO, 'packaging', 'windows')
        sys.path.insert(0, folder)
        try:
            import ci
        finally:
            sys.path.remove(folder)
        cls.ci = ci
        with open(os.path.join(folder, 'whisperwriter.spec'), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        cls.spec = {node.targets[0].id: {c.value for c in ast.walk(node.value)
                                         if isinstance(c, ast.Constant)}
                    for node in tree.body if isinstance(node, ast.Assign)
                    and getattr(node.targets[0], 'id', '') in ('hiddenimports', 'excludes')}

    def test_the_spec(self):
        self.assertLessEqual({'comtypes', 'whisperwriter.accessibility.replacer',
                              'whisperwriter.accessibility.uia',
                              'whisperwriter.accessibility.uia_com'}, self.spec['hiddenimports'])
        self.assertLessEqual({'comtypes.client', 'comtypes.gen'}, self.spec['excludes'])

    def check(self, **found):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.ci.check_accessibility(found)

    def test_ci_fails_a_build_without_it_or_with_generated_modules(self):
        self.check(accessibility={'starts': True, 'generated': []})         # control
        for bad in ({}, {'accessibility': {'starts': False, 'generated': []}},
                    {'accessibility': {'starts': True, 'generated': ['comtypes.gen']}},
                    {'accessibility': {'starts': True}}):
            with self.subTest(bad), self.assertRaises(SystemExit):
                self.check(**bad)

    def test_the_selftest_reports_it(self):
        from whisperwriter import selftest
        report = {}
        with contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(Replacer.__init__, '__defaults__', (object, 5.0)):   # any backend
                selftest.add_accessibility(report)
            self.assertEqual(report['accessibility'], {'starts': True, 'generated': []})
            with mock.patch.dict(sys.modules, {'comtypes.gen': SimpleNamespace()}):
                selftest.add_accessibility(report)
        self.assertEqual(report['accessibility']['generated'], ['comtypes.gen'])


class ComInterfaces(unittest.TestCase):
    """uia_com.SLOTS: one name out of place, and Windows calls another function."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'tests', 'fixtures', 'uia_slots.json'), encoding='utf-8') as f:
            cls.windows = json.load(f)

    def test_the_order_is_that_of_the_type_library(self):
        self.assertEqual(uia_com.CUIAUTOMATION8, self.windows['CUIAutomation8'])
        for name, (iid, base, slots) in uia_com.SLOTS.items():
            with self.subTest(name):
                want_iid, want_base, want = self.windows[name]
                self.assertEqual((iid, base), (want_iid, want_base))
                self.assertEqual(list(slots), want.split()[:len(slots)])
        self.assertEqual(len(uia_com.SLOTS['IUIAutomation'][2]),
                         len(self.windows['IUIAutomation'][2].split()),
                         'complete, or IUIAutomation2 starts at the wrong place')

    def test_it_never_uses_what_generates_files(self):
        for name in os.listdir(PACKAGE):
            if name.endswith('.py'):
                with open(os.path.join(PACKAGE, name), encoding='utf-8') as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    imported = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                        [node.module or ''] if isinstance(node, ast.ImportFrom) else []
                    for module in imported:
                        self.assertFalse(module.startswith(('comtypes.client', 'comtypes.gen')), name)


if __name__ == '__main__':
    unittest.main()
