# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Buttons that sit beside a setting's control and DO something, drawn from the generic field
metadata `ui(action='<name>')` (rc.6 item 14): the settings window never names a setting, it
only asks `attach(name, field)` for the action the field declares.

    preview_sound   「試聽」 (Phosphor `play`): plays the completion chime once. The button does
                    not touch the setting's value; when the sound cannot be played the reason
                    shows under the setting (the field's hint) and goes away on the next success.

    preview_status_opacity
                    「預覽」 (Phosphor `eye`, #10): the same label, once, with the opacity the slider
                    shows NOW (applied or not), at the position selected now; same 3 s, same one
                    label as the position preview. Dragging the slider never shows the label.

    preview_status_size
                    「預覽」 (Phosphor `eye`, #487): the same label at the size the slider shows now.
    preview_status_position
                    「預覽」 (Phosphor `eye`, 0.2.1 #34): shows the floating status label in its
                    recording look at the position CURRENTLY selected (applied or not) for
                    STATUS_PREVIEW_MS, then hides it. Changing the selection never shows it and
                    the button never changes the value; a second click restarts the 3 s and
                    moves the one label, it never makes a second. While it shows, the label's
                    wave is a simulated speech waveform (ui.preview_wave, 0.2.1 #45); the real
                    recording never uses that generator.

    preview_box_width
                    「預覽」 (Phosphor `eye`, #254): the same label with the transcript box beside
                    it, holding an invented text, with the width the slider shows now (applied or
                    not); it closes with the label. The other previews show no box.

    download_server_skill
                    「下載伺服器架設 skill」 (Phosphor `download-simple`, #67): saves the server
                    setup skill as a zip, from the app's own files and without network access
                    (skill_export.py), through the platform's save dialog. The button does not touch
                    the setting's value. A written file is confirmed under the setting: 「已匯出到
                    〈檔名〉」, the one line about where a coding agent keeps skills, and a second
                    button 「開啟資料夾」 on a line of its own under the confirmation; a cancel writes nothing and
                    leaves an earlier confirmation as it was; a failure goes through
                    error_log.report and takes the confirmation away (stage 'export' for an
                    OSError; any other exception is the skill inside the installation that could
                    not be read or prepared, stage 'skill', #126, which asks for a report and does
                    not advise another folder). Every outcome is one line on stdout.

    install_server_skill
                    「安裝到 Claude Code」 (#112, #128): a button group (ui/skill_buttons.py), not
                    one button. Left, the main action with the installed version in its text:
                    install, 「更新 skill（0.3.0 → 0.3.1）」, a downgrade, 「還原 skill」 for an
                    edited copy of this version, or a disabled 「已安裝 0.3.1（最新）」; right, an
                    icon-only red trash button 「從 Claude Code 移除」 while a skill is installed.
                    The state is read by skill_install.inspect on a worker thread when the group
                    is shown and again after each write. Copies the same skill straight into
                    Claude Code's skills folder (skill_install.py: `$CLAUDE_CONFIG_DIR/skills/` or
                    `~/.claude/skills/`). A folder already there is only replaced after ONE themed
                    question (update, downgrade, or an edited / unrecorded copy that lists the
                    changed files and says where the backup goes; a running server is not
                    updated); cancelling changes nothing; a success is a themed message with the
                    path, the backup place when there is one and the hint to start a new Claude
                    Code session; a failure leaves the old folder, goes through error_log.report
                    (stage 'export', or 'skill' for anything but an OSError, #126) and says the
                    reason in plain words under the setting. The click looks at the folder again
                    at that moment.

    remove_server_skill
                    The trash button of that group (#128; not an entry of ACTIONS): one question
                    that names the folder and says that a running server, its settings and its
                    keys are not touched; an unedited copy is deleted, an edited one, one with
                    extra files or one nothing records is moved to the backup place instead, a
                    link is removed alone. A failure leaves the folder, goes through
                    error_log.report (stage 'skill-remove') and says the reason under the setting.

    import_connection
                    「匯入連線設定」 (#112): reads a `whispernib-connection.json` that the skill
                    wrote (connection_file.py), through the platform's open dialog, and puts its
                    server URL in the Base URL's control. It only edits the form: nothing is stored
                    before 套用 / 確定. A refused file (not ours, another version, a key named like
                    a credential, a bad address) is a themed message and changes nothing; what the
                    file says about sign-in, and a warning for plain http, show under the setting.

The personal model training skill (#68) has the same download button and install group on the 修正
page (ui/training_skill_row.py): the functions above take `kit=TRAINING_KIT` (a `SkillKit`: the
skill and the texts that differ from the server one's), and `build_skill_group` makes its group.

`ui(action=...)` is one name or a list of names: the first button sits beside the control as
always, the others share one line of their own under it (a flow that wraps), so that three long
buttons never make the page wider than its viewport.

A new action is one entry in ACTIONS: its label and tooltip (English source, translated like
the window's own texts; `context` names their translation context when it is not CONTEXT, for a
word two actions would otherwise translate alike), its Phosphor icon and the function run when
the button is clicked.
"""
import os
from typing import NamedTuple, Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QWidget

from whispernib import connection_file, error_log, skill_export, skill_install
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import dialog_folder
from whispernib.ui.widgets.modal import Modal
from whispernib.ui.tokens import ACTION_GAP_EM, BADGE_BACKGROUND_OPACITY_DEFAULT_PCT, px
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.flow_layout import FlowLayout
from whispernib.ui import skill_buttons
from whispernib.ui.label_scale import SIZE_DEFAULT
from whispernib.ui.label_style import BAR, configured_style, style_from
from whispernib.ui.preview_wave import SpeechFeed
from whispernib.ui.rec_indicator import RecIndicator

CONTEXT = 'setting_actions'
PREVIEW_SOUND = 'preview_sound'
PREVIEW_STATUS_POSITION = 'preview_status_position'
PREVIEW_STATUS_OPACITY = 'preview_status_opacity'
PREVIEW_STATUS_SIZE = 'preview_status_size'
PREVIEW_BOX_WIDTH = 'preview_box_width'
DOWNLOAD_SERVER_SKILL = 'download_server_skill'
INSTALL_SERVER_SKILL = 'install_server_skill'
IMPORT_CONNECTION = 'import_connection'
BASE_URL_PATH = 'model_options.api.base_url'
POSITION_PATH = 'misc.status_position'
PLACE_PATH = 'misc.status_place'
OPACITY_PATH = 'misc.status_opacity'
SIZE_PATH = 'misc.status_size'
BOX_WIDTH_PATH = 'misc.transcript_box_width'
# How long the previewed status label stays (user 2026-12-07: "about 3 seconds").
STATUS_PREVIEW_MS = 3000
# The simulated speech of that preview (#45): a fixed seed, so every preview shows the same wave.
PREVIEW_WAVE_SEED = 0
# The invented text of the box in that preview (#254): long enough for more than one line at 100 %
# on every screen. SAMPLE_CONTEXT is its translation context.
SAMPLE_CONTEXT = 'setting_actions:preview_box_width'
SAMPLE_TEXT = QT_TRANSLATE_NOOP(
    'setting_actions:preview_box_width',
    'This is sample text to show how wide the preview box is. While you speak, what has been said '
    'so far appears here, one sentence after another. A wide box shows long sentences on one line '
    'and covers more of the screen. A narrow box breaks them into several lines and leaves the '
    'sides free, but since it shows at most five lines, the oldest words leave it sooner.')

_chime = None       # one player for every preview; made when the first one is asked for


def preview_chime():
    """The shared Chime of the previews (a Chime owns an AudioPlayer, so it needs the app)."""
    global _chime
    if _chime is None:
        from whispernib.audio_player import Chime
        _chime = Chime()
    return _chime


def run_preview_sound(field):
    """Play the chime; show why it did not play under the field, or clear an old reason."""
    chime = preview_chime()
    if chime.play():
        field.set_hint('')
    else:
        field.set_hint(translate('setting_actions', 'The sound cannot be played: {reason}').format(
            reason=chime.last_error or '?'))


class StatusPreview:
    """The floating label of 「預覽」: ONE RecIndicator of the settings window's own, made when it
    is first needed.

    The program's real indicator (main.py's `rec_indicator`) is not reachable from the settings
    window, and it follows `misc.status_position` as SAVED; a preview has to show an edit that is
    not applied yet. So this one is told the position by the caller instead of reading the
    setting, and is hidden by its own single-shot timer.

    The label's wave is fed a simulated speech waveform (ui.preview_wave) while it is shown, one
    level per recorder block, pushed through the same push_level the real peaks use.
    """

    def __init__(self, duration_ms=STATUS_PREVIEW_MS):
        self.position = None
        self.opacity = BADGE_BACKGROUND_OPACITY_DEFAULT_PCT
        self.style = BAR
        self.box_width = None                     # None: the preview shows no transcript box
        self.place = None                         # {x, y}, for the position `custom` (#254)
        self.size = SIZE_DEFAULT                  # percent (#487)
        self.indicator = RecIndicator(position_source=lambda: self.position,
                                      opacity_source=lambda: self.opacity,
                                      style_source=lambda: self.style,
                                      box_width_source=lambda: self.box_width,
                                      place_source=lambda: self.place,
                                      size_source=lambda: self.size,
                                      transcript_typing_source=lambda: 0)
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)     # the end of the preview stops the wave too
        self.duration_ms = duration_ms
        self.speech = SpeechFeed(self.indicator, PREVIEW_WAVE_SEED)
        self.wave_timer = self.speech.timer

    def show(self, position, opacity=BADGE_BACKGROUND_OPACITY_DEFAULT_PCT, style=BAR,
             box_width=None, place=None, size=SIZE_DEFAULT):
        """Show the label at `position` (a rec_indicator.POSITIONS value, or `custom` at `place`,
        {x, y}) with its background
        `opacity` percent (#10), in `style` (a LabelStyle, #255), and (re)start the timer that hides
        it. The wave starts again from its first level. With `box_width` (percent of the screen's
        width, #254) the transcript box shows too, with an invented text."""
        self.position = position
        self.opacity = opacity
        self.style = style
        self.box_width = box_width
        self.place = place
        self.size = size
        self.indicator.updateStatus('recording')
        self.indicator.set_session_text(
            '' if box_width is None else translate(SAMPLE_CONTEXT, SAMPLE_TEXT))
        self.speech.start()
        self.timer.start(self.duration_ms)

    def hide(self):
        self.timer.stop()
        self.speech.stop()
        self.indicator.set_session_text('')       # closes the box, if one is shown
        self.indicator.hide()


_status_preview = None      # made when the first preview is asked for


def status_preview():
    global _status_preview
    if _status_preview is None:
        _status_preview = StatusPreview()
    return _status_preview


def _selected(field, path, fallback):
    """What the settings window's control for `path` shows now (applied or not), or `fallback()`
    when the field is not in a settings window that has it."""
    setting = getattr(field.window(), 'settings', {}).get(path)
    return setting.value() if setting is not None else fallback()


def _preview_status(field, position, opacity, box_width=None):
    status_preview().show(
        position if position is not None else _selected(field, POSITION_PATH, RecIndicator._configured_position),
        opacity if opacity is not None else _selected(field, OPACITY_PATH, RecIndicator._configured_opacity),
        _shown_style(field), box_width,
        _selected(field, PLACE_PATH, RecIndicator._configured_place),
        _selected(field, SIZE_PATH, RecIndicator._configured_size))


def _shown_style(field):
    """The LabelStyle the settings window shows now (applied or not), else the configured one."""
    shown = getattr(field.window(), 'shown_value', None)
    return style_from(shown) if shown is not None else configured_style()


def run_preview_status_position(field):
    """Show the status label for 3 s at the position the field's control has selected now, with
    the opacity the slider shows now."""
    _preview_status(field, field.control.value(), None)


def run_preview_status_opacity(field):
    """Show the status label for 3 s with the opacity the field's slider shows now, at the
    position selected now."""
    _preview_status(field, None, field.control.value())


def run_preview_status_size(field):
    """Show the status label for 3 s at the size the field's slider shows now (#487)."""
    _preview_status(field, None, None)


def run_preview_box_width(field):
    """Show the status label and the transcript box for 3 s with the width the field's slider
    shows now (#254), at the position and with the opacity selected now."""
    _preview_status(field, None, None, box_width=field.control.value())


# -- download_server_skill (#67) -------------------------------------------------------------
SKILL_CONTEXT = 'setting_actions:download_server_skill'
SKILL_TEXT = QT_TRANSLATE_NOOP('setting_actions:download_server_skill', 'Download the server setup skill')
SKILL_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:download_server_skill',
    'Save the agent skill that sets up a WhisperNib server as a zip file. No network is needed.')
SKILL_CAPTION = QT_TRANSLATE_NOOP('setting_actions:download_server_skill',
                                  'Save the server setup skill')
SKILL_FILTER = QT_TRANSLATE_NOOP('setting_actions:download_server_skill', 'Zip archive (*.zip)')
SKILL_EXPORTED = QT_TRANSLATE_NOOP('setting_actions:download_server_skill', 'Exported to {name}')
SKILL_WHERE = QT_TRANSLATE_NOOP(
    'setting_actions:download_server_skill',
    "Put the unzipped whisper-server-setup folder in your coding agent's skills folder (for "
    'Claude Code: ~/.claude/skills/), then ask it to "set up a WhisperNib server for me".')
SKILL_OPEN_FOLDER = QT_TRANSLATE_NOOP('setting_actions:download_server_skill', 'Open folder')


def _skill_tr(text):
    return translate(SKILL_CONTEXT, text)


class SkillKit(NamedTuple):
    """What differs between two shipped skills in the download button and the install group
    (#68: the personal model training skill on the 修正 page uses the same functions as the
    server setup skill here). Every text is an English source in `context`; the texts the two
    skills share (Cancel, the backup lines, the failure lines ...) stay in SKILL_CONTEXT and
    INSTALL_CONTEXT. `not_updated` is None for a skill that has nothing running to mention.
    `caption` and `where` (the save dialog and the line after a download) are translated in
    `download_context`, every other text in `context`."""
    skill: skill_export.Skill
    log_name: str               # stdout: 'settings: <log_name>: ...'
    object_prefix: str          # object names: download_<p>_open_folder_button, install_<p>_button,
                                # remove_<p>_button ('server_skill' for the server setup skill)
    download_context: str
    caption: str
    where: str
    context: str
    install_tip: str
    update_tip: str
    installed_text: str
    updated_text: str
    remove_question: str
    remove_scope: str
    not_updated: Optional[str] = None

    def tr(self, text):
        return translate(self.context, text)

    def download_tr(self, text):
        return translate(self.download_context, text)

    def tips(self):
        """(install tooltip, update tooltip) in the interface language, for SkillButtons."""
        return self.tr(self.install_tip), self.tr(self.update_tip)


def _skill_kw(kit):
    """The `skill=` argument for skill_export / skill_install (skill_export.skill_kw)."""
    return skill_export.skill_kw(kit.skill)


def _skill_open_folder(field):
    path = getattr(field, 'skill_saved_path', None)
    if path:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def _skill_stage(error):
    """The stage a failure of the skill's export or install is reported under (#126): a disk or
    folder problem is an OSError; anything else is the skill inside this installation that could
    not be read or prepared, and the words for the first one would send the user the wrong way."""
    return error_log.EXPORT if isinstance(error, OSError) else error_log.SKILL


def _skill_feedback(field, path, kit=None):
    """Under the field: what was written and where a coding agent keeps skills, then the button
    that opens the folder on a line of its own (beside the download button it would make the
    action row wider than the English page at the minimum width); nothing for None (a failed
    save). The button is made on the first save and then only shown or hidden. `field` is a
    settings Field, or anything with the same `set_hint` / `add_line` (#68: the 修正 page)."""
    kit = kit or SERVER_KIT
    field.skill_saved_path = path
    line = getattr(field, 'skill_open_line', None)
    if path is None:
        field.set_hint('')
        if line is not None:
            line.hide()
        return
    field.set_hint(_skill_tr(SKILL_EXPORTED).format(name=os.path.basename(path)) + '\n'
                   + kit.download_tr(kit.where))
    if line is None:
        button = Button(_skill_tr(SKILL_OPEN_FOLDER), icon='folder-open')
        button.setObjectName(f'download_{kit.object_prefix}_open_folder_button')
        button.setAutoDefault(False)
        button.clicked.connect(lambda _checked=False: _skill_open_folder(field))
        line = QWidget()
        line.setAttribute(Qt.WA_TranslucentBackground, True)
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(button)
        row.addStretch(1)
        field.add_line(line)
        field.skill_open_line = line
    line.show()


def run_download_server_skill(field, kit=None):
    """Ask where to save (the platform's dialog, in front of the settings window, named after the
    app's version) and write the skill's zip there. `kit`: another skill than the server one."""
    kit = kit or SERVER_KIT
    version = skill_export.app_version()
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    path, _selected_filter = QFileDialog.getSaveFileName(
        host, kit.download_tr(kit.caption),
        dialog_folder.file(skill_export.default_name(version, kit.skill), 'skill_save'),
        _skill_tr(SKILL_FILTER))
    if not path:
        print(f'settings: {kit.log_name}: save cancelled')
        return
    dialog_folder.used('skill_save', path)
    if not os.path.splitext(path)[1]:
        path += '.zip'
    try:
        skill_export.write_zip(path, version, **_skill_kw(kit))
    except Exception as e:      # whatever it was, the user is told and the log keeps it
        print(f'settings: {kit.log_name}: write to {path} failed: {e}')
        _skill_feedback(field, None, kit)
        error_log.report(e, stage=_skill_stage(e))
        return
    print(f'settings: {kit.log_name}: wrote {path}, {os.path.getsize(path)} bytes')
    _skill_feedback(field, path, kit)


# -- install_server_skill (#112) -------------------------------------------------------------
INSTALL_CONTEXT = 'setting_actions:install_server_skill'
INSTALL_TEXT = skill_buttons.INSTALL_TEXT       # the group's own texts live in ui/skill_buttons.py
INSTALL_TIP = skill_buttons.INSTALL_TIP
INSTALL_CANCEL = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Cancel')
# the one question before a replacement (#128): update, downgrade, restore, or a copy that may be edited
UPDATE_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Update the skill')
UPDATE_QUESTION = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Replace the skill in Claude Code with the one in this app ({old} → {new})?\n{path}')
UPDATE_YES = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Update')
DOWNGRADE_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill',
                                    'Install an older skill?')
DOWNGRADE_WARNING = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The skill in Claude Code ({old}) is newer than the one in this app ({new}). This is a '
    'downgrade: the older one takes its place.')
DOWNGRADE_YES = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Downgrade')
RESTORE_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Restore the skill')
RESTORE_QUESTION = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Put the skill of this app ({new}) back in place of the copy in Claude Code?\n{path}')
RESTORE_YES = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Restore')
EDITED_WARNING = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'This copy was changed after it was installed:\n{files}')
UNKNOWN_WARNING = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Nothing records which version this copy is or whether it was changed (it was installed by '
    'an earlier WhisperNib, or by hand), so it may hold your changes.')
FILE_CHANGED = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'changed')
FILE_REMOVED = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'deleted')
FILE_ADDED = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'added')
FILES_MORE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', '… and {count} more')
KEPT_AT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The old folder is not deleted: it is kept in {folder} (a folder named with the date and '
    'time), outside the skills folder, so Claude Code does not load it.')
LINK_WARNING = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'This folder is a link to {target}. Only the link is replaced; {target} and what is in it '
    'are not touched.')
SERVER_NOT_UPDATED = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'A WhisperNib server that is already running is not updated by this: update the server '
    'itself.')
INSTALLED_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Skill installed')
INSTALLED_TEXT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Installed to {path}.\n\nStart a new Claude Code session: it loads the skill when it starts. '
    'Then ask it to "set up a WhisperNib server for me".')
UPDATED_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Skill updated')
UPDATED_TEXT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Updated {path}.\n\nStart a new Claude Code session: it loads the skill when it starts. A '
    'WhisperNib server that is already running is not updated by this.')
BACKUP_KEPT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill', 'The old copy is kept in {path}.')
INSTALLED_LEFTOVER = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The old copy could not be removed and is still in {path}. Delete that folder, or Claude Code '
    'will read it as a second skill.')
INSTALL_FAILED = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Not installed: {reason}')
INSTALL_NO_PERMISSION = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'You are not allowed to write to the skills folder; check its permissions.')
# removing it (#128)
REMOVE_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Remove the skill')
REMOVE_QUESTION = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Remove the server setup skill from Claude Code?\n{path}')
REMOVE_YES = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Remove')
REMOVE_SCOPE = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Only this folder is touched. A WhisperNib server that is running, its settings and its keys '
    'stay as they are.')
