# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tooltips in the Fomantic data-tooltip look: the base font, padding .833em 1em counted ONCE
(Qt's QTipLabel adds a margin of 1 + PM_ToolTipLabelFrameWidth on top of the stylesheet
padding, measured 2026-12-05: a one-line tooltip came out 92 px tall instead of 54), no
paragraph margins, the wrap width measured with the tooltip's own font, and the same result for
a plain-text tooltip as for a rich one.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_semantic_tooltip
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

from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QFont, QFontInfo, QFontMetrics, QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QToolTip, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.stylesheet import build_stylesheet  # noqa: E402
from whisperwriter.ui.widgets.colour import popup_text  # noqa: E402
from whisperwriter.ui.widgets.theme_helpers import install_theme_helpers  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import top_level_widgets  # noqa: E402


def tip_label():
    labels = [w for w in top_level_widgets()
              if w.metaObject().className() == 'QTipLabel' and w.isVisible()]
    return labels[0] if labels else None


class Base(unittest.TestCase):
    def setUp(self):
        font, sheet, tip_font = APP.font(), APP.styleSheet(), QToolTip.font()

        def restore():
            QToolTip.hideText()
            APP.processEvents()
            set_style_sheet(APP, sheet)
            APP.setFont(font)
            QToolTip.setFont(tip_font)
        self.addCleanup(restore)
        f = APP.font()
        f.setPointSize(13)
        APP.setFont(f)
        self.base_px = QFontInfo(f).pixelSize()
        set_style_sheet(APP, build_stylesheet(self.base_px))
        self.helpers = install_theme_helpers(APP)
        self.addCleanup(self.helpers.uninstall)
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.host.show()
        APP.processEvents()

    def show(self, text):
        QToolTip.hideText()
        APP.processEvents()
        QToolTip.showText(QPoint(100, 100), text, self.host)
        APP.processEvents()
        label = tip_label()
        self.assertIsNotNone(label, 'control: a tooltip is shown')
        label.ensurePolished()
        return label

    def one_line_height(self):
        pad_v = tokens.px(tokens.TOOLTIP_PADDING_EM[0], self.base_px)
        return QFontMetrics(APP.font()).lineSpacing() + 2 * pad_v + 2


class Stylesheet(unittest.TestCase):
    def test_tooltip_rule(self):
        sheet = build_stylesheet(17)
        block = sheet.split('QToolTip {', 1)[1].split('}', 1)[0]
        pad = ' '.join(f'{tokens.px(v, 17)}px' for v in tokens.TOOLTIP_PADDING_EM)
        self.assertIn(f'padding: {pad};', block)
        self.assertIn('qproperty-margin: 0;', block)
        self.assertIn('font-size: 17px;', block)


class Shown(Base):
    def test_base_font_and_padding_counted_once(self):
        label = self.show('hello world')
        self.assertEqual(label.fontInfo().pixelSize(), self.base_px)
        self.assertEqual(label.margin(), 0)
        self.assertLessEqual(abs(label.sizeHint().height() - self.one_line_height()), 2,
                             (label.sizeHint(), self.one_line_height()))

    def test_plain_and_rich_tooltips_are_the_same_size(self):
        plain = self.show('hello world').sizeHint()
        rich = self.show(popup_text('hello world')).sizeHint()
        self.assertEqual(plain, rich)

    def test_tooltip_font_is_the_application_font(self):
        self.assertEqual(QFontInfo(QToolTip.font()).pixelSize(), self.base_px)

    def test_a_long_plain_tooltip_wraps_like_popup_text(self):
        text = 'word ' * 80
        widget = QLabel('x', self.host)
        widget.setToolTip(text)
        widget.show()
        event = QHelpEvent(QEvent.ToolTip, QPoint(2, 2), widget.mapToGlobal(QPoint(2, 2)))
        QApplication.sendEvent(widget, event)
        APP.processEvents()
        label = tip_label()
        self.assertIsNotNone(label)
        self.assertTrue(label.wordWrap())
        max_px = tokens.scaled(tokens.POPUP_MAX_WIDTH_PX, self.base_px)
        pad_h = tokens.px(tokens.TOOLTIP_PADDING_EM[1], self.base_px)
        self.assertLessEqual(label.sizeHint().width(), max_px + 2 * pad_h + 2 + 2)
        self.assertGreater(label.sizeHint().height(), 2 * self.one_line_height())


class PopupText(unittest.TestCase):
    def test_no_paragraph_markup(self):
        self.assertNotIn('<p', popup_text('short'))
        self.assertNotIn('<p', popup_text('long ' * 100))

    def test_wrap_decision_uses_the_tooltip_font(self):
        small = QFont(APP.font())
        small.setPixelSize(10)
        big = QFont(APP.font())
        big.setPixelSize(30)
        text = 'x' * 40
        # 40 x at 10 px fits a 250 px (at 14 px rem) popup; at 30 px it does not.
        self.assertNotIn('<table', popup_text(text, small, max_px=300))
        self.assertIn('<table', popup_text(text, big, max_px=300))

    def test_default_font_is_the_tooltip_font(self):
        tip_font = QToolTip.font()
        self.addCleanup(lambda: QToolTip.setFont(tip_font))
        big = QFont(APP.font())
        big.setPixelSize(40)
        QToolTip.setFont(big)
        self.assertIn('<table', popup_text('x' * 40, max_px=300))


if __name__ == '__main__':
    unittest.main()
