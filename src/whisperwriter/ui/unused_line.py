# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The quiet line about model files that nobody uses any more (#309), on the 「狀態」 page and under the
model list:

    r6 的模型已經 30 天沒有使用，佔 874 MB。
    [刪除] [保留]                         for several: [刪除 3 個模型（2.4 GB）]

A grey message with grey buttons, no dialog; it takes no place while there is nothing to say. The files it speaks of are
its tooltip. After 「刪除」 it says what was freed, until the page is left. The state, and everything
that looks at the disk, is `unused_models.UnusedModels`; both pages show the same one.
"""
from fomantic_qt.contrib.download import format_size
from shiboken6 import isValid

from whisperwriter import model_use
from whisperwriter import models
from whisperwriter import unused_models
from whisperwriter.i18n import translate
from whisperwriter.ui.widgets.buttons import Button
from whisperwriter.ui.widgets.message import Message


def file_name(item):
    """The name that the model list shows for the file of `item`."""
    spec = item.spec
    if models.is_adapter(spec):
        name = translate('model_list', '{round} live preview').format(round=spec.round)
    elif isinstance(spec, models.ModelAsset):
        name = models.short_name(spec)
    else:
        name = spec.name
    if item.kind == model_use.PART:
        return translate('unused_line', '{name} (not finished)').format(name=name)
    return name


class UnusedLine(Message):
    """`set_source(unused)` connects it; the page calls `shown()` and `left()`."""

    def __init__(self, parent=None):
        super().__init__(None, '', variant=None, parent=parent)
        self.setObjectName('unused_models_line')
        self.source = None
        self._said = None                       # (text, tooltip, variant) as last set
        # grey, for a quiet line; red is for the trash buttons of the list. Its text: refresh
        self.delete_button = Button('')
        self.delete_button.setObjectName('unused_models_delete')
        self.delete_button.clicked.connect(self._delete)
        self.keep_button = Button(translate('unused_line', 'Keep'))
        self.keep_button.setObjectName('unused_models_keep')
        self.keep_button.clicked.connect(self._keep)
        for button in (self.delete_button, self.keep_button):
            button.setAutoDefault(False)
            self.add_action(button)
        self.hide()

    def set_source(self, source):
        """The unused_models.UnusedModels, or None."""
        if self.source is source:
            return
        if self.source is not None:
            self.source.changed.disconnect(self.refresh)
            self.source.outdated.disconnect(self._look_if_shown)
        self.source = source
        if source is not None:
            source.changed.connect(self.refresh)
            source.outdated.connect(self._look_if_shown)
        self._look_if_shown()

    def shown(self):
        """The page of the line came into view (its showEvent, which must not raise)."""
        if self.source is not None and isValid(self.source):
            self.source.look()

    def left(self):
        """It is out of view (its hideEvent, also while the window is torn down)."""
        if self.source is not None and isValid(self.source):
            self.source.leave()

    def _look_if_shown(self):
        self.refresh()                          # a download that began takes its file out
        page = self.parentWidget()
        if self.source is not None and page is not None and page.isVisible():
            self.source.look()

    def refresh(self):
        """Say what the source has now, from memory."""
        source = self.source
        done, items = (source.done, source.items()) if source is not None else (None, [])
        if done is not None:
            self._say(unused_models.done_text(done), '', 'warning' if done.failed else 'positive')
        elif items:
            self._say(unused_models.line_text(items), '\n'.join(
                f'• {file_name(item)}: {format_size(item.size)}' for item in items), None)
            text = unused_models.delete_text(items)
            if self.delete_button.text() != text:
                self.delete_button.setText(text)
        else:
            self.hide()
            return
        self.actions_widget.setVisible(done is None)
        self.refresh_buttons()
        self.show()

    def refresh_buttons(self):
        """「刪除」 waits while the hashing thread has one of the files open."""
        source = self.source
        if source is None or source.done is not None or not source.items():
            return
        checking = source.checking()
        self.delete_button.setEnabled(not checking)
        self.delete_button.setToolTip(
            translate('model_list', 'The file is being checked.') if checking else '')

    def _say(self, text, tip, variant):
        if (text, tip, variant) == self._said:      # a message restyles for every setter
            return
        self._said = (text, tip, variant)
        self.set_variant(variant)
        self.setText(text)
        self.setToolTip(tip)

    def _delete(self):
        self.source.delete()

    def _keep(self):
        self.source.keep()