REMOVE_KEPT_AT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'So that nothing of yours is lost it is not deleted: it is moved to {folder} (a folder named '
    'with the date and time), outside the skills folder, so Claude Code does not load it.')
REMOVE_LINK = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'This folder is a link to {target}. Only the link is removed; {target} and what is in it are '
    'not touched.')
REMOVED_TITLE = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Skill removed')
REMOVED_DELETED = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Removed {path}.\n\nClaude Code stops offering the skill in a new session.')
REMOVED_MOVED = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Removed {path}. The copy was moved to {backup}.\n\nClaude Code stops offering the skill in a '
    'new session.')
REMOVED_LINK = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'Removed the link {path}. {target} was not touched.\n\nClaude Code stops offering the skill in '
    'a new session.')
REMOVED_ABSENT = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill', 'There was nothing to remove: {path} is not there.')
REMOVED_LEFTOVER = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'A part of it could not be deleted and is still in {path}. Delete that folder by hand.')
REMOVE_FAILED = QT_TRANSLATE_NOOP('setting_actions:install_server_skill', 'Not removed: {reason}')
REMOVE_NO_PERMISSION = QT_TRANSLATE_NOOP(
    'setting_actions:install_server_skill',
    'The folder, or a file in it, is in use or protected. Close Claude Code and any terminal or '
    'editor that has it open, then try again.')
