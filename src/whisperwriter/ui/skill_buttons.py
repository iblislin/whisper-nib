# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The button group of 「安裝到 Claude Code」 (#128): one `ui buttons` group in Settings > API.

- **Left, the state's main action**, its version in the text: 「安裝到 Claude Code」 (nothing there,
  or the state is not known yet), 「已安裝 0.3.1（最新）」 (disabled), 「更新 skill（0.3.0 →
  0.3.1）」, 「降級 skill（0.3.2 → 0.3.1）」 (the installed one is newer than this app's), 「還原
  skill（0.3.1）」 (the installed one is this version, but edited). The tooltip says what the
  button does now, and which files were edited.
- **Right, an icon-only red trash button**, there only while a skill is installed: tooltip and
  accessible name 「從 Claude Code 移除」. It is a button of its own, not the left one turned
  into 「移除」: with an update on offer both actions are needed, and a button that changes under
  the pointer right after an install invites a second click that removes what was just put in.

The state is read by `skill_install.inspect` on a worker thread, never on the GUI thread: when the
group is shown (the API settings come into view: no start-up check, no pop-up, no automatic
update) and again after an install, an update or a removal (`changed()`). The worker reports on a
`WorkerRelay` (pyside-pitfalls rule 3). Until it has answered the group shows the plain install
text, and the click handlers look at the folder again when they act, so a state that went stale
cannot make them do the wrong thing.

The group is built once; a state change updates the two buttons in place (text, icon, enabled,
visibility), nothing is created on a revisit (ui-design.md, 'Pages are built once').
"""
import threading

from PySide6.QtCore import QEvent, QSize
from PySide6.QtWidgets import QPushButton, QSizePolicy

from whisperwriter import icons, skill_install
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Buttons
from whisperwriter.ui import theme
from whisperwriter.ui.stylesheet import ICON_ONLY, RED_VARIANT, VARIANT
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

CONTEXT = 'setting_actions:install_server_skill'
MAIN_BUTTON = 'install_server_skill_button'
REMOVE_BUTTON = 'remove_server_skill_button'
STATE_UNKNOWN = 'reading'               # `state()` while nothing has been read yet

INSTALL_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Install for Claude Code')
INSTALL_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    "Copy the server setup skill into Claude Code's skills folder. Then you can ask Claude Code "
    'to set up a WhisperNib server for you.')
CURRENT_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill',
                                 'Installed {version} (up to date)')
CURRENT_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    "The skill in Claude Code is the one this app comes with, so there is nothing to update. "
    'To put it back from scratch, remove it with the trash button and install it again.')
RESTORE_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Restore skill ({version})')
RESTORE_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The skill in Claude Code is this version but its files were changed. Put the original back; '
    'your copy is kept in a backup folder.')
UPDATE_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill',
                                'Update skill ({old} → {new})')
UPDATE_SAME_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill',
                                     'Update skill ({version}, other files)')
UPDATE_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    "Replace the skill in Claude Code with the one this app comes with. A server that is already "
    'running is not updated by this.')
UPDATE_UNKNOWN_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Nothing records which version the skill in Claude Code is or whether it was changed (it was '
    'installed by an earlier WhisperNib, or by hand). Replace it with the one this app comes '
    'with; your copy is kept in a backup folder.')
DOWNGRADE_TEXT = QT_TRANSLATE_NOOP('setting_actions:install_server_skill',
                                   'Downgrade skill ({old} → {new})')
DOWNGRADE_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The skill in Claude Code is newer than the one this app comes with. Installing this one '
    'replaces it with an older version.')
EDITED_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Its files were changed after it was installed ({count}); your copy is kept in a backup '
    'folder.')
REMOVE_TIP = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Remove from Claude Code')
DEV_VERSION = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'dev build')
UNKNOWN_VERSION = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'unknown')


def tr(text):
    return translate(CONTEXT, text)


def version_text(version, unknown=False):
    """How a version reads in a button: the version, 「dev build」 for a build without one, and
    「unknown」 for an installed copy that does not say."""
    if version:
        return version
    return tr(UNKNOWN_VERSION) if unknown else tr(DEV_VERSION)


def main_look(inspection, install_tip=None, update_tip=None):
    """(text, enabled, icon name, tooltip) of the left button for what was read; None reads as
    nothing installed (the plain install text is what shows until the answer is in).
    `install_tip` / `update_tip` are the skill's own tooltips, already translated (#68: the
    training skill); None: the server setup skill's."""
    install_tip = install_tip if install_tip is not None else tr(INSTALL_TIP)
    update_tip = update_tip if update_tip is not None else tr(UPDATE_TIP)
    if inspection is None or inspection.state == skill_install.NOT_INSTALLED:
        return tr(INSTALL_TEXT), True, 'plus', install_tip
    new = version_text(inspection.app_version)
    note = ''
    if inspection.edited and inspection.state != skill_install.UNKNOWN:
        note = ' ' + tr(EDITED_TIP).format(count=len(inspection.touched()))
    if inspection.state == skill_install.CURRENT:
        if not inspection.edited:
            return (tr(CURRENT_TEXT).format(version=version_text(inspection.installed_version)),
                    False, 'check', tr(CURRENT_TIP))
        return (tr(RESTORE_TEXT).format(version=version_text(inspection.installed_version)), True,
                'arrows-clockwise', tr(RESTORE_TIP) + note)
    old = version_text(inspection.installed_version, unknown=True)
    if inspection.state == skill_install.NEWER:
        return (tr(DOWNGRADE_TEXT).format(old=old, new=new), True, 'arrow-down',
                tr(DOWNGRADE_TIP) + note)
    if inspection.state == skill_install.UNKNOWN:
        return (tr(UPDATE_TEXT).format(old=old, new=new), True, 'arrows-clockwise',
                tr(UPDATE_UNKNOWN_TIP))
    text = (tr(UPDATE_SAME_TEXT).format(version=new) if inspection.same_version
            else tr(UPDATE_TEXT).format(old=old, new=new))
    return text, True, 'arrows-clockwise', update_tip + note


