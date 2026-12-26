# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The slider the settings window and the transcript export toolbox use (#16, Task F9): the
slider of `fomantic_qt.slider` with the live value read-out (「80%」) that fomantic-qt has no
counterpart for.

What fomantic-qt owns, and this module therefore does not test or repeat: the look (track, fill,
thumb, shadow, the thumb's 0.3 s fade, disabled at half opacity as one group) and the slider
module's input rules (arrow keys step, PageUp / PageDown two steps, no Home / End, a press that
neither moves nor focuses, the value following the pointer while the button is held and set on
release, Tab focus, the application key filter that is only installed while the slider is
visible). What this module adds:

* `Slider`, the adapter: a subclass of fomantic-qt's `Slider` that keeps the call shape the app
  has always used, `Slider(minimum, maximum, value, step, parent)`, built with `width=None` (it
  follows its layout), plus `setValue()`. The semantic-gap walk reports it as its fomantic-qt
  base class;
* `LabeledSlider`: a `Slider` and a read-out beside it, with the app's names (`setValue`,
  `valueChanged(int)`, `minimum()`, `maximum()`, `text()`). The read-out keeps the width of the
  largest value, so the slider never moves while it is dragged. The wheel is left to the page
  (fomantic's slider has no `wheelEvent`, so a scrolled page never changes it);
* the width the form asks for. A `.ui.slider` has no width of its own (it fills its container),
  so the labeled slider's size hint asks for `SLIDER_WIDTH_EM` where a form hands a widget only
  its hint, down to `SLIDER_MIN_WIDTH_EM` when squeezed.
"""
from fomantic_qt.slider import Slider as FomanticSlider
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from whisperwriter.ui import tokens


__all__ = ['LabeledSlider', 'Slider']


def _base_px(widget):
    """The application's base font in px, the unit the app's em tokens are converted with."""
    return max(1, widget.fontInfo().pixelSize())


class Slider(FomanticSlider):
    """A `.ui.slider` that follows its layout's width (`width=None`), with the app's call shape
    and `setValue`. `valueChanged(float)` and the input rules are fomantic-qt's."""

    def __init__(self, minimum=0, maximum=100, value=0, step=1, parent=None):
        super().__init__(minimum, maximum, value, step, width=None, parent=parent)

    def setValue(self, value):  # noqa: N802
        self.set_value(value)


class LabeledSlider(QWidget):
    """A fomantic-qt slider with its value read in text right after it (「80%」): the form a setting that is
    judged by eye between hard bounds takes. The value is an int, so the step should be one.

    `slider` and `readout` are the two children (the export toolbox puts a tooltip on each)."""

    valueChanged = Signal(int)

    def __init__(self, minimum, maximum, step, value, suffix='', parent=None):
        super().__init__(parent)
        self.suffix = suffix
        self.slider = Slider(minimum, maximum, value, step)
        self.readout = QLabel()
        self.readout.setObjectName('slider_readout')
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self.slider, 1)
        box.addWidget(self.readout, 0)
        self.setFocusProxy(self.slider)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.slider.valueChanged.connect(self._changed)
        self._show_value()

    def _text(self, value):
        return f'{int(value)}{self.suffix}'

    def _show_value(self):
        self.readout.setText(self._text(self.slider.value()))
        metrics = self.readout.fontMetrics()
        widest = max(metrics.horizontalAdvance(self._text(v))
                     for v in (self.slider.minimum, self.slider.maximum))
        gap = tokens.px(tokens.LABEL_GAP_EM * 4, _base_px(self))
        self.readout.setMinimumWidth(widest + gap)

    def _changed(self, value):
        self._show_value()
        self.valueChanged.emit(int(value))

    def value(self):
        return int(self.slider.value())

    def setValue(self, value):  # noqa: N802
        self.slider.setValue(value)

    def minimum(self):
        return self.slider.minimum

    def maximum(self):
        return self.slider.maximum

    def text(self):
        """The read-out as shown."""
        return self.readout.text()

    def _asked_width(self, em):
        return tokens.px(em, _base_px(self)) + self.readout.minimumWidth()

    def sizeHint(self):  # noqa: N802
        hint = super().sizeHint()
        return QSize(max(hint.width(), self._asked_width(tokens.SLIDER_WIDTH_EM)), hint.height())

    def minimumSizeHint(self):  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(max(hint.width(), self._asked_width(tokens.SLIDER_MIN_WIDTH_EM)),
                     hint.height())

    def changeEvent(self, event):  # noqa: N802
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.EnabledChange):
            self._show_value()
        super().changeEvent(event)