FILES_SHOWN = 8                 # names listed in a question before 「… and N more」

SERVER_KIT = SkillKit(
    skill=skill_export.SERVER, log_name='server skill', object_prefix='server_skill',
    download_context=SKILL_CONTEXT, caption=SKILL_CAPTION, where=SKILL_WHERE,
    context=INSTALL_CONTEXT, install_tip=skill_buttons.INSTALL_TIP,
    update_tip=skill_buttons.UPDATE_TIP, installed_text=INSTALLED_TEXT, updated_text=UPDATED_TEXT,
    remove_question=REMOVE_QUESTION, remove_scope=REMOVE_SCOPE, not_updated=SERVER_NOT_UPDATED)

# -- the personal model training skill (#68), on the 修正 page ----------------------------------
TRAINING_CONTEXT = 'setting_actions:training_skill'
TRAINING_DOWNLOAD_TEXT = QT_TRANSLATE_NOOP('setting_actions:training_skill',
                                           'Download the training skill')
TRAINING_DOWNLOAD_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Save the agent skill that trains a personal model from your corrections as a zip file. No '
    'network is needed.')
TRAINING_CAPTION = QT_TRANSLATE_NOOP('setting_actions:training_skill', 'Save the training skill')
TRAINING_WHERE = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    "Put the unzipped whisper-personal-training folder in your coding agent's skills folder (for "
    'Claude Code: ~/.claude/skills/), then ask it to "train a personal model from my '
    'corrections".')