class SkillButtons(Buttons):
    """The group. `on_main()` and `on_remove()` are called by the buttons (they look at the
    folder themselves); `reader()` returns an Inspection and runs on a worker thread; call
    `changed()` after the folder was written.

    `tips` is a callable returning (install tooltip, update tooltip), translated, for a skill
    other than the server one (#68), asked again at every `apply` so the language in force is
    used; `names` the two buttons' object names (default MAIN_BUTTON, REMOVE_BUTTON)."""

    def __init__(self, on_main, on_remove, reader, parent=None, tips=None,
                 names=(MAIN_BUTTON, REMOVE_BUTTON), log_name='server skill'):
        super().__init__(parent)
        self._reader = reader
        self._tips = tips
        self._log_name = log_name
        self.inspection = None
        self._busy = False
        self._again = False
        self._relay = WorkerRelay()         # no parent; the worker holds it too (rule 3)
        self._relay.ready.connect(self._answered)
        self.main_button = QPushButton(tr(INSTALL_TEXT))
        self.main_button.setObjectName(names[0])
        self.main_button.setAutoDefault(False)
        self.main_button.clicked.connect(lambda _checked=False: on_main())
        self.remove_button = QPushButton()
        self.remove_button.setObjectName(names[1])
        self.remove_button.setAutoDefault(False)
        self.remove_button.setProperty(VARIANT, RED_VARIANT)
        self.remove_button.setProperty(ICON_ONLY, 'true')
        self.remove_button.setAccessibleName(tr(REMOVE_TIP))
        self.remove_button.setToolTip(tr(REMOVE_TIP))
        self.remove_button.clicked.connect(lambda _checked=False: on_remove())
        # one box size in the group: the Chinese label makes the left button the taller one
        for button in (self.main_button, self.remove_button):
            button.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Expanding)
        self.add_button(self.main_button)
        self.add_button(self.remove_button)
        self._icon = 'plus'
        self.apply(None)

    # the state -----------------------------------------------------------------------------
    def state(self):
        """The state shown: STATE_UNKNOWN until the first answer, else the inspection's."""
        return STATE_UNKNOWN if self.inspection is None else self.inspection.state

    def apply(self, inspection):
        """Show `inspection` (None: not read yet) in place: text, icon, enabled, tooltip and the
        trash button's presence."""
        self.inspection = inspection
        install_tip, update_tip = self._tips() if self._tips is not None else (None, None)
        text, enabled, self._icon, tip = main_look(inspection, install_tip, update_tip)
        self.main_button.setText(text)
        self.main_button.setEnabled(enabled)
        self.main_button.setToolTip(tip)
        self.main_button.setAccessibleDescription(tip)
        installed = inspection is not None and inspection.installed
        self.set_visible(self.remove_button, installed)
        self.render_icons()

    def refresh(self):
        """Read the folder again on a worker thread; the group shows the answer when it is in.
        A read that is still running is not doubled: it is repeated once when it ends."""
        if self._busy:
            self._again = True
            return
        self._busy = True
        threading.Thread(target=self._work, args=(self._relay, self._reader),
                         name='skill-inspect', daemon=True).start()

    def changed(self):
        """The folder was written: forget what was read (the plain text shows) and read again."""
        self.apply(None)
        self.refresh()

    def busy(self):
        return self._busy

    @staticmethod
    def _work(relay, reader):               # worker thread: touches no Qt object but the relay
        try:
            result = (reader(), None)
        except Exception as error:          # reported on stdout by _answered; the text stays plain
            result = (None, error)
        relay.ready.emit(result)

    def _answered(self, result):
        self._busy = False
        inspection, error = result
        if error is not None:
            print(f'settings: {self._log_name}: could not read the installed skill: {error}')
        self.apply(inspection)
        if self._again:
            self._again = False
            self.refresh()

    # icons ---------------------------------------------------------------------------------
    def render_icons(self, dpr=None):
        """The icons at the pixel ratio of the screen (the weight follows the physical size)."""
        side = max(1, self.main_button.fontInfo().pixelSize())
        ratio = self.devicePixelRatioF() if dpr is None else dpr
        self.main_button.setIconSize(QSize(side, side))
        self.main_button.setIcon(icons.icon(self._icon, side, qcolor(theme.BUTTON_TEXT), ratio))
        self.remove_button.setIconSize(QSize(side, side))
        self.remove_button.setIcon(
            icons.icon('trash', side, qcolor(theme.BUTTON_TEXT_INVERTED), ratio))

    def showEvent(self, event):
        """The API settings come into view: the icons are drawn for this screen and the folder is
        read again (on a worker thread)."""
        super().showEvent(event)
        self.render_icons()
        self.refresh()

    def event(self, event):
        if event.type() == QEvent.DevicePixelRatioChange:
            self.render_icons()
        return super().event(event)
