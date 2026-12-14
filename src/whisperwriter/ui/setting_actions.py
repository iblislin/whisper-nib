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
                    error_log.report (stage 'export') and takes the confirmation away. Every outcome
                    is one line on stdout.

A new action is one entry in ACTIONS: its label and tooltip (English source, translated like
the window's own texts; `context` names their translation context when it is not CONTEXT, for a
word two actions would otherwise translate alike), its Phosphor icon and the function run when
the button is clicked.
"""
import os

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QPushButton, QWidget

from whisperwriter import error_log, icons, skill_export
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.tokens import BADGE_BACKGROUND_OPACITY_DEFAULT_PCT
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui import theme
from whisperwriter.ui.preview_wave import speech_like_stream
from whisperwriter.ui.rec_indicator import WAVE_PEAK_MS, WAVE_PEAKS, RecIndicator

CONTEXT = 'setting_actions'
PREVIEW_SOUND = 'preview_sound'
PREVIEW_STATUS_POSITION = 'preview_status_position'
PREVIEW_STATUS_OPACITY = 'preview_status_opacity'
DOWNLOAD_SERVER_SKILL = 'download_server_skill'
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
        error_log.report(e, stage=error_log.EXPORT)
        return
    print(f'settings: server skill: wrote {path}, {os.path.getsize(path)} bytes')
    _skill_feedback(field, path)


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
}


def attach(name, field):
    """Add the button of action `name` to `field`; None for a name nobody defined."""
    action = ACTIONS.get(name)
    if action is None:
        return None
    context = action.get('context', CONTEXT)
    button = QPushButton(translate(context, action['text']))
    button.setToolTip(translate(context, action['tooltip']))
    button.setObjectName(f'{name}_button')
    side = max(1, button.fontInfo().pixelSize())
    button.setIcon(icons.icon(action['icon'], side, qcolor(theme.BUTTON_TEXT)))
    button.setIconSize(QSize(side, side))
    button.clicked.connect(lambda _checked=False: action['run'](field))
    return field.add_action_button(button)