TRAINING_INSTALL_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    "Copy the personal model training skill into Claude Code's skills folder. Then you can ask "
    'Claude Code to train a model on your own corrections; it checks your data and your GPU first '
    'and asks you where to train.')
TRAINING_UPDATE_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Replace the training skill in Claude Code with the one this app comes with. A model you '
    'trained before is not changed by this.')
TRAINING_INSTALLED_TEXT = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Installed to {path}.\n\nStart a new Claude Code session: it loads the skill when it starts. '
    'Then ask it to "train a personal model from my corrections".')
TRAINING_UPDATED_TEXT = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Updated {path}.\n\nStart a new Claude Code session: it loads the skill when it starts.')
TRAINING_REMOVE_QUESTION = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Remove the personal model training skill from Claude Code?\n{path}')
TRAINING_REMOVE_SCOPE = QT_TRANSLATE_NOOP(
    'setting_actions:training_skill',
    'Only this folder is touched. Your recordings, your corrections and any model you trained '
    'stay as they are.')

TRAINING_KIT = SkillKit(
    skill=skill_export.TRAINING, log_name='training skill', object_prefix='training_skill',
    download_context=TRAINING_CONTEXT, caption=TRAINING_CAPTION, where=TRAINING_WHERE,
    context=TRAINING_CONTEXT, install_tip=TRAINING_INSTALL_TIP, update_tip=TRAINING_UPDATE_TIP,
    installed_text=TRAINING_INSTALLED_TEXT, updated_text=TRAINING_UPDATED_TEXT,
    remove_question=TRAINING_REMOVE_QUESTION, remove_scope=TRAINING_REMOVE_SCOPE)


