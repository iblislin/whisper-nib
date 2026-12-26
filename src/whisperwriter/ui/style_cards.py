# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Choosing the style of the status label by its picture (#255): one card per style with a label that
moves as the real one does.

`StyleCards` is a choice like `ButtonGroup`: one keyboard stop, the arrow keys move the choice,
`value()` / `set_value()` / `valueChanged`. The cards stand in one row, two by two, or one under the
other, as the width allows.

The picture is the real label's painting: a `RecIndicator` that is never shown, drawn into the card
at a size that fits. All of them hear the same invented speech (`preview_wave`), never the
microphone. One timer moves them, at the pace of the screen, only while the cards can be seen in the
active window: with another program in front they stand on the picture of that moment. With less motion asked for there is no
timer and each card has one still picture. Only the pictures are painted again, on a
background of their own, so nothing behind them is.
"""
import time
from itertools import islice

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.label_style import BAR, SPECTRUM_BANDS, STYLES
from whisperwriter.ui.preview_wave import InventedBands, stressed_speech_stream
from whisperwriter.ui.rec_indicator import WAVE_PEAKS, RecIndicator, _delete_later
from whisperwriter.ui.round_label import DIAMETER_EM
from whisperwriter.ui.tokens import px, scaled
from whisperwriter.ui.voice_ripples import reach
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.screen_beat import ScreenBeat

SPEECH_SEED = 5
LEVEL_MS = 33                   # from one level (30 ms of speech) to the next, as in the maintainer's draft
LONGEST_MS = 3 * LEVEL_MS       # a beat later than this has not moved the pictures by more
STILL_AFTER = 24                # levels before the still picture: in the middle of a word
FAR_AWAY = QPoint(-10 ** 6, -10 ** 6)       # no pointer ever fades a picture


class PaintedLabel(RecIndicator):
    """A status label that is painted into something else and never shown. `scale` sets its size."""

    def __init__(self, style, clock, compositor):
        self.picture_style = style
        self.picture_scale = 1.0
        self._dpr = 1.0
        self._voice = InventedBands(SPECTRUM_BANDS, SPEECH_SEED)
        super().__init__(platform_name='xcb', compositor_probe=lambda: compositor,
                         position_source=lambda: 'top', playful_source=lambda: False,
                         opacity_source=lambda: tokens.BADGE_BACKGROUND_OPACITY_DEFAULT_PCT,
                         cursor_source=lambda: FAR_AWAY, clock=clock,
                         style_source=lambda: self.picture_style)

    def _size_on(self, screen):
        return self.picture_scale

    def _appear(self):
        """Not on the screen; the owner moves it."""

    def devicePixelRatioF(self):    # noqa: N802
        return self._dpr

    def record(self):
        """Start the picture (again) as a label that is recording."""
        self.updateStatus('recording')
        self.pulse.stop()       # the icon's breath has a timer of its own

    def hear(self, level):
        self.push_level(level)
        if self.style().spectrum:
            self.push_bands(self._voice.next(level))
        if self.style().round:
            self._face.tick(self._disc_centre(), self._disc_radius())

    def paint_into(self, painter, rect):
        """Draw it with its middle in the middle of `rect`, on whole device pixels."""
        self._dpr = painter.device().devicePixelRatioF()
        middle = self._disc_centre() if self.style().round else QPointF(self.width() / 2, self.height() / 2)
        corner = QRectF(rect).center() - middle
        painter.translate(round(corner.x() * self._dpr) / self._dpr,
                          round(corner.y() * self._dpr) / self._dpr)
        self._paint_label(painter)


class Picture(QWidget):
    """The desktop of a card, with the label on it."""

    def __init__(self, label, parent):
        super().__init__(parent)
        self.label = label
        self._fits = None       # what the label was fitted to
        self.setAttribute(Qt.WA_OpaquePaintEvent)       # nothing behind it is painted for it
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)

    def fit(self):
        """The label as large as the picture takes, the three round ones all the same size. Whether it was
        started again for that: it is empty then. One that fits already goes on (#409)."""
        label, style = self.label, self.label.picture_style
        room = min(self.width(), self.height()) if style.round else 0.92 * self.width()
        base = round(label._base_px() / label.scale(), 3)       # the text size, whatever the label's scale
        fits = (style, room, base)
        if fits == self._fits:
            return False
        self._fits = fits
        if style.round:
            full = DIAMETER_EM * base * reach(1.0)
        else:
            label.picture_scale = 1.0
            label.record()
            full = label.width()
        label.picture_scale = max(0.05, room / full)
        label.record()
        return True

    def paintEvent(self, event):    # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), qcolor(tokens.STYLE_PICTURE_BACKGROUND))
        self.label.paint_into(painter, self.rect())
        painter.end()


class StyleCards(QWidget):
    valueChanged = Signal(object)

    def __init__(self, options, value=None, parent=None, compositor=True):
        """options: (value, title, description) triples, the values names of STYLES."""
        super().__init__(parent)
        self._options = list(options)
        self.compositor = compositor    # False: the pictures show what a label without ripples does
        self._custom = None             # the parts the user combined, shown in the chosen card
        self._ms = 0.0                  # the pictures' own time: it stands still while they do
        self._level_due = 0.0           # when, in that time, the next level comes
        self._clock, self._beaten_at = time.perf_counter, None
        self._cards = []                # where each card is
        self._index = -1
        self.setFocusPolicy(Qt.StrongFocus)
        policy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.pictures = [Picture(PaintedLabel(STYLES.get(v, BAR), self._time, compositor), self)
                         for v, _title, _text in self._options]
        for picture in self.pictures:       # they are windows: they go when the cards go
            label = picture.label
            self.destroyed.connect(lambda *_, gone=label: _delete_later(gone))
        self._timer = ScreenBeat(self)
        self._timer.timeout.connect(self._beat)
        self._speech = None
        values = self.options()
        self.set_value(value if value in values else values[0])

    # -- the choice ----------------------------------------------------------------------------

    def options(self):
        return [value for value, _title, _text in self._options]

    def value(self):
        return self._options[self._index][0]

    def title(self):
        """The name of the chosen style, as its card says it."""
        return self._options[self._index][1]

    def set_value(self, value):
        self._select(value)

    def set_custom(self, style):
        """The LabelStyle the user put together (None: the chosen style as it is). The chosen card
        shows it."""
        if style != self._custom:
            self._custom = style
            self._restyle()

    def _select(self, value):
        if value not in self.options():
            return
        index = self.options().index(value)
        if index == self._index:
            return
        self._index = index
        self._custom = None             # what was combined belonged to the card before
        _value, title, text = self._options[index]
        self.setAccessibleDescription(f'{title}. {text}')
        self._restyle()
        self.update()
        self.valueChanged.emit(value)

    def _restyle(self):
        for i, ((value, _title, _text), picture) in enumerate(zip(self._options, self.pictures)):
            style = STYLES.get(value, BAR)
            if i == self._index and self._custom is not None:
                style = self._custom
            if picture.label.picture_style != style:
                picture.label.picture_style = style
                if self._cards:
                    picture.fit()
                    self._catch_up(picture.label)
                picture.update()

    def mousePressEvent(self, event):   # noqa: N802
        point = event.position().toPoint()
        for i, card in enumerate(self._cards):
            if card.contains(point) and event.button() == Qt.LeftButton:
                self._select(self._options[i][0])
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):     # noqa: N802
        last = len(self._options) - 1
        step = {Qt.Key_Left: self._index - 1, Qt.Key_Up: self._index - 1,
                Qt.Key_Right: self._index + 1, Qt.Key_Down: self._index + 1,
                Qt.Key_Home: 0, Qt.Key_End: last}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
            return
        self._select(self._options[max(0, min(last, step))][0])

    def focusInEvent(self, event):      # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event):     # noqa: N802
        super().focusOutEvent(event)
        self.update()

    # -- the pictures move ---------------------------------------------------------------------

    def _time(self):
        return self._ms / 1000

    def moving(self):
        return self._timer.isActive()

    def _beat(self):
        """A frame of the screen (#407). Nothing while the window is minimised."""
        now = self._clock()
        gone = 0.0 if self._beaten_at is None else (now - self._beaten_at) * 1000
        self._beaten_at = now
        if not self.window().isMinimized():
            self.step(min(gone, LONGEST_MS))

    def step(self, ms=LEVEL_MS):
        """`ms` later. The bars follow the speech, a level at a time; a ripple is on its way in every
        frame. A card scrolled out of sight is not painted by Qt."""
        self._ms += ms
        heard = False
        while self._level_due <= self._ms:
            self._hear_next()
            heard = True
        for picture in self.pictures:
            if heard or picture.label.face().rippling():
                picture.update()

    def _hear_next(self):
        self._level_due += LEVEL_MS
        level = next(self._speech)
        for picture in self.pictures:
            picture.label.hear(level)

    def _fill(self):
        """Fit the labels to their pictures. Those that started again for it hear the first words, so that
        none is empty; the others go on from where they are. Only the wave remembers the old levels: a
        spectrum, a ripple and a ring have forgotten them after a few, so they hear the last ones only."""
        started = [picture.label for picture in self.pictures if picture.fit()]
        if not started:
            return
        speech = stressed_speech_stream(SPEECH_SEED)
        for n, level in enumerate(islice(speech, WAVE_PEAKS + STILL_AFTER)):
            self._ms = self._level_due
            self._level_due += LEVEL_MS
            for label in started:
                if n < WAVE_PEAKS:
                    label.push_level(level)
                else:
                    label.hear(level)
        self._speech = speech

    def _catch_up(self, label):
        """A label that has just changed its style does not start from an empty picture."""
        for level, _ in zip(stressed_speech_stream(SPEECH_SEED), range(STILL_AFTER)):
            label.hear(level)

    def showEvent(self, event):         # noqa: N802
        super().showEvent(event)
        self._fill()
        self._move_or_stand()

    def event(self, event):             # noqa: N802
        done = super().event(event)
        # (a child hears its window come and go by these two; ActivationChange stays at the window)
        if (event.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate)
                and hasattr(self, '_timer')):
            self._move_or_stand()
        return done

    def _move_or_stand(self):
        """Run the timer while the cards are shown in the active window and motion is wanted."""
        if self.isVisible() and self.isActiveWindow() and not motion.motion_reduced():
            if not self._timer.isActive():
                self._beaten_at = None
                self._timer.start()
        else:
            self._timer.stop()

    def hideEvent(self, event):         # noqa: N802
        super().hideEvent(event)
        self._timer.stop()

    # -- laying out and painting the cards -------------------------------------------------------

    def _metrics(self):
        em = max(1, self.fontInfo().pixelSize())
        return (px(tokens.STYLE_CARD_PADDING_EM, em), px(tokens.STYLE_CARD_GAP_EM, em),
                px(tokens.STYLE_PICTURE_HEIGHT_EM, em), px(tokens.STYLE_CARD_MIN_WIDTH_EM, em))

    def _title_font(self):
        font = self.font()
        font.setBold(True)
        return font

    def _columns(self, width):
        _padding, gap, _height, least = self._metrics()
        for columns in (4, 2):
            if width >= columns * least + (columns - 1) * gap:
                return columns
        return 1

    def _card_height(self, width):
        padding, _gap, picture, _least = self._metrics()
        inner = QRect(0, 0, max(1, width - 2 * padding), 10 ** 4)
        text = max(QFontMetrics(self.font()).boundingRect(inner, Qt.TextWordWrap, text).height()
                   for _value, _title, text in self._options)
        return round(4 * padding + QFontMetrics(self._title_font()).height() + picture + text)

    def heightForWidth(self, width):    # noqa: N802
        _padding, gap, _picture, _least = self._metrics()
        columns = self._columns(width)
        rows = -(-len(self._options) // columns)
        card = (width - (columns - 1) * gap) // columns
        return rows * self._card_height(card) + (rows - 1) * gap

    def sizeHint(self):                 # noqa: N802
        _padding, gap, _picture, least = self._metrics()
        width = 4 * least + 3 * gap
        return QSize(width, self.heightForWidth(width))

    def minimumSizeHint(self):          # noqa: N802
        least = self._metrics()[3]
        return QSize(least, min(self.heightForWidth(least), self.sizeHint().height()))

    def resizeEvent(self, event):       # noqa: N802
        super().resizeEvent(event)
        self._lay_out()

    def changeEvent(self, event):       # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.FontChange and hasattr(self, '_timer'):
            self.updateGeometry()
            self._lay_out()

    def _lay_out(self):
        padding, gap, picture_height, _least = self._metrics()
        columns = self._columns(self.width())
        width = (self.width() - (columns - 1) * gap) // columns
        height = self._card_height(width)
        title = QFontMetrics(self._title_font()).height()
        self._cards = []
        for i, picture in enumerate(self.pictures):
            row, column = divmod(i, columns)
            card = QRect(column * (width + gap), row * (height + gap), width, height)
            self._cards.append(card)
            picture.setGeometry(card.left() + padding, card.top() + 2 * padding + title,
                                max(1, width - 2 * padding), picture_height)
        if self.isVisible():
            self._fill()

    def paintEvent(self, event):        # noqa: N802
        padding, _gap, picture_height, _least = self._metrics()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setOpacity(1.0 if self.isEnabled() else tokens.LABEL_DELETE_OPACITY)
        radius = scaled(tokens.RADIUS_PX, max(1, self.fontInfo().pixelSize()))
        title_height = QFontMetrics(self._title_font()).height()
        for i, (card, (_value, title, text)) in enumerate(zip(self._cards, self._options)):
            chosen = i == self._index
            colour = tokens.PRIMARY if chosen else tokens.BORDER
            if chosen and self.hasFocus():
                colour = tokens.PRIMARY_FOCUS
            pen = 2 if chosen else 1
            painter.setPen(QPen(qcolor(colour), pen))
            painter.setBrush(qcolor(tokens.PAGE_BACKGROUND))
            painter.drawRoundedRect(QRectF(card).adjusted(pen / 2, pen / 2, -pen / 2, -pen / 2),
                                    radius, radius)
            inner = card.adjusted(padding, padding, -padding, -padding)
            painter.setPen(qcolor(tokens.TEXT))
            painter.setFont(self._title_font())
            painter.drawText(inner, Qt.AlignLeft | Qt.AlignTop, title)
            painter.setFont(self.font())
            painter.setPen(qcolor(tokens.HINT_TEXT))
            inner.setTop(card.top() + 3 * padding + title_height + picture_height)
            painter.drawText(inner, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, text)
        painter.end()
