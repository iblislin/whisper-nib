# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ChoiceModal (rc.7 item 1; ui/widgets/choice_modal.py, a ContentModal since #16 F6): one themed modal holding one row per question -- a bold
title, an explanation and a ButtonGroup of the options, the recommended one preselected -- so
several choices are made in a single dialog.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_widgets_choice_modal
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.semantic_qt import ButtonGroup, tokens  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import ROLE  # noqa: E402
from whisperwriter.ui.widgets.choice_modal import ChoiceModal  # noqa: E402
from whisperwriter.ui.widgets.content_modal import ContentModal as Modal  # noqa: E402


class Base(unittest.TestCase):
    def modal(self, *args, **kw):
        m = ChoiceModal(*args, **kw)
        self.addCleanup(m.deleteLater)
        return m


class Rows(Base):
    def test_it_is_a_modal(self):
        self.assertTrue(issubclass(ChoiceModal, Modal))

    def test_a_choice_is_a_title_an_explanation_and_a_button_group(self):
        m = self.modal('Choices', 'Please decide.')
        group = m.add_choice('a', 'Speed', 'How fast?', [('fast', 'Fast'), ('slow', 'Slow')])
        self.assertIsInstance(group, ButtonGroup)
        labels = [w for w in m.content.findChildren(QLabel)]
        roles = {w.text(): w.property(ROLE) for w in labels if w is not m.text_label}
        self.assertEqual(roles, {'Speed': 'field-label', 'How fast?': 'field-hint'})
        self.assertEqual([b.text() for b in group.buttons], ['Fast', 'Slow'])

    def test_the_given_value_is_preselected_else_the_first_option(self):
        m = self.modal('t')
        a = m.add_choice('a', 'A', 'a?', [('x', 'X'), ('y', 'Y')], value='y')
        b = m.add_choice('b', 'B', 'b?', [('x', 'X'), ('y', 'Y')])
        self.assertEqual((a.value(), b.value()), ('y', 'x'))

    def test_choices_reads_every_row(self):
        m = self.modal('t')
        m.add_choice('a', 'A', 'a?', [('x', 'X'), ('y', 'Y')], value='y')
        b = m.add_choice('b', 'B', 'b?', [(1, 'One'), (2, 'Two')], value=1)
        b.set_value(2)
        self.assertEqual(m.choices(), {'a': 'y', 'b': 2})

    def test_one_dialog_holds_several_rows_in_order(self):
        m = self.modal('t')
        for key in ('first', 'second', 'third'):
            m.add_choice(key, key, '?', [('x', 'X'), ('y', 'Y')])
        titles = [w.text() for w in m.content.findChildren(QLabel)
                  if w.property(ROLE) == 'field-label']
        self.assertEqual(titles, ['first', 'second', 'third'])
        self.assertEqual(list(m.choices()), ['first', 'second', 'third'])

    def test_the_width_is_still_the_modals(self):
        m = self.modal('t')
        m.add_choice('a', 'A', 'a?', [('x', 'X'), ('y', 'Y')])
        base = max(1, m.fontInfo().pixelSize())
        available = m.screen().availableGeometry().width()
        self.assertEqual(m.width(), min(tokens.scaled(tokens.MODAL_WIDTH_PX, base), available))

    def test_a_row_with_no_options_is_refused(self):
        m = self.modal('t')
        with self.assertRaises(ValueError):
            m.add_choice('a', 'A', 'a?', [])


if __name__ == '__main__':
    unittest.main()