def _install_tr(text):
    return translate(INSTALL_CONTEXT, text)


def _os_reason(error):
    """An OSError in plain words: what the system said and which path it was about."""
    reason = getattr(error, 'strerror', None) or str(error)
    filename = getattr(error, 'filename', None)
    return f'{reason}: {filename}' if filename else reason


def _skill_changed(field):
    """The folder was written (or a write failed): the group forgets what it read and reads again
    on a worker thread, so its text is the plain one until the answer is in."""
    group = getattr(field, 'skill_buttons', None)
    if group is not None:
        group.changed()


def _files_text(inspection):
    """One `• name (changed|deleted|added)` line per file that differs from the manifest, the
    first FILES_SHOWN of them, then 「… and N more」."""
    rows = ([(n, FILE_CHANGED) for n in inspection.changed]
            + [(n, FILE_REMOVED) for n in inspection.removed]
            + [(n, FILE_ADDED) for n in inspection.added])
    rows.sort()
    lines = [f'• {name} ({_install_tr(word)})' for name, word in rows[:FILES_SHOWN]]
    if len(rows) > FILES_SHOWN:
        lines.append(_install_tr(FILES_MORE).format(count=len(rows) - FILES_SHOWN))
    return '\n'.join(lines)


def _may_hold_edits(inspection):
    """The copy is not proved unedited: it differs from its manifest, or has none to say."""
    return inspection.edited and not inspection.link


def _keeping_lines(inspection, dest, link_text, kept_at):
    """The paragraphs that say what becomes of the folder that is there: a link is only replaced
    or removed (`link_text`), a copy that may hold edits is kept in the backup place (`kept_at`
    says so), and the files an edited copy differs in are listed."""
    if inspection.link:
        return [_install_tr(link_text).format(target=inspection.link_target or '?')]
    if not _may_hold_edits(inspection):
        return []
    lines = []
    if inspection.manifest == skill_install.MANIFEST_OK:
        lines.append(_install_tr(EDITED_WARNING).format(files=_files_text(inspection)))
    else:
        lines.append(_install_tr(UNKNOWN_WARNING))
    lines.append(_install_tr(kept_at).format(folder=skill_install.backups_dir(dest)))
    return lines


