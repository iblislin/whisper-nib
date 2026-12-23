# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85: the rules of tools/a11y-probe/, with fake text fields. The point of them all: text that is not
exactly what we pasted is never replaced, a password field is never read, and nothing that was read
gets into a message. The real programs are tried in a container (tools/a11y-probe/run.sh).

Run:  python -m unittest tests.test_a11y_probe -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tools', 'a11y-probe')
sys.path.insert(0, PROBE)
import atspi  # noqa: E402
import span  # noqa: E402
import uia_probe  # noqa: E402
from span import Refused  # noqa: E402
sys.path.remove(PROBE)

PASTED, FIXED = 'pasted words', 'the corrected words'


class FakeField:
    """A text field. `units`: its offsets count UTF-16 units instead of code points."""
    key = 'field'

    def __init__(self, text='', caret=None, utf16=False):
        self.utf16, self.reads, self.edits, self.selected = utf16, [], [], None
        self.data = self.units(text)
        self.at = len(self.data) if caret is None else caret
        self.refuse = None

    def units(self, text):
        if not self.utf16:
            return list(text)
        raw = text.encode('utf-16-le')
        return [raw[i:i + 2] for i in range(0, len(raw), 2)]

    def text(self, data=None):
        data = self.data if data is None else data
        return b''.join(data).decode('utf-16-le', 'replace') if self.utf16 else ''.join(data)

    def check_readable(self):
        if self.refuse:
            raise Refused(self.refuse)

    def count(self):
        return len(self.data)

    def caret(self):
        return self.at

    def read(self, start, end):
        self.reads.append((start, end))
        return self.text(self.data[start:end])

    def insert(self, at, text):
        self.edits.append('insert')
        self.data[at:at] = self.units(text)

    def delete(self, start, end):
        self.edits.append('delete')
        del self.data[start:end]

    def set_caret(self, at):
        self.at = at

    def select(self, start, end):
        self.selected, self.at = (start, end), end

    def selection(self):
        return self.selected

    def paste_over(self, text):
        start, end = self.selected
        self.data[start:end] = self.units(text)
        self.at = start + len(self.units(text))

    def user_types(self, at, text):
        self.data[at:at] = self.units(text)
        self.at = at + len(self.units(text))


