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

    preview_status_position
                    「預覽」 (Phosphor `eye`, 0.2.1 #34): shows the floating status label in its
                    recording look at the position CURRENTLY selected (applied or not) for
                    STATUS_PREVIEW_MS, then hides it. Changing the selection never shows it and
                    the button never changes the value; a second click restarts the 3 s and
                    moves the one label, it never makes a second. While it shows, the label's
                    wave is a simulated speech waveform (ui.preview_wave, 0.2.1 #45); the real
                    recording never uses that generator.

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
                    「匯入連線設定…」 (#112): reads a `whispernib-connection.json` that the skill
                    wrote (connection_file.py), through the platform's open dialog, and puts its
                    server URL in the Base URL's control. It only edits the form: nothing is stored
                    before 套用 / 確定. A refused file (not ours, another version, a key named like
                    a credential, a bad address) is a themed message and changes nothing; what the
                    file says about sign-in, and a warning for plain http, show under the setting.

`ui(action=...)` is one name or a list of names: the first button sits beside the control as
always, the others share one line of their own under it (a flow that wraps), so that three long
buttons never make the page wider than its viewport.

A new action is one entry in ACTIONS: its label and tooltip (English source, translated like
the window's own texts; `context` names their translation context when it is not CONTEXT, for a
word two actions would otherwise translate alike), its Phosphor icon and the function run when
the button is clicked.
"""
import os

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QPushButton, QWidget

from whisperwriter import connection_file, error_log, icons, skill_export, skill_install
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.semantic_qt import Modal
from whisperwriter.ui.tokens import ACTION_GAP_EM, BADGE_BACKGROUND_OPACITY_DEFAULT_PCT, px
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.flow_layout import FlowLayout
from whisperwriter.ui import skill_buttons, theme
from whisperwriter.ui.preview_wave import speech_like_stream
from whisperwriter.ui.rec_indicator import WAVE_PEAK_MS, WAVE_PEAKS, RecIndicator

CONTEXT = 'setting_actions'
PREVIEW_SOUND = 'preview_sound'
PREVIEW_STATUS_POSITION = 'preview_status_position'
PREVIEW_STATUS_OPACITY = 'preview_status_opacity'
DOWNLOAD_SERVER_SKILL = 'download_server_skill'
INSTALL_SERVER_SKILL = 'install_server_skill'
IMPORT_CONNECTION = 'import_connection'
BASE_URL_PATH = 'model_options.api.base_url'
POSITION_PATH = 'misc.status_position'
OPACITY_PATH = 'misc.status_opacity'
# How long the previewed status label stays (user 2026-12-07: "about 3 seconds").
STATUS_PREVIEW_MS = 3000
# The simulated speech of that preview (#45): a fixed seed, so every preview shows the same wave.
PREVIEW_WAVE_SEED = 0

_chime = None       # one player for every preview; made when the first one is asked for


def preview_chime():
    """The shared Chime of the previews (a Chime owns an AudioPlayer, so it needs the app)."""
    global _chime
    if _chime is None:
        from whisperwriter.audio_player import Chime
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
        self.indicator = RecIndicator(position_source=lambda: self.position,
                                      opacity_source=lambda: self.opacity)
        self.timer = QTimer()
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)     # the end of the preview stops the wave too
        self.duration_ms = duration_ms
        self.wave_timer = QTimer()
        self.wave_timer.setInterval(WAVE_PEAK_MS)
        self.wave_timer.timeout.connect(self._push_next_level)
        self._levels = None                       # the simulated levels; None when not shown

    def show(self, position, opacity=BADGE_BACKGROUND_OPACITY_DEFAULT_PCT):
        """Show the label at `position` (a rec_indicator.POSITIONS value) with its background
        `opacity` percent (#10) and (re)start the timer that hides it. The wave starts again from
        its first level."""
        self.position = position
        self.opacity = opacity
        self.indicator.updateStatus('recording')
        self._levels = speech_like_stream(PREVIEW_WAVE_SEED, WAVE_PEAK_MS / 1000)
        for _ in range(WAVE_PEAKS):               # fill the whole buffer before the first tick
            self._push_next_level()
        self.wave_timer.start()
        self.timer.start(self.duration_ms)

    def _push_next_level(self):
        if self._levels is None:
            return
        self.indicator.push_level(next(self._levels))

    def hide(self):
        self.timer.stop()
        self.wave_timer.stop()
        self._levels = None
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


def _preview_status(field, position, opacity):
    status_preview().show(
        position if position is not None else _selected(field, POSITION_PATH, RecIndicator._configured_position),
        opacity if opacity is not None else _selected(field, OPACITY_PATH, RecIndicator._configured_opacity))


def run_preview_status_position(field):
    """Show the status label for 3 s at the position the field's control has selected now, with
    the opacity the slider shows now."""
    _preview_status(field, field.control.value(), None)


def run_preview_status_opacity(field):
    """Show the status label for 3 s with the opacity the field's slider shows now, at the
    position selected now."""
    _preview_status(field, None, field.control.value())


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


def _skill_open_folder(field):
    path = getattr(field, 'skill_saved_path', None)
    if path:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


def _skill_stage(error):
    """The stage a failure of the skill's export or install is reported under (#126): a disk or
    folder problem is an OSError; anything else is the skill inside this installation that could
    not be read or prepared, and the words for the first one would send the user the wrong way."""
    return error_log.EXPORT if isinstance(error, OSError) else error_log.SKILL


def _skill_feedback(field, path):
    """Under the field: what was written and where a coding agent keeps skills, then the button
    that opens the folder on a line of its own (beside the download button it would make the
    action row wider than the English page at the minimum width); nothing for None (a failed
    save). The button is made on the first save and then only shown or hidden."""
    field.skill_saved_path = path
    line = getattr(field, 'skill_open_line', None)
    if path is None:
        field.set_hint('')
        if line is not None:
            line.hide()
        return
    field.set_hint(_skill_tr(SKILL_EXPORTED).format(name=os.path.basename(path)) + '\n'
                   + _skill_tr(SKILL_WHERE))
    if line is None:
        button = QPushButton(_skill_tr(SKILL_OPEN_FOLDER))
        button.setObjectName(f'{DOWNLOAD_SERVER_SKILL}_open_folder_button')
        button.setAutoDefault(False)
        side = max(1, button.fontInfo().pixelSize())
        button.setIcon(icons.icon('folder-open', side, qcolor(theme.BUTTON_TEXT)))
        button.setIconSize(QSize(side, side))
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


def run_download_server_skill(field):
    """Ask where to save (the platform's dialog, in front of the settings window, named after the
    app's version) and write the skill's zip there."""
    version = skill_export.app_version()
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    path, _selected_filter = QFileDialog.getSaveFileName(
        host, _skill_tr(SKILL_CAPTION), skill_export.default_name(version), _skill_tr(SKILL_FILTER))
    if not path:
        print('settings: server skill: save cancelled')
        return
    if not os.path.splitext(path)[1]:
        path += '.zip'
    try:
        skill_export.write_zip(path, version)
    except Exception as e:      # whatever it was, the user is told and the log keeps it
        print(f'settings: server skill: write to {path} failed: {e}')
        _skill_feedback(field, None)
        error_log.report(e, stage=_skill_stage(e))
        return
    print(f'settings: server skill: wrote {path}, {os.path.getsize(path)} bytes')
    _skill_feedback(field, path)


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


def _update_question(inspection):
    """(title, text, the primary button) of the one question before a skill that is already there
    is replaced: names the folder and the versions, warns of a downgrade, lists the files of an
    edited copy and says where the old folder goes, and that a running server is not updated."""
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
    parts.append(_install_tr(SERVER_NOT_UPDATED))
    return _install_tr(title), '\n\n'.join(parts), _install_tr(yes)


def _skill_failed(field, dest, error, stage, failed_text, no_permission_text, doing):
    """A failed install, update or removal: what the log keeps, and the reason in plain words
    under the setting (the folder is as it was)."""
    print(f'settings: server skill: {doing} {dest} failed: {error}')
    if stage == error_log.SKILL:        # not the disk's doing: plain words, not the exception's
        reason = error_log.code_summary(error_log.SKILL_UNREADABLE) + '. ' \
            + error_log.code_advice(error_log.SKILL_UNREADABLE)
    else:
        reason = _os_reason(error)
        if isinstance(error, PermissionError):
            reason += '. ' + _install_tr(no_permission_text)
    _skill_feedback(field, None)        # the line about an earlier download is out of date now
    field.set_hint(_install_tr(failed_text).format(reason=reason))
    error_log.report(error, stage=stage)
    _skill_changed(field)


def run_install_server_skill(field):
    """The left button of the group. Looks at the folder NOW (not at what the page showed): put
    the skill there when nothing is; otherwise ask once (update, downgrade, restore of an edited
    copy; an edited copy is listed and kept in the backup place) and replace it."""
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    dest = skill_install.target()
    version = skill_export.app_version()
    try:
        now = skill_install.inspect(version, dest)
    except Exception as e:      # the folder, or this installation's own skill, could not be read
        _skill_failed(field, dest, e, _skill_stage(e), INSTALL_FAILED, INSTALL_NO_PERMISSION,
                      'install to')
        return
    if now.state == skill_install.CURRENT and not now.edited:
        print('settings: server skill: already up to date, nothing to do')
        _skill_changed(field)
        return
    if now.installed:
        title, text, yes = _update_question(now)
        if not Modal.confirm(host, title, text, yes=yes, no=_install_tr(INSTALL_CANCEL)):
            print('settings: server skill: install cancelled, nothing changed')
            return
    try:
        result = skill_install.install(version, dest)
    except Exception as e:      # whatever it was, the old folder is as it was; say why, keep a record
        _skill_failed(field, dest, e, _skill_stage(e), INSTALL_FAILED, INSTALL_NO_PERMISSION,
                      'install to')
        return
    print(f'settings: server skill: installed to {result.path}'
          f'{" (replaced the old folder)" if result.replaced else ""}'
          f'{" (the old one is kept in " + result.backup + ")" if result.backup else ""}')
    _skill_feedback(field, None)
    text = _install_tr(UPDATED_TEXT if result.replaced else INSTALLED_TEXT).format(path=result.path)
    if result.backup:
        text += '\n\n' + _install_tr(BACKUP_KEPT).format(path=result.backup)
    if result.leftover:
        text += '\n\n' + _install_tr(INSTALLED_LEFTOVER).format(path=result.leftover)
    _skill_changed(field)
    Modal.message(host, _install_tr(UPDATED_TITLE if result.replaced else INSTALLED_TITLE), text)


def run_remove_server_skill(field):
    """The trash button of the group. Looks at the folder NOW; asks once, naming the folder and
    saying that a running server, its settings and its keys are not touched; then removes it: an
    unedited copy is deleted, an edited one, one with extra files and one nothing records are
    moved to the backup place, a link goes alone."""
    host = field.window()
    if hasattr(host, 'bring_to_front'):
        host.bring_to_front()
    dest = skill_install.target()
    try:
        now = skill_install.inspect(skill_export.app_version(), dest, compare_content=False)
    except Exception as e:      # the folder could not be read through
        _skill_failed(field, dest, e, error_log.SKILL_REMOVE, REMOVE_FAILED, REMOVE_NO_PERMISSION,
                      'remove')
        return
    if not now.installed:
        print('settings: server skill: nothing to remove')
        Modal.message(host, _install_tr(REMOVE_TITLE),
                      _install_tr(REMOVED_ABSENT).format(path=dest))
        _skill_changed(field)
        return
    parts = [_install_tr(REMOVE_QUESTION).format(path=dest)]
    parts += _keeping_lines(now, dest, REMOVE_LINK, REMOVE_KEPT_AT)
    parts.append(_install_tr(REMOVE_SCOPE))
    if not Modal.confirm(host, _install_tr(REMOVE_TITLE), '\n\n'.join(parts),
                         yes=_install_tr(REMOVE_YES), no=_install_tr(INSTALL_CANCEL)):
        print('settings: server skill: remove cancelled, nothing changed')
        return
    try:
        result = skill_install.remove(dest)
    except Exception as e:      # the folder is as it was; say why, keep a record
        _skill_failed(field, dest, e, error_log.SKILL_REMOVE, REMOVE_FAILED, REMOVE_NO_PERMISSION,
                      'remove')
        return
    print(f'settings: server skill: removed {result.path} ({result.action})')
    _skill_feedback(field, None)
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


# -- import_connection (#112) ----------------------------------------------------------------
IMPORT_CONTEXT = 'setting_actions:import_connection'
IMPORT_TEXT = QT_TRANSLATE_NOOP('setting_actions:import_connection', 'Import connection…')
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
    'This server has sign-in: use "Sign in…" under Account after you apply.')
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
        host, _import_tr(IMPORT_CAPTION), '', _import_tr(IMPORT_FILTER))
    if not path:
        print('settings: connection file: import cancelled')
        return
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
    print(f'settings: connection file: imported {path}: {connection.server_url}, '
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
    button = QPushButton(translate(context, action['text']))
    button.setToolTip(translate(context, action['tooltip']))
    button.setObjectName(f'{name}_button')
    side = max(1, button.fontInfo().pixelSize())
    button.setIcon(icons.icon(action['icon'], side, qcolor(theme.BUTTON_TEXT)))
    button.setIconSize(QSize(side, side))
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