def _update_question(inspection, kit=None):
    """(title, text, the primary button) of the one question before a skill that is already there
    is replaced: names the folder and the versions, warns of a downgrade, lists the files of an
    edited copy and says where the old folder goes, and that a running server is not updated
    (the server setup skill; `kit.not_updated` None: no such line)."""
    kit = kit or SERVER_KIT
    new = skill_buttons.version_text(inspection.app_version)
    old = skill_buttons.version_text(inspection.installed_version, unknown=True)
    state = inspection.state
    if state == skill_install.CURRENT:      # only reached for an edited copy: the button restores it
        title, yes = RESTORE_TITLE, RESTORE_YES
        head = _install_tr(RESTORE_QUESTION).format(new=new, path=inspection.path)
    elif state == skill_install.NEWER:
        title, yes = DOWNGRADE_TITLE, DOWNGRADE_YES
        head = _install_tr(UPDATE_QUESTION).format(old=old, new=new, path=inspection.path)
    else:
        title, yes = UPDATE_TITLE, UPDATE_YES
        head = _install_tr(UPDATE_QUESTION).format(old=old, new=new, path=inspection.path)
    parts = [head]
    if state == skill_install.NEWER:
        parts.append(_install_tr(DOWNGRADE_WARNING).format(old=old, new=new))
    parts += _keeping_lines(inspection, inspection.path, LINK_WARNING, KEPT_AT)
    if kit.not_updated:
        parts.append(kit.tr(kit.not_updated))
    return _install_tr(title), '\n\n'.join(parts), _install_tr(yes)


def _skill_failed(field, dest, error, stage, failed_text, no_permission_text, doing, kit=None):
    """A failed install, update or removal: what the log keeps, and the reason in plain words
    under the setting (the folder is as it was)."""
    kit = kit or SERVER_KIT
    print(f'settings: {kit.log_name}: {doing} {dest} failed: {error}')
    if stage == error_log.SKILL:        # not the disk's doing: plain words, not the exception's
        reason = error_log.code_summary(error_log.SKILL_UNREADABLE) + '. ' \
            + error_log.code_advice(error_log.SKILL_UNREADABLE)
    else:
        reason = _os_reason(error)
        if isinstance(error, PermissionError):
            reason += '. ' + _install_tr(no_permission_text)
    _skill_feedback(field, None, kit)   # the line about an earlier download is out of date now
    field.set_hint(_install_tr(failed_text).format(reason=reason))
    error_log.report(error, stage=stage)
    _skill_changed(field)


def run_install_server_skill(field, kit=None):
    """The left button of the group. Looks at the folder NOW (not at what the page showed): put
    the skill there when nothing is; otherwise ask once (update, downgrade, restore of an edited
    copy; an edited copy is listed and kept in the backup place) and replace it. `kit`: another
    skill than the server one (#68)."""
    kit = kit or SERVER_KIT
    kw = _skill_kw(kit)
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    dest = skill_install.target(**kw)
    version = skill_export.app_version()
    try:
        now = skill_install.inspect(version, dest, **kw)
    except Exception as e:      # the folder, or this installation's own skill, could not be read
        _skill_failed(field, dest, e, _skill_stage(e), INSTALL_FAILED, INSTALL_NO_PERMISSION,
                      'install to', kit)
        return
    if now.state == skill_install.CURRENT and not now.edited:
        print(f'settings: {kit.log_name}: already up to date, nothing to do')
        _skill_changed(field)
        return
    if now.installed:
        title, text, yes = _update_question(now, kit)
        if not Modal.confirm(host, title, text, yes=yes, no=_install_tr(INSTALL_CANCEL)):
            print(f'settings: {kit.log_name}: install cancelled, nothing changed')
            return
    try:
        result = skill_install.install(version, dest, **kw)
    except Exception as e:      # whatever it was, the old folder is as it was; say why, keep a record
        _skill_failed(field, dest, e, _skill_stage(e), INSTALL_FAILED, INSTALL_NO_PERMISSION,
                      'install to', kit)
        return
    print(f'settings: {kit.log_name}: installed to {result.path}'
          f'{" (replaced the old folder)" if result.replaced else ""}'
          f'{" (the old one is kept in " + result.backup + ")" if result.backup else ""}')
    _skill_feedback(field, None, kit)
    text = kit.tr(kit.updated_text if result.replaced else kit.installed_text).format(
        path=result.path)
    if result.backup:
        text += '\n\n' + _install_tr(BACKUP_KEPT).format(path=result.backup)
    if result.leftover:
        text += '\n\n' + _install_tr(INSTALLED_LEFTOVER).format(path=result.leftover)
    _skill_changed(field)
    Modal.message(host, _install_tr(UPDATED_TITLE if result.replaced else INSTALLED_TITLE), text)


def run_remove_server_skill(field, kit=None):
    """The trash button of the group. Looks at the folder NOW; asks once, naming the folder and
    saying that a running server, its settings and its keys are not touched (`kit.remove_scope`);
    then removes it: an unedited copy is deleted, an edited one, one with extra files and one
    nothing records are moved to the backup place, a link goes alone."""
    kit = kit or SERVER_KIT
    kw = _skill_kw(kit)
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    dest = skill_install.target(**kw)
    try:
        now = skill_install.inspect(skill_export.app_version(), dest, compare_content=False, **kw)
    except Exception as e:      # the folder could not be read through
        _skill_failed(field, dest, e, error_log.SKILL_REMOVE, REMOVE_FAILED, REMOVE_NO_PERMISSION,
                      'remove', kit)
        return
    if not now.installed:
        print(f'settings: {kit.log_name}: nothing to remove')
        Modal.message(host, _install_tr(REMOVE_TITLE),
                      _install_tr(REMOVED_ABSENT).format(path=dest))
        _skill_changed(field)
        return
    parts = [kit.tr(kit.remove_question).format(path=dest)]
    parts += _keeping_lines(now, dest, REMOVE_LINK, REMOVE_KEPT_AT)
    parts.append(kit.tr(kit.remove_scope))
    if not Modal.confirm(host, _install_tr(REMOVE_TITLE), '\n\n'.join(parts),
                         yes=_install_tr(REMOVE_YES), no=_install_tr(INSTALL_CANCEL), variant='red'):
        print(f'settings: {kit.log_name}: remove cancelled, nothing changed')
        return
    try:
        result = skill_install.remove(dest, **kw)
    except Exception as e:      # the folder is as it was; say why, keep a record
        _skill_failed(field, dest, e, error_log.SKILL_REMOVE, REMOVE_FAILED, REMOVE_NO_PERMISSION,
                      'remove', kit)
        return
    print(f'settings: {kit.log_name}: removed {result.path} ({result.action})')
    _skill_feedback(field, None, kit)
    if result.action == skill_install.MOVED:
        text = _install_tr(REMOVED_MOVED).format(path=result.path, backup=result.backup)
    elif result.action == skill_install.UNLINKED:
        text = _install_tr(REMOVED_LINK).format(path=result.path, target=result.link_target or '?')
    elif result.action == skill_install.ABSENT:
        text = _install_tr(REMOVED_ABSENT).format(path=result.path)
    else:
        text = _install_tr(REMOVED_DELETED).format(path=result.path)
    if result.leftover:
        text += '\n\n' + _install_tr(REMOVED_LEFTOVER).format(path=result.leftover)
    _skill_changed(field)
    Modal.message(host, _install_tr(REMOVED_TITLE), text)