class Quick(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(span, 'SETTLE_S', 0.02)   # nothing here is late
        patch.start()
        self.addCleanup(patch.stop)

    def refused(self, reason, function, *args):
        with self.assertRaises(Refused) as caught:
            function(*args)
        self.assertEqual(caught.exception.reason, reason)

    def pasted(self, before='before ', **how):
        field = FakeField(before + PASTED, **how)
        return field, span.remember(field, PASTED)


class WhereThePasteWent(Quick):
    def test_the_text_in_front_of_the_caret_is_remembered(self):
        _, anchor = self.pasted()
        self.assertEqual((anchor.start, anchor.end), (7, 7 + len(PASTED)))

    def test_nothing_is_remembered_if_the_program_made_other_text_of_it(self):
        self.refused('not-in-front-of-caret', span.remember, FakeField('Pasted words'), PASTED)

    def test_a_late_program_is_waited_for(self):
        field = FakeField('before ')
        real, asked = field.count, []

        def count():
            asked.append(1)
            if len(asked) == 3:
                field.user_types(7, PASTED)
            return real()

        field.count = count
        with mock.patch.object(span, 'SETTLE_S', 30):
            self.assertEqual(span.remember(field, PASTED).start, 7)


class WhereItIsNow(Quick):
    def test_an_unchanged_field_is_read_only_where_we_pasted(self):
        field, anchor = self.pasted()
        field.reads.clear()
        self.assertEqual(span.locate(field, anchor), (anchor.start, anchor.end))
        self.assertEqual(field.reads, [(anchor.start, anchor.end)])

    def test_text_typed_in_front_moves_the_span(self):
        for utf16 in (False, True):
            with self.subTest(utf16=utf16):
                field, anchor = self.pasted(before='\U0001f600 ', utf16=utf16)
                field.user_types(0, 'x\U0001f600')
                start, end = span.locate(field, anchor)
                self.assertEqual(field.read(start, end), PASTED)

    def test_a_changed_character_refuses(self):
        field, anchor = self.pasted()
        field.data[anchor.start + 2] = 'X'
        self.refused('changed', span.locate, field, anchor)
        field.user_types(0, 'x')
        self.refused('changed', span.locate, field, anchor)

    def test_another_copy_does_not_stand_in_for_the_changed_one(self):
        field, anchor = self.pasted(before=PASTED + ' ')
        field.data[anchor.start] = 'X'
        self.refused('changed', span.locate, field, anchor)

    def test_the_same_text_twice_in_a_changed_field_refuses(self):
        field, anchor = self.pasted(before=PASTED + ' ')
        field.user_types(0, 'x')
        self.refused('more-than-one', span.locate, field, anchor)

    def test_another_field_refuses_unread(self):
        field, anchor = self.pasted()
        other = FakeField('before ' + PASTED)
        other.key = 'other'
        self.refused('another-field', span.locate, other, anchor)
        self.assertEqual(other.reads, [])

    def test_a_very_long_field_is_not_read(self):
        field, anchor = self.pasted()
        field.user_types(0, 'x' * span.MAX_SEARCH_CHARS)
        field.reads.clear()
        self.refused('too-long', span.locate, field, anchor)
        self.assertEqual(field.reads, [])


class Replacing(Quick):
    def ways(self):
        yield 'edit', lambda f, a: span.replace(f, a, FIXED)
        yield 'paste', lambda f, a: span.replace_by_paste(f, a, FIXED, lambda: f.paste_over(FIXED))

    def test_only_the_span_changes_and_the_caret_stays_with_its_text(self):
        for name, way in self.ways():
            for at, typed in ((0, 'xy'), (7 + len(PASTED), ' and on')):
                with self.subTest(way=name, at=at):
                    field, anchor = self.pasted()
                    field.user_types(at, typed)
                    want = field.text().replace(PASTED, FIXED)
                    behind = field.text()[field.at:].replace(PASTED, FIXED)
                    new = way(field, anchor)
                    self.assertEqual(field.text(), want)
                    self.assertEqual(field.text()[field.at:], behind)
                    self.assertEqual(span.locate(field, new), (new.start, new.end))

    def test_a_refusal_edits_nothing(self):
        for name, way in self.ways():
            with self.subTest(way=name):
                field, anchor = self.pasted()
                field.data[anchor.start] = 'X'
                self.refused('changed', way, field, anchor)
                self.assertEqual((field.edits, field.selected), ([], None))

    def test_a_program_that_inserts_something_else_loses_nothing(self):
        field, anchor = self.pasted()
        real = field.insert
        field.insert = lambda at, text: real(at, text + '\0\0')
        self.refused('insert-failed', span.replace, field, anchor, FIXED)
        self.assertEqual(field.text(), 'before ' + PASTED)

    def test_a_program_that_ignores_the_insert_loses_nothing(self):
        field, anchor = self.pasted()
        field.insert = lambda at, text: None
        self.refused('insert-failed', span.replace, field, anchor, FIXED)
        self.assertEqual((field.text(), field.edits), ('before ' + PASTED, []))

    def test_no_paste_unless_exactly_the_span_is_selected(self):
        field, anchor = self.pasted()
        field.user_types(0, 'xy')
        real = field.select
        field.select = lambda start, end: real(start - 1, end)
        pasted = []
        self.refused('selection-failed', span.replace_by_paste, field, anchor, FIXED,
                     lambda: pasted.append(1))
        self.assertEqual((pasted, field.at), ([], 2), 'nothing pasted, the caret put back')

    def test_a_paste_that_went_elsewhere_is_not_a_success(self):
        field, anchor = self.pasted()
        self.refused('paste-not-seen', span.replace_by_paste, field, anchor, FIXED,
                     lambda: field.user_types(0, FIXED))


class NothingLeaks(Quick):
    def test_a_password_field_is_refused_unread(self):
        field, anchor = self.pasted()
        field.refuse = 'password'
        field.reads.clear()
        for function, args in ((span.remember, (field, PASTED)), (span.locate, (field, anchor)),
                               (span.replace, (field, anchor, FIXED)),
                               (span.select, (field, anchor))):
            self.refused('password', function, *args)
        self.assertEqual(field.reads, [])

    def test_the_anchor_does_not_show_its_text(self):
        self.assertNotIn(PASTED, repr(self.pasted()[1]))


class FakeBus:
    """One object of a program: a role, states, and a text nobody may ask for."""

    def __init__(self, role, states):
        self.role, self.states, self.asked = role, states, []

    def call(self, name, path, interface, member, signature=None, *body):
        self.asked.append(member)
        if member == 'GetRole':
            if self.role is None:
                raise atspi.CallFailed('GetRole: gone')
            return self.role
        if member == 'GetState':
            bits = sum(1 << s for s in self.states)
            return bits & 0xffffffff, bits >> 32
        raise AssertionError(f'{member} was called')


class LinuxFields(Quick):
    def readable(self, role, states):
        bus = FakeBus(role, states)
        field = atspi.Field(bus, ':1.1', '/x')
        try:
            field.check_readable()
        finally:
            self.assertLessEqual(set(bus.asked), {'GetRole', 'GetState'})

    def test_what_may_be_read(self):
        self.readable(61, {atspi.EDITABLE})             # control: an ordinary field passes
        for reason, role, states in (('password', atspi.ROLE_PASSWORD, {atspi.EDITABLE}),
                                     ('terminal', atspi.ROLE_TERMINAL, {atspi.EDITABLE}),
                                     ('not-editable', 61, {atspi.FOCUSED}),
                                     ('unknown-role', None, {atspi.EDITABLE})):
            with self.subTest(reason):
                self.refused(reason, self.readable, role, states)


class FakeRange:
    """A UI Automation text range over FakeDocument."""

    def __init__(self, document, start, end):
        self.document, self.ends = document, [start, end]

    def Clone(self):
        return FakeRange(self.document, *self.ends)

    def CompareEndpoints(self, mine, other, theirs):
        return self.ends[mine] - other.ends[theirs]

    def MoveEndpointByUnit(self, end, unit, count):
        self.ends[end] = max(0, self.ends[end] + count)

    def MoveEndpointByRange(self, end, other, theirs):
        self.ends[end] = other.ends[theirs]
        self.ends[1 - end] = (max if end == 0 else min)(self.ends)     # never the wrong way round

    def Move(self, unit, count):
        at = self.ends[0] + count
        self.ends = [at, at + 1]            # as some programs do it: a whole character

    def GetText(self, most):
        text = self.document.text[slice(*self.ends)]
        return text if most < 0 else text[:most]

    def FindText(self, text, backward, ignore_case):
        at = (self.document.text.rfind if backward else self.document.text.find)(text)
        return FakeRange(self.document, at, at + len(text)) if at >= 0 else None

    def Select(self):
        self.document.selected = self.Clone()


class FakeDocument:
    """A UI Automation text pattern."""

    def __init__(self, text):
        self.text, self.selected = text, FakeRange(self, len(text), len(text))

    @property
    def DocumentRange(self):
        return FakeRange(self, 0, len(self.text))

    def GetSelection(self):
        return SimpleNamespace(Length=1, GetElement=lambda n: self.selected)


class WindowsRules(Quick):
    @staticmethod
    def element(**values):
        return SimpleNamespace(**{'CurrentIsPassword': 0, 'CurrentControlType': uia_probe.EDIT,
                                  'CurrentClassName': 'Edit', **values})

    def test_what_may_be_read(self):
        uia_probe.check_readable(self.element(), False)     # control: an ordinary field passes
        uia_probe.check_readable(self.element(), None)
        for reason, values, read_only in (
                ('password', {'CurrentIsPassword': 1}, False),
                ('terminal', {'CurrentClassName': 'TermControl'}, False),
                ('not-editable', {'CurrentControlType': 50020}, False),
                ('not-editable', {}, True)):
            with self.subTest(values, read_only=read_only):
                self.refused(reason, uia_probe.check_readable, self.element(**values), read_only)
        self.refused('unknown-role', uia_probe.check_readable, SimpleNamespace(), None)

    def test_a_password_field_is_asked_for_no_pattern(self):
        desktop = SimpleNamespace(focused=lambda: self.element(CurrentIsPassword=1),
                                  pattern=mock.Mock())
        self.refused('password', uia_probe.probe, desktop, {})
        desktop.pattern.assert_not_called()

    def test_the_only_copy_is_selected(self):
        document = FakeDocument('xy before ' + PASTED + ' and on')
        uia_probe.select_only(lambda: document, PASTED)
        self.assertEqual(document.selected.GetText(-1), PASTED)

    def test_the_program_is_asked_afresh_for_every_look(self):
        # Notepad's old pattern goes on answering from the text it had
        old, now = FakeDocument('before ' + PASTED), FakeDocument('before pasted wordz')
        answers = [old]
        self.refused('selection-failed', uia_probe.select_only,
                     lambda: answers.pop() if answers else now, PASTED)

    def test_the_caret_goes_back_beside_the_new_text(self):
        for text, at in (('xy before ' + PASTED + ' and on', 2), (PASTED + ' and on', 0),
                         ('before ' + PASTED + ' and on', 7 + len(PASTED) + 4),
                         ('before ' + PASTED, 7 + len(PASTED))):
            with self.subTest(text, at=at):
                document = FakeDocument(text)
                document.selected = FakeRange(document, at, at)
                caret = uia_probe.caret_beside(document, PASTED)
                after = FakeDocument(text.replace(PASTED, FIXED))
                uia_probe.put_caret_beside(after, FIXED, *caret)
                start, end = after.selected.ends
                self.assertEqual(start, end, 'a caret, not a selection')
                self.assertEqual(after.text[start:], text[at:].replace(PASTED, FIXED))

    def test_two_copies_none_or_another_spelling_refuse(self):
        for reason, text in (('more-than-one', PASTED + PASTED), ('changed', 'before')):
            self.refused(reason, uia_probe.select_only, lambda: FakeDocument(text), PASTED)
        document = FakeDocument('PASTED WORDS')
        with mock.patch.object(FakeRange, 'FindText',
                               lambda r, *_: FakeRange(r.document, 0, len(PASTED))):
            self.refused('changed', uia_probe.select_only, lambda: document, PASTED)

    def test_a_selection_that_did_not_happen_refuses(self):
        document = FakeDocument('before ' + PASTED)
        with mock.patch.object(FakeRange, 'Select', lambda r: None):
            self.refused('selection-failed', uia_probe.select_only, lambda: document, PASTED)

    def test_the_paste_is_looked_for_in_front_of_the_caret_only(self):
        document = FakeDocument('before ' + PASTED)
        self.assertTrue(uia_probe.in_front_of_caret(document, PASTED))
        document.selected = FakeRange(document, 3, 3)
        self.assertFalse(uia_probe.in_front_of_caret(document, PASTED))
        document = FakeDocument(PASTED)
        document.selected = FakeRange(document, 3, len(PASTED))     # something is selected
        self.assertFalse(uia_probe.in_front_of_caret(document, PASTED))


if __name__ == '__main__':
    unittest.main()
