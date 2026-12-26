# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`live_animation(owner)` and `while_alive(owner, function)`: an animation that is never freed inside
its own tick.

`QVariantAnimation(self)` dies with its widget, at once. Python's cycle collector can free a window
that only a reference cycle refers to at the first instruction of ANY Python function (CPython runs a
pass that is due there; measured with 3.12 and 3.14), and so can a pending call that a worker
thread left (#131). When that function is the slot of an animation, Qt is in the middle of emitting its
`valueChanged`: the slot raises "already deleted", and at the last frame Qt calls `stop()` on the
freed animation (SIGSEGV in QAbstractAnimationPrivate::setState under
QUnifiedTimer::updateAnimationTimers). Nothing the slot does can prevent that: its first line comes
too late. fomantic-qt had the same fault (fixed in its 0.17.0).

So there are two halves, and an animation needs both:

- `live_animation(owner)` makes a FrameAnimation of fomantic-qt (a QVariantAnimation at the pace of the
  owner's screen, `.claude/rules/ui-design.md`) whose parent is not the widget but the owner's
  stage, a small child of the application. Qt deletes the stage with `deleteLater` once the owner is
  destroyed: a moment later, never inside a tick.
- `while_alive(owner, function)` is what to connect to it. It does nothing once the owner's widget is
  destroyed (the animation outlives it for that moment) and stops the animation then; otherwise it
  keeps the window for the time of the call. It refers to a method weakly, as PySide's own
  connection does: the application keeps the stage, and must not keep the owner through it.

`animations_of(owner)` lists them; `owner.findChildren(QVariantAnimation)` does not find them.

A `QTimer(self)` needs neither for its own safety: Qt does not touch a timer after its `timeout`
(tests/fixtures/animation_gc_probe.py, arm `timer`). A QPropertyAnimation, a pause or an animation
group would need the same as a QVariantAnimation: Qt goes on with them after the slot in the same way.

tests/test_live_animation.py fails on an animation made or connected in any other way in src/.
"""
import weakref

import shiboken6
from fomantic_qt.frames import FrameAnimation
from PySide6.QtCore import QAbstractAnimation, QCoreApplication, QObject
from PySide6.QtWidgets import QWidget

_STAGE = '_live_animation_stage'


def _stage(owner):
    """The parent of `owner`'s animations. The application keeps it and its children, so no child
    may refer to the owner with a strong reference."""
    stage = owner.__dict__.get(_STAGE)
    if stage is None:
        stage = QObject(QCoreApplication.instance())
        setattr(owner, _STAGE, stage)
        # Straight to the C++ slot, so no Python runs while the owner is torn down. The stage has a
        # parent, so Qt owns it and its wrapper never deletes it a second time (#131).
        owner.destroyed.connect(stage.deleteLater)
    return stage


def live_animation(owner):
    """A new animation for `owner` (a widget, or a QObject below one), at the pace of its screen (#407);
    connect its signals through `while_alive` only."""
    return FrameAnimation(owner, _stage(owner))


def animations_of(owner):
    """The animations `live_animation` made for `owner`."""
    stage = owner.__dict__.get(_STAGE)
    if stage is None or not shiboken6.isValid(stage):
        return []
    return [child for child in stage.children() if isinstance(child, QAbstractAnimation)]


class _Slot(QObject):
    """What `while_alive` connects: a child of the stage, so Qt ends the connection with it.

    A QObject and its method, not a closure. For each sender that dies PySide 6.12 looks through all
    connections of the process to plain Python functions; a method of a QObject is not among them
    (measured 2026-12-23: 20,000 animations deleted in 7.5 s with a closure each, 0.13 s with a
    method)."""

    def __init__(self, owner, function):
        super().__init__(_stage(owner))
        widget = owner
        while not isinstance(widget, QWidget) and widget.parent() is not None:
            widget = widget.parent()
        self._top_of = QWidget.window if isinstance(widget, QWidget) else QObject.parent
        self._widget = weakref.ref(widget)
        self._self = None
        if hasattr(function, '__func__'):
            self._self, function = weakref.ref(function.__self__), function.__func__
        self._function = function

    def slot(self, *args):
        alive = self._widget()
        try:            # no isValid() first: the collector can run between the two
            window = None if alive is None else self._top_of(alive)     # noqa: F841 - held to the end
        except RuntimeError:
            alive = None
        if alive is None:
            if shiboken6.isValid(self):
                _stop_all(self.parent())
        elif self._self is None:
            self._function(*args)
        elif (this := self._self()) is not None:
            self._function(this, *args)


def while_alive(owner, function):
    """The slot that calls `function` with the signal's arguments for as long as `owner` lives."""
    return _Slot(owner, function).slot


def _stop_all(stage):
    """The owner is gone and Qt deletes its animations when the event loop next runs: until then
    they must not go on."""
    if shiboken6.isValid(stage):
        for child in stage.children():
            if isinstance(child, QAbstractAnimation):
                child.stop()