def _build_install_group(name, action, field):
    """The group of 「安裝到 Claude Code」 and the trash button (ui/skill_buttons.py), kept on the
    field as `skill_buttons`."""
    group = skill_buttons.SkillButtons(
        lambda: run_install_server_skill(field), lambda: run_remove_server_skill(field),
        lambda: skill_install.inspect(skill_export.app_version()))
    field.skill_buttons = group
    return group


def build_skill_group(field, kit):
    """The same group for another skill (#68): its own tooltips and object names, the reader on
    the worker thread asks only for that skill (a plain value and a module function: no widget)."""
    skill = kit.skill
    group = skill_buttons.SkillButtons(
        lambda: run_install_server_skill(field, kit), lambda: run_remove_server_skill(field, kit),
        lambda: skill_install.inspect(skill_export.app_version(), skill=skill),
        tips=kit.tips, names=(f'install_{kit.object_prefix}_button',
                              f'remove_{kit.object_prefix}_button'),
        log_name=kit.log_name)
    field.skill_buttons = group
    return group


# -- import_connection (#112) ----------------------------------------------------------------
IMPORT_CONTEXT = 'setting_actions:import_connection'
IMPORT_TEXT = QT_TRANSLATE_NOOP('setting_actions:import_connection', 'Import connection')
IMPORT_TIP = QT_TRANSLATE_NOOP(
    'setting_actions:import_connection',
    'Read the connection file that the server setup skill wrote (whispernib-connection.json) and '
    'fill in the Base URL from it. The file never holds a key, and nothing is saved until you '
    'press Apply.')
IMPORT_CAPTION = QT_TRANSLATE_NOOP('setting_actions:import_connection', 'Import connection settings')
IMPORT_FILTER = QT_TRANSLATE_NOOP('setting_actions:import_connection', 'Connection file (*.json)')
IMPORT_REFUSED_TITLE = QT_TRANSLATE_NOOP('setting_actions:import_connection',
                                         'This file was not imported')
IMPORT_UNREADABLE = QT_TRANSLATE_NOOP('setting_actions:import_connection',
                                      'The file could not be read: {reason}')
IMPORT_ERRORS = {
    connection_file.UNREADABLE: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'This is not a WhisperNib connection file: it is not a JSON file that this program can read.'),
    connection_file.NOT_OURS: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'This is not a WhisperNib connection file: its "format" is not "whispernib-connection".'),
    connection_file.VERSION_MISMATCH: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'This connection file has version {detail}, and this program reads version {supported} '
        'only. Update WhisperNib, or ask the skill for a new file.'),
    connection_file.SECRET: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'This file has an entry named "{detail}". A connection file must never carry a key, '
        'token, secret or password, so nothing was imported. Delete the file, and enter the key '
        'in the settings yourself.'),
    connection_file.BAD_FIELD: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'The file has no valid "{detail}", so nothing was imported.'),
    connection_file.BAD_URL: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'The server address in the file is not a web address (http:// or https://): {detail}'),
    connection_file.URL_CREDENTIALS: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'The server address in the file holds a user name or password, so nothing was imported.'),
    connection_file.INSECURE: QT_TRANSLATE_NOOP(
        'setting_actions:import_connection',
        'The server address uses plain http to {detail}, which is not this computer or your local '
        'network. Only https is accepted for it.'),
}
IMPORTED = QT_TRANSLATE_NOOP('setting_actions:import_connection',
                             'Imported {name}: the Base URL is now {url}. Press Apply or OK to save it.')
IMPORTED_SIGN_IN = QT_TRANSLATE_NOOP(
    'setting_actions:import_connection',
    'This server has sign-in: use "Sign in" under Account after you apply.')
IMPORTED_NO_SIGN_IN = QT_TRANSLATE_NOOP(
    'setting_actions:import_connection',
    'This server has no sign-in: enter an API key below if it asks for one; a server of your '
    'own without authentication needs none, so leave it empty.')
IMPORTED_HTTP = QT_TRANSLATE_NOOP(
    'setting_actions:import_connection',
    'Warning: this address uses plain http, so the recordings and the key are not encrypted on '
    'the way. Use it only on your own network.')


def _import_tr(text):
    return translate(IMPORT_CONTEXT, text)


def import_error_text(error):
    """What a refused connection file says, in the interface language."""
    return _import_tr(IMPORT_ERRORS[error.kind]).format(
        detail=error.detail, supported=connection_file.VERSION)


def imported_hint(connection, name):
    lines = [_import_tr(IMPORTED).format(name=name, url=connection.server_url),
             _import_tr(IMPORTED_SIGN_IN if connection.sign_in else IMPORTED_NO_SIGN_IN)]
    if 'insecure_http' in connection.warnings:
        lines.append(_import_tr(IMPORTED_HTTP))
    return '\n'.join(lines)


def run_import_connection(field):
    """Ask for a connection file (the platform's open dialog) and put its server URL in the Base
    URL's control; the form is edited, never saved."""
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    path, _selected_filter = QFileDialog.getOpenFileName(
        host, _import_tr(IMPORT_CAPTION), dialog_folder.folder('connection_import'),
        _import_tr(IMPORT_FILTER))
    if not path:
        print('settings: connection file: import cancelled')
        return
    dialog_folder.used('connection_import', path)
    try:
        connection = connection_file.load(path)
    except connection_file.ConnectionFileError as e:
        print(f'settings: connection file: {path} refused: {e.kind}')
        Modal.message(host, _import_tr(IMPORT_REFUSED_TITLE), import_error_text(e))
        return
    except OSError as e:
        print(f'settings: connection file: {path} not read: {e}')
        Modal.message(host, _import_tr(IMPORT_REFUSED_TITLE),
                      _import_tr(IMPORT_UNREADABLE).format(reason=_os_reason(e)))
        return
    setting = getattr(host, 'settings', {}).get(BASE_URL_PATH)
    if setting is None:
        return
    setting.set_value(connection.server_url)
    _skill_feedback(field, None)
    field.set_hint(imported_hint(connection, os.path.basename(path)))
    # without query and fragment (#355): some addresses carry a key there
    address = connection.server_url.split('#')[0].split('?')[0]
    print(f'settings: connection file: imported {path}: {address}, '
          f'sign-in {"yes" if connection.sign_in else "no"}')


ACTIONS = {
    PREVIEW_SOUND: {
        'text': QT_TRANSLATE_NOOP('setting_actions', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP('setting_actions', 'Play the sound once'),
        'icon': 'play',
        'run': run_preview_sound,
    },
    PREVIEW_STATUS_POSITION: {
        # not CONTEXT: 「Preview」 is 「試聽」 for the sound and 「預覽」 for a position
        'context': 'setting_actions:preview_status_position',
        'text': QT_TRANSLATE_NOOP('setting_actions:preview_status_position', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP('setting_actions:preview_status_position',
                                     'Show the status window at the selected position for 3 seconds'),
        'icon': 'eye',
        'run': run_preview_status_position,
    },
    PREVIEW_STATUS_OPACITY: {
        'context': 'setting_actions:preview_status_opacity',
        'text': QT_TRANSLATE_NOOP('setting_actions:preview_status_opacity', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP('setting_actions:preview_status_opacity',
                                     'Show the status window for 3 seconds with the selected opacity'),
        'icon': 'eye',
        'run': run_preview_status_opacity,
    },
    PREVIEW_STATUS_SIZE: {
        'context': 'setting_actions:preview_status_size',
        'text': QT_TRANSLATE_NOOP('setting_actions:preview_status_size', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP('setting_actions:preview_status_size',
                                     'Show the status window for 3 seconds with the selected size'),
        'icon': 'eye',
        'run': run_preview_status_size,
    },
    PREVIEW_BOX_WIDTH: {
        'context': 'setting_actions:preview_box_width',
        'text': QT_TRANSLATE_NOOP('setting_actions:preview_box_width', 'Preview'),
        'tooltip': QT_TRANSLATE_NOOP(
            'setting_actions:preview_box_width',
            'Show the status window and the preview box for 3 seconds with the selected width'),
        'icon': 'eye',
        'run': run_preview_box_width,
    },
    DOWNLOAD_SERVER_SKILL: {
        'context': SKILL_CONTEXT,
        'text': SKILL_TEXT,
        'tooltip': SKILL_TIP,
        'icon': 'download-simple',
        'run': run_download_server_skill,
    },
    INSTALL_SERVER_SKILL: {
        'context': INSTALL_CONTEXT,
        'text': INSTALL_TEXT,
        'tooltip': INSTALL_TIP,
        'icon': 'plus',
        'run': run_install_server_skill,
        'build': _build_install_group,      # #128: a group with the trash button, not one button
    },
    IMPORT_CONNECTION: {
        'context': IMPORT_CONTEXT,
        'text': IMPORT_TEXT,
        'tooltip': IMPORT_TIP,
        'icon': 'file-arrow-up',
        'run': run_import_connection,
    },
}


def _button(name, action, field):
    if 'build' in action:
        return action['build'](name, action, field)
    context = action.get('context', CONTEXT)
    button = Button(translate(context, action['text']), icon=action['icon'])
    button.setToolTip(translate(context, action['tooltip']))
    button.setObjectName(f'{name}_button')
    button.clicked.connect(lambda _checked=False: action['run'](field))
    return button


def attach(name, field):
    """Add the button of action `name` to `field`; None for a name nobody defined. `name` may be
    a list of names: the first button sits beside the control, the others on one wrapping line
    under it (the field's `extra_actions`); the first button is returned."""
    if isinstance(name, (list, tuple)):
        if not name:
            return None
        first = attach(name[0], field)
        extra = [(n, ACTIONS[n]) for n in name[1:] if n in ACTIONS]
        if extra:
            line = QWidget()
            line.setAttribute(Qt.WA_TranslucentBackground, True)
            line.setObjectName('extra_actions_line')
            base = max(1, line.fontInfo().pixelSize())
            flow = FlowLayout(line, spacing=px(ACTION_GAP_EM, base))
            field.extra_actions = []
            for n, action in extra:
                button = _button(n, action, field)
                flow.addWidget(button)
                field.extra_actions.append(button)
            field.add_line(line)
        return first
    action = ACTIONS.get(name)
    if action is None:
        return None
    return field.add_action_button(_button(name, action, field))
