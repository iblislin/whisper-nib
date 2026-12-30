# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings window: a form generated from the configuration schema (rc.5 item 14, a clean-room
rewrite from docs/rewrite-specs/settings_window.md).

`ConfigManager.get_schema()` lists the settings; the window makes one scrolling tab per top-level
category and one `Field` per setting. The widget of a field is chosen by rule from the setting's
type and metadata (`widget_kind`), never by its name. Which settings are shown, greyed out or
hidden follows the other widgets' current values and the platform (`config_models.applicability`),
and what the widgets show is validated live; Apply / OK write the form to the configuration file
(the API key goes to the credential store instead, #48: `credentials.store`).

`AppWindow` (ui.app_window) subclasses `SettingsWindow` and adds pages around the settings tabs;
`main.py` talks to that subclass.

Behaviour is specified in docs/rewrite-specs/settings_window.md and pinned by
tests/rewrite_specs/test_settings_window_spec.py. The module-level names `credentials`,
`app_sign_in`, `ask_unapplied`, `Modal`, `ConfigManager`, `translate`, `ButtonGroup` and `QGuiApplication` are the
tests' seam and are looked up at call time, so they stay patchable.
"""
import copy
import os

import shiboken6
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView, QAbstractSpinBox, QApplication, QFrame, QHBoxLayout, QLabel,
    QLineEdit,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QTextEdit, QVBoxLayout,
    QWidget,
)

from whispernib import app_sign_in  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import connection_file  # noqa: E402
from whispernib import cpu_threads  # noqa: E402
from whispernib import credentials  # noqa: E402
from whispernib import i18n  # noqa: E402
from whispernib import restart_state  # noqa: E402
from whispernib import icons  # noqa: E402
from whispernib.i18n import QT_TRANSLATE_NOOP, translate  # noqa: E402
from whispernib.ui.widgets.number_input import DecimalInput, NumberInput, number_with_unit  # noqa: E402
from whispernib.ui.widgets.attached_segment import AttachedSegment  # noqa: E402
from whispernib.ui.widgets.form import Field  # noqa: E402
from whispernib.ui.widgets.text_area import TextArea  # noqa: E402
from whispernib.ui.widgets.field_row import FieldRow  # noqa: E402
from fomantic_qt.dropdown import Dropdown as FomanticDropdown  # noqa: E402
from whispernib.ui.widgets.inputs import Dropdown, EditableDropdown, TextInput  # noqa: E402
from whispernib.ui.widgets.message import Message  # noqa: E402
from whispernib.ui.widgets.buttons import AnyButton, Button, ButtonGroup, Buttons, LabeledButton  # noqa: E402
from whispernib.ui.widgets.choice_modal import ChoiceModal  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.vertical_tabs import VerticalTabs
from whispernib.ui.widgets.colour import qcolor  # noqa: E402
from whispernib.ui.widgets.slider import LabeledSlider  # noqa: E402
from whispernib.ui.widgets.modal import REJECT, Modal  # noqa: E402
from whispernib.ui.widgets.tip_body import BULLET  # noqa: E402
from whispernib.ui.widgets.toggle import InkColumn, InkRoom, Toggle  # noqa: E402
from whispernib.ui.stylesheet import ROLE  # noqa: E402
from whispernib.ui import dialog_folder  # noqa: E402
from whispernib.ui import setting_actions  # noqa: E402
from whispernib.ui import thread_help  # noqa: E402
from whispernib.ui import settings_widgets  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.ui.settings_widgets import (  # noqa: E402
    HotkeyListEditor, SettingPathField, SoundDeviceInput, WinHotkeyInput, WinHotkeyPanel,
)
from whispernib.ui.label_editor import LabelEditor, Start  # noqa: E402
from whispernib.ui.label_place import read_place  # noqa: E402
from whispernib.ui.label_style import style_from  # noqa: E402
from whispernib.ui.place_button import PlaceButton  # noqa: E402
from whispernib.ui.rec_indicator import composited, transcript_font  # noqa: E402
from whispernib.ui.style_cards import StyleCards  # noqa: E402
from whispernib.ui.token_budget import TokenBudget  # noqa: E402
from whispernib.ui.typing_preview import TypingPreview  # noqa: E402
from whispernib.ui.window_base import Window  # noqa: E402
from whispernib.utils import SAVE_ERRORS, ConfigManager  # noqa: E402

# No load_dotenv() any more (#48): a `.env` key is moved to the credential store at start-up
# (credentials.migrate_dotenv), and os.environ must hold only what the user really set, or an old
# file would win over the store for ever.

API_KEY = ('model_options', 'api', 'api_key')
BASE_URL = ('model_options', 'api', 'base_url')
KEY_SAVED_HINT = QT_TRANSLATE_NOOP('settings_window', 'Saved. Type a new key to replace it.')
KEY_ENV_HINT = QT_TRANSLATE_NOOP(
    'settings_window',
    'OPENAI_API_KEY from the environment is in use; a key saved here does not take effect.')
KEY_STORE_FAILED_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Cannot save the API key')
# under the connection file's words about a public http address, where a key goes with it (#355)
PLAIN_HTTP_WHAT = QT_TRANSLATE_NOOP(
    'settings_window', 'Use https, or an address on your local network, or remove the key.')
KEY_OVER_HTTP = frozenset({'model_options.api.base_url', 'model_options.api.api_key'})      # what it reads


def key_placeholder(base_url=None):
    """What the API key field says instead of the key (#48): that the environment overrides it,
    or that a key is saved. Reads the credential cache only, never the store itself.

    `base_url` is the server the field is for (the account panel passes the one being edited);
    None reads the configured one. The environment's key overrides only for the OpenAI API
    (#132), so for any other server the field speaks of the saved key alone."""
    if base_url is None:
        base_url = ConfigManager.get_config_value('model_options', 'api', 'base_url')
    if credentials.env_key_applies(base_url):
        return translate('settings_window', KEY_ENV_HINT)
    cached = credentials.peek(base_url)
    if cached and cached[0]:
        return translate('settings_window', KEY_SAVED_HINT)
    return ''


# A fixed-option string setting with up to this many offered options is a button group.
BUTTON_GROUP_MAX_OPTIONS = 3
# `ui(auto_from=...)`: what "automatic" resolves to on this computer.
AUTO_VALUES = {'cpu_threads': lambda: cpu_threads.automatic()}
# (#435) what this computer takes of such a number: the field stops there, below the schema's `le`
AUTO_LIMITS = {'cpu_threads': lambda: cpu_threads.limit()}
# (#435) lines about this computer behind the tooltip; `stored`: the number over the limit, or None
AUTO_HELP = {'cpu_threads': lambda stored: thread_help.sentences(
    cpu_threads.system_facts(), cpu_threads.known_limit(), stored)}
PREFERRED_SIZE = (700, 820)    # the column of tabs comes on top of the width
MINIMUM_SIZE = (560, 420)
FRAME_ALLOWANCE = (40, 90)     # taken out of the screen for the native frame and the taskbar
TAB_ICONS = {
    'model_options': 'cpu', 'recording_options': 'microphone', 'post_processing': 'magic-wand',
    'correction_popup': 'pencil-simple', 'misc': 'dots-three-circle', 'updates': 'arrows-clockwise',
}

# The sample line beside a font choice (#93): one Chinese and one Latin word, so both scripts show.
# A specimen, not a sentence: it is not translated.
FONT_SAMPLE_TEXT = '逐字稿範例 Transcript sample 123'

# English source texts, translated where they are shown (context 'settings_window').
RECORDING_HINT = QT_TRANSLATE_NOOP(
    'settings_window', 'A recording is running. Adjust the position when it has ended.')
RESTART_BADGE = QT_TRANSLATE_NOOP('settings_window', 'Restart required')
UNAPPLIED_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Unapplied changes')
UNAPPLIED_QUESTION = QT_TRANSLATE_NOOP(
    'settings_window', 'Some changes have not been applied yet. What should happen to them?')
# rc.7 item 1: the configuration file's schema version (docs/config-schema.md).
UPGRADE_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Choices for the configuration update')
UPGRADE_TEXT = QT_TRANSLATE_NOOP(
    'settings_window',
    'WhisperNib was updated and its configuration file needs a few decisions of yours. The '
    'recommended answer is selected for each; nothing is saved until you press Apply.')
RECOMMENDED = QT_TRANSLATE_NOOP('settings_window', '{option} (recommended)')
SCHEMA_NOTICE_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Configuration file')
# 0.2.1 #13: where a model-scoped setting's value comes from, and its scope
SCOPE_DEFAULT = QT_TRANSLATE_NOOP('settings_window', 'Value from: the default')
SCOPE_GLOBAL = QT_TRANSLATE_NOOP('settings_window', 'Value from: the value for all models')
SCOPE_MODEL = QT_TRANSLATE_NOOP('settings_window', 'Value from: this model ({model})')
SCOPE_PROFILE = QT_TRANSLATE_NOOP('settings_window', 'Value from: the profile {profile}')
SCOPE_TOGGLE = QT_TRANSLATE_NOOP('settings_window', 'Only for the model in use')
SCOPE_RESET = QT_TRANSLATE_NOOP('settings_window', 'Back to the value for all models')
SCOPE_RESET_SHORT = QT_TRANSLATE_NOOP('settings_window', 'Use shared value')   # the button; SCOPE_RESET is its tooltip
SCOPE_NO_MODEL = QT_TRANSLATE_NOOP('settings_window', 'No model is in use')
SCOPE_PROFILE_TIP = QT_TRANSLATE_NOOP(
    'settings_window', 'The profile {profile} sets this value; it wins over every other.')
# #49: the paste permission of a Wayland session (ui/wayland_block.py)
WAYLAND_TAB = 'recording_options'
# #159: running as administrator on Windows (ui/run_as_admin_block.py), the section 「相容性」
# at the end of the Misc page
RUN_AS_ADMIN_TAB = 'misc'
# 0.2.1 #14: configuration export / import
TRANSFER_TAB = 'misc'
TRANSFER_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Configuration file')
TRANSFER_HINT = QT_TRANSLATE_NOOP(
    'settings_window',
    'Export writes your preferences and per-model values to a file, without folders, model '
    'paths, devices or the API key. Import shows every difference before anything changes.')
EXPORT_BUTTON = QT_TRANSLATE_NOOP('settings_window', 'Export')
IMPORT_BUTTON = QT_TRANSLATE_NOOP('settings_window', 'Import')
EXPORT_ICON = 'tray-arrow-up'
IMPORT_ICON = 'tray-arrow-down'
EXPORT_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Export settings')
IMPORT_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Import settings')
FILE_FILTER = QT_TRANSLATE_NOOP('settings_window', 'Configuration (*.yaml *.yml)')
EXPORT_NAME = 'whispernib-settings.yaml'        # an import does not look at the name
IMPORT_SAME = QT_TRANSLATE_NOOP(
    'settings_window', 'The imported file holds the same settings as this computer.')
IMPORT_FAILED = QT_TRANSLATE_NOOP('settings_window', 'The file cannot be imported: {reason}')
EXPORT_FAILED = QT_TRANSLATE_NOOP('settings_window', 'The settings could not be exported: {reason}')
IMPORT_DISCARDS = QT_TRANSLATE_NOOP(
    'settings_window', 'Importing discards the changes that have not been applied. Continue?')
READ_ONLY_TIP = QT_TRANSLATE_NOOP(
    'settings_window',
    'Cannot apply: the configuration file is newer than this program and is never overwritten.')

# Under the cards of the status window's styles (#255), on a desktop that cannot draw the ripples.
NO_COMPOSITOR = QT_TRANSLATE_NOOP(
    'settings_window',
    'This desktop has no compositor, so the ripples cannot be drawn. A white circle around the logo '
    'shows how loud you are instead.')

# Widgets that use the Enter key themselves: the window does not press OK for it there.
ENTER_OWNERS = (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, QAbstractItemView,
                QPushButton, AnyButton, FomanticDropdown)

NO_BUTTON_GROUP_KINDS = ('toggle', 'button_group', 'slider')   # they keep their natural width


# -- pure helpers --------------------------------------------------------------------------------

def widget_kind(meta, offered=None, fits_one_row=None):
    """The kind of input widget a schema entry gets, or None when it has none.

    `offered` is the list of options this platform offers (counted instead of the schema's);
    `fits_one_row` is asked, with no argument, only for exactly one option more than a button
    group takes, and for five options of a setting with `five_buttons` (#485).
    """
    if meta.get('in_window') is False or meta.get('hidden'):
        return None
    kind = meta.get('type')
    if kind == 'bool' and meta.get('mode_switch'):
        return 'button_group'      # 0.2.1 #59: a mode is chosen with buttons, False then True
    if meta.get('list') and kind in ('list', 'str'):   # a list of strings (rc.8; `str` before)
        return 'hotkey_list' if meta['list'] == 'hotkeys' else 'list'
    if kind == 'bool':
        return 'toggle'
    if kind == 'int' and meta.get('slider'):
        return 'slider'        # #10: a percentage judged by eye between hard bounds
    if kind == 'int':
        return 'number'
    if kind == 'float':
        return 'decimal'
    if kind == 'place':
        return 'place'         # #254: a place on the screen, set by a button
    if kind != 'str':
        return None
    if meta.get('hotkey'):
        return 'hotkey'
    if meta.get('options_from') == 'sound_devices':
        return 'sound_device'
    if meta.get('options_from'):
        return 'dropdown'
    if meta.get('style_cards'):
        return 'style_cards'       # #255: chosen by a moving picture
    if 'options' in meta:
        count = len(offered if offered is not None else meta['options'])
        if count <= BUTTON_GROUP_MAX_OPTIONS:
            return 'button_group'
        if count == BUTTON_GROUP_MAX_OPTIONS + 1 and fits_one_row is not None and fits_one_row():
            return 'button_group'
        # #485: five options are a button group where the setting says so, and the labels fit
        if count == 5 and meta.get('five_buttons') and fits_one_row is not None and fits_one_row():
            return 'button_group'
        return 'dropdown'
    if meta.get('suggestions'):
        return 'editable_dropdown'
    if meta.get('rows'):
        return 'textarea'
    if meta.get('path'):
        return 'path'
    return 'line_edit'


def options_from(name):
    """[(value, label)] of a computed option list."""
    if name == 'whisper_languages':
        from whispernib.whisper_languages import language_options
        return language_options()
    raise ValueError(f'unknown option provider: {name}')


def path_default(meta):
    """A callable giving the folder a null path setting resolves to, or None."""
    from whispernib import app_paths
    return {'recordings_dir': app_paths.default_recordings_dir,
            'log_dir': app_paths.default_log_dir}.get(meta.get('default_from'))


def _install_folder(name):
    from whispernib import app_paths
    return os.path.join(app_paths.install_dir(), name)


def _models_dir():
    from whispernib import models
    return models.ensure_models_dir()


# `ui(browse_start=...)` -> the folder a path setting's 「瀏覽」 opens in when its value does not
# say (0.2.1 #63; path_field.PathField.start_dir has the rules about the value).
BROWSE_STARTS = {
    'models_dir': _models_dir,                                    # created first when missing
    'install_models': lambda: _install_folder('models'),          # the bundled Silero VAD
    'install_whispercpp': lambda: _install_folder('whisper.cpp'),  # the bundled whisper-server
}


def browse_start(meta):
    """A callable giving the start folder a path setting declares, or None."""
    return BROWSE_STARTS.get(meta.get('browse_start'))


def setting_label(key):
    """A title made from a setting's key: `use_api` reads `Use api`."""
    return key.replace('_', ' ').capitalize()


def setting_text(path, text):
    """A schema title or description in the interface language (context `config:<path>`)."""
    return translate(f'config:{path}', text) if text else text


def tab_title(category):
    """The tab's title: the models' `TAB_TITLES` where a tab is not named after its key."""
    return translate('config:tabs', config_models.TAB_TITLES.get(category)
                     or setting_label(category))


def reason_text(reason):
    return translate('config_models', reason) if reason else reason


def section_title(title):
    return translate('config_models', title) if title else title


def option_label(path, meta, option, language=None):
    """What an option of a fixed-option setting reads as (its stored value unless the setting
    gives labels); `language` reads the label in that language whichever one is installed."""
    labels = meta.get('option_labels') or {}
    if option not in labels:
        return str(option)
    context = f'config:{path}'
    if language is None:
        return translate(context, labels[option])
    return i18n.translate_in(language, context, labels[option])


def option_help(path, meta, option):
    """The one-line description of an option, or ''."""
    text = (meta.get('option_help') or {}).get(option)
    return translate(f'config:{path}', text) if text else ''


def option_list(path, meta, options):
    """The option list of a setting's tooltip (#55): one bullet per option in `options` (the ones
    in view, in order), '<label>: <help>' in the interface language, as the tooltip text the
    popup draws as a list (ui/widgets/tip_body.py). '' when the setting has no `option_help`."""
    if not meta.get('option_help') or not options:
        return ''
    lines = []
    for option in options:
        text = option_help(path, meta, option)
        if text:        # a stored value that is no offered option (bfloat16) has no help
            lines.append(BULLET + translate('settings_window', '{label}: {help}').format(
                label=option_label(path, meta, option), help=text))
    return '\n'.join(lines)


def setting_tooltip(path, meta, options):
    """A setting's tooltip: its description, with the option list of `option_list` after the
    first paragraph (#55). The description alone when the setting has no option help."""
    description = setting_text(path, meta.get('description') or '')
    options = option_list(path, meta, options)
    if not options:
        return description
    first, _, rest = description.partition('\n\n')
    return '\n\n'.join(part for part in (first, options, rest) if part)


def _arrange(entries, meta_of, names_of):
    """`entries` in display order: the members of one section gathered at its first member,
    then each `display_after` entry moved right behind its target. `names_of(entry)` are the
    names a `display_after` may call the entry by."""
    placed = []
    for entry in entries:
        section = meta_of(entry).get('section')
        last = max((i for i, other in enumerate(placed)
                    if section and meta_of(other).get('section') == section), default=None)
        placed.insert(len(placed) if last is None else last + 1, entry)

    for entry in list(placed):
        target = meta_of(entry).get('display_after')
        if not target or all(target not in names_of(other) for other in placed):
            continue
        placed.remove(entry)
        placed.insert(next(i for i, other in enumerate(placed) if target in names_of(other)) + 1,
                      entry)
    return placed


def _relative_name(sub_category, key):
    return key if sub_category is None else f'{sub_category}.{key}'


def ordered_settings(settings):
    """[(sub_category, key, meta)] in display order for one schema category.

    Schema order, then the members of one section gathered at its first member, then each
    `display_after` entry moved behind its target.
    """
    entries = []
    for name, node in settings.items():
        if isinstance(node, dict) and 'value' in node:
            entries.append((None, name, node))
        else:
            entries += [(name, key, meta) for key, meta in node.items()]
    return _arrange(entries, lambda entry: entry[2],
                    lambda entry: (_relative_name(entry[0], entry[1]),))


def tab_settings(schema, tab):
    """[(category, sub_category, key, meta)] in display order for the tab of one category.

    The tab's own settings in schema order, then the settings of other categories that declare
    `tab` = this one (display placement only: they keep their own category's keys), arranged as
    `ordered_settings` does; a `display_after` names its target relative to the target's
    category ("sub.key") or by its full dotted path.
    """
    entries = []
    for category, settings in schema.items():
        for sub_category, key, meta in ordered_settings(settings):
            if meta.get('tab', category) == tab:
                entries.append((category, sub_category, key, meta))
    entries.sort(key=lambda entry: entry[0] != tab)      # stable: the tab's own come first

    def names_of(entry):
        relative = _relative_name(entry[1], entry[2])
        return (relative, f'{entry[0]}.{relative}')

    return _arrange(entries, lambda entry: entry[3], names_of)


def mode_container(keys, switches):
    """The dotted path of the mode switch whose attached segment shows the setting at `keys`,
    or None (0.2.1 #59). A setting goes into the segment of a switch its mode conditions
    (`when(..., hide=True)`) name; of two, the inner one: the switch that itself sits in the
    other's segment, i.e. the one with more mode conditions of its own."""
    path = '.'.join(keys)
    named = [c['setting'] for c in config_models.conditions_of(keys)
             if c.get('hide') and c['setting'] in switches and c['setting'] != path]

    def depth(switch):
        return sum(1 for c in config_models.conditions_of(switch.split('.'))
                   if c.get('hide') and c['setting'] in switches)

    return max(named, key=depth) if named else None


def model_option_visible(sub_category, key, use_api, backend):
    """Whether model_options.<sub_category>.<key> belongs to the mode (use_api, backend)."""
    keys = ('model_options',) + ((sub_category,) if sub_category else ()) + (key,)
    mode = {'model_options.use_api': use_api, 'model_options.local.backend': backend}
    return not config_models.applicability(keys, mode.get).hidden


def new_page():
    """A settings page: a scroll area (no horizontal scroll bar, no frame) holding a body with a
    vertical layout. Returns (the scroll area, the layout). The one place a page is made: the
    real tabs and the probe that measures what a page takes from a control's width
    (`SettingsWindow.control_width_at_minimum`) both use it."""
    page = QScrollArea()
    page.setWidgetResizable(True)
    page.setFrameShape(QFrame.NoFrame)
    page.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    body = QWidget()
    layout = QVBoxLayout(body)
    page.setWidget(body)
    return page, layout


def tab_icon(name, base_px):
    """The column icon of a settings tab or window page (a category name, or a Phosphor name)."""
    return icons.icon(TAB_ICONS.get(name, name), theme.px(theme.VTAB_ICON_EM, base_px),
                      qcolor(theme.TEXT))


def put_key_back(base_url, key):
    """The settings could not be saved after the new API key was stored: the one before is in use again (None:
    there was none). Best effort: what is told is why the settings were not saved."""
    try:
        if key:
            credentials.store(base_url, key)
        else:
            credentials.delete(base_url)
    except credentials.CredentialError as error:
        print(f'Settings: the API key before could not be put back: {error}')


def cannot_save(parent, error):
    """Say that a change was not saved, and why (`error`: one of SAVE_ERRORS)."""
    Modal.message(parent, translate('settings_window', 'Cannot save'), str(error))


def ask_unapplied(parent):
    """The themed question 「有尚未套用的修改」: 'apply', 'discard' or 'keep'."""
    modal = Modal(translate('settings_window', UNAPPLIED_TITLE),
                  translate('settings_window', UNAPPLIED_QUESTION), parent)
    modal.add_action(translate('settings_window', 'Discard changes'), 'discard')
    modal.add_action(translate('settings_window', 'Keep editing'), REJECT)
    modal.add_action(translate('settings_window', 'Apply and close'), 'apply', primary=True)
    try:
        modal.exec()
        role = modal.clicked_role()
    finally:
        modal.dispose()
    return role if role in ('apply', 'discard') else 'keep'


def on_off(value, values):
    """YAML 1.1 reads a bare off / on as a boolean: show it as the word when those are options."""
    if isinstance(value, bool) and 'on' in values and 'off' in values:
        return 'on' if value else 'off'
    return value


# -- one setting ---------------------------------------------------------------------------------

class Setting:
    """One schema entry with its widget and `Field`, behind one read / write / validate interface."""

    def __init__(self, window, category, sub_category, key, meta):
        self.window = window
        self.category = category
        self.sub_category = sub_category
        self.key = key
        self.meta = meta
        self.keys = tuple(part for part in (category, sub_category, key) if part)
        self.path = '.'.join(self.keys)
        self.prefix = '_'.join(self.keys)
        self.extra_option = None
        self.label = setting_text(self.path, meta.get('title') or setting_label(key))

        stored = self.unplaced(window.get_config_value(category, sub_category, key, meta))
        fixed = meta.get('type') == 'str' and 'options' in meta and not meta.get('options_from')
        # #51: options that follow another setting (`option_when`): one widget kind for every
        # value of it, the options shown updated live (refresh_options)
        self.option_controller = config_models.option_controller(self.keys) if fixed else None
        self.kept = None            # the stored value, while it is shown as another option
        self._shown_kept = None
        offered, greyed = [], {}
        states = None
        if fixed:
            stored = on_off(stored, meta['options'])
            offered, greyed = self.offer_options(stored)
            if self.option_controller is not None:
                states = config_models.option_states(self.keys, window.environment)
        elif meta.get('type') == 'bool' and meta.get('mode_switch'):
            offered, stored = [False, True], bool(stored)      # 0.2.1 #59
        if states is None:
            self.kind = widget_kind(meta, offered if fixed else None, self.fits_one_row(offered))
        else:
            self.kind = widget_kind(meta, max(states, key=len), self.fits_every_state(states))
        self.greyed = greyed
        self.widget = self.build_widget(stored, offered, greyed)
        self.keep_over_limit(stored)
        # `ui(beside=...)`: no field of its own, its control stands in the named setting's row
        self.anchor = window.settings[meta['beside']] if meta.get('beside') else None
        if self.anchor is not None:
            self.widget.setObjectName(f'{self.prefix}_input')
            self.field = self.anchor.field
            self.field.add_beside(self.widget)
            self.panel = self.scope_toggle = self.unlimited_toggle = None
            return
        if self.option_controller is not None and self.kind in ('button_group', 'dropdown'):
            self.keep(stored)
        self.widget.setObjectName(f'{self.prefix}_input')
        if meta.get('prefix_icon'):     # #33: a `ui labeled input` label holding only this icon
            if not hasattr(self.widget, 'set_prefix_icon'):
                raise TypeError(f'{self.path}: a {self.kind} widget has no slot for prefix_icon')
            self.widget.set_prefix_icon(meta['prefix_icon'])
        self.field = Field(None if self.kind == 'toggle' else self.label, self.widget,
                           self.tooltip_text(),
                           min_control_height=theme.row_min_height(),
                           stretch_control=(self.kind not in NO_BUTTON_GROUP_KINDS
                                            or bool(meta.get('mode_switch'))))
        self.field.setObjectName(f'{self.prefix}_field')
        if self.field.has_label():      # the widget that draws the label (fomantic-qt's FormField)
            self.field.form.setObjectName(f'{self.prefix}_label')
        if meta.get('apply') == 'restart':
            self.field.set_badge(translate('settings_window', RESTART_BADGE))
        self.build_unlimited(stored)
        if meta.get('action'):      # rc.6 item 14: a button beside the control, from ui(action=...)
            setting_actions.attach(meta['action'], self.field)
        if meta.get('font_sample'):     # #93: a sample line in the font the value names
            self.build_font_sample()
        if meta.get('typing_sample'):   # 2026-12-14: a live preview of the typing speed
            self.build_typing_sample()
        self.panel = None
        if meta.get('panel'):       # 0.2.1 #65: a block right after the field, from ui(panel=...)
            from whispernib.ui import model_list
            self.panel = model_list.attach(meta['panel'], self)
            if self.panel is not None:
                window.panels.append(self.panel)
        targets = self.error_targets()
        if targets:
            self.field.error_targets = targets
        if self.kind == 'style_cards':
            if not self.widget.compositor:
                self.field.set_hint(translate('settings_window', NO_COMPOSITOR))
        elif meta.get('option_help'):
            for signal in self.changed_signals():
                signal.connect(self.show_option_help)
            self.show_option_help()
        self.scope_toggle = None
        if meta.get('model_scoped'):
            self.build_scope()

    # a font choice's sample line (#93) ----------------------------------------------------
    def build_font_sample(self):
        """Beside the control, a line of sample text drawn in the font its value names (the box's
        font, `transcript_font`), redrawn at once whenever the control changes."""
        sample = QLabel(FONT_SAMPLE_TEXT)
        sample.setObjectName(f'{self.prefix}_sample')
        self.font_sample = sample
        self.field.add_beside(sample)
        self.refresh_font_sample()
        for signal in self.changed_signals():
            signal.connect(self.refresh_font_sample)

    def refresh_font_sample(self, *_):
        self.font_sample.setFont(transcript_font(self.widget.value(), theme.BASE_FONT_PT))

    def build_typing_sample(self):
        """Beside the number input, a live preview of the typing speed (`typing_sample`, maintainer
        request 2026-12-14): it types a sample sentence at the value in the input, before Apply, in
        the label font at the settings text size."""
        if self.kind != 'number':
            raise TypeError(f'{self.path}: a {self.kind} widget has no typing speed preview')
        preview = TypingPreview(transcript_font('label', theme.BASE_FONT_PT))
        preview.setObjectName(f'{self.prefix}_preview')
        self.typing_preview = preview
        self.field.add_beside(preview)
        preview.set_typing_ms(self.spin.value())
        self.spin.valueChanged.connect(preview.set_typing_ms)

    # the per-model scope (0.2.1 #13) -------------------------------------------------------
    def build_scope(self):
        """Under a model-scoped setting: where its value comes from, a toggle 「只用於目前的模型」
        and 「改回所有模型的值」. Both act at once (and save): the value itself is edited and
        applied as any other."""
        line = InkRoom()
        line.setObjectName(f'{self.prefix}_scope')
        layout = InkColumn(line)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        # the toggle's label and the button are two controls side by side: the form's one
        # standard gap (.ui.form .field margin, 1em) between them, in every row (#8)
        controls.setSpacing(theme.px(theme.FIELD_MARGIN_EM, max(1, self.window.fontInfo().pixelSize())))
        self.scope_toggle =Toggle(translate('settings_window', SCOPE_TOGGLE), False)
        self.scope_toggle.setObjectName(f'{self.prefix}_scope_toggle')
        self.scope_toggle.toggled.connect(self.scope_toggled)
        controls.addWidget(self.scope_toggle)
        self.scope_reset = Button(translate('settings_window', SCOPE_RESET_SHORT), 'basic')
        self.scope_reset.setToolTip(translate('settings_window', SCOPE_RESET))
        self.scope_reset.setObjectName(f'{self.prefix}_scope_reset')
        self.scope_reset.setAutoDefault(False)
        self.scope_reset.clicked.connect(lambda: self.window.change_scope(self, 'global'))
        controls.addWidget(self.scope_reset)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.scope_label = QLabel()
        self.scope_label.setObjectName(f'{self.prefix}_scope_label')
        self.scope_label.setProperty(ROLE, 'field-hint')
        self.scope_label.setTextFormat(Qt.PlainText)     # a model id, a profile name
        self.scope_label.setWordWrap(True)
        layout.addWidget(self.scope_label)
        self.field.add_line(line)
        self.refresh_scope()

    def refresh_scope(self):
        if self.scope_toggle is None:
            return
        try:
            source, model, profile = ConfigManager.get_scope(self.keys)
        except Exception:       # a window over a manager that knows no layers
            source, model, profile = 'default', None, ''
        name = model.family if model is not None else ''
        text = {'default': SCOPE_DEFAULT, 'global': SCOPE_GLOBAL, 'model': SCOPE_MODEL,
                'profile': SCOPE_PROFILE}.get(source, SCOPE_DEFAULT)
        self.scope_label.setText(translate('settings_window', text).format(
            model=name, profile=profile))
        self.scope_toggle.blockSignals(True)
        self.scope_toggle.setChecked(source == 'model')
        self.scope_toggle.blockSignals(False)
        usable = model is not None and source != 'profile' and not self.window.is_read_only()
        self.scope_toggle.setEnabled(usable)
        tip = ''
        if model is None:
            tip = translate('settings_window', SCOPE_NO_MODEL)
        elif source == 'profile':
            tip = translate('settings_window', SCOPE_PROFILE_TIP).format(profile=profile)
        self.scope_toggle.setToolTip(tip)
        self.scope_reset.setVisible(source == 'model')
        self.scope_reset.setEnabled(usable)

    def scope_toggled(self, on):
        self.window.change_scope(self, 'model' if on else 'global')

    # construction --------------------------------------------------------------------------
    def offer_options(self, stored):
        """(offered options, {option: reason} of the greyed ones) of a fixed-option setting.

        With `option_when` (#51) the options of every state of the controlling setting are
        built (refresh_options shows those of the current one)."""
        availability = config_models.option_availability(self.keys, self.window.environment)
        in_some_state = None
        if self.option_controller is not None:
            in_some_state = {o for state in config_models.option_states(
                self.keys, self.window.environment) for o in state}
        offered, greyed = [], {}
        for option in self.meta['options']:
            verdict = availability.get(option)
            if verdict is not None and verdict.hidden and option != stored:
                continue
            if in_some_state is not None and option not in in_some_state and option != stored:
                continue
            offered.append(option)
            if verdict is not None and not verdict.applies:
                greyed[option] = reason_text(verdict.reason)
        return offered, greyed

    def build_unlimited(self, stored):
        """The 「不限」 toggle of an int setting that declares `unlimited` (the stored value that
        means no limit; 0.2.1 #67, the one way a "no limit" is shown): at the right end of the
        title row; on, the number is disabled (same width) and reads the setting's
        `unlimited_text`, and the value is the unlimited one. The number remembers what was in
        it, for when the toggle goes off; a file that stored the unlimited value gives it the
        setting's default."""
        self.unlimited = self.meta.get('unlimited') if self.kind == 'number' else None
        self.unlimited_toggle = None
        if self.unlimited is None:
            return
        self.unlimited_text = setting_text(self.path, self.meta.get('unlimited_text') or '')
        self.last_number = self.spin.value()
        default = self.meta.get('value')
        if stored == self.unlimited and isinstance(default, int) \
                and self.spin.minimum() <= default <= self.spin.maximum():
            self.last_number = default      # not the clamped sentinel (0 -> 1 ms, ...)
        toggle = Toggle(translate('settings_window', 'Unlimited'), False)
        toggle.setObjectName(f'{self.prefix}_unlimited')
        self.unlimited_toggle = self.field.add_title_companion(toggle)
        self.field.set_control_gate(lambda: not toggle.isChecked())
        if stored == self.unlimited:
            toggle.setChecked(True)     # before the connection: last_number stays the default
            self.show_unlimited(True)
        toggle.toggled.connect(self.unlimited_changed)

    def unlimited_changed(self, on):
        if on:
            self.last_number = self.spin.value()
        self.show_unlimited(on)

    def show_unlimited(self, on):
        spin = self.spin
        if on:
            spin.setSpecialValueText(self.unlimited_text)
            spin.setValue(spin.minimum())      # the minimum shows the special text
        else:
            spin.setSpecialValueText('')
            spin.setValue(self.last_number)
        self.field.refresh_enabled()

    @property
    def control(self):
        """The widget that is this setting's own: the field's control, or the one beside it."""
        return self.field.control if self.anchor is None else self.widget

    @property
    def is_unlimited(self):
        return self.unlimited_toggle is not None and self.unlimited_toggle.isChecked()

    @property
    def is_automatic(self):
        """An `auto_text` number that is left on automatic (the stored value is null)."""
        return bool(self.meta.get('auto_text')) and self.spin.is_automatic()

    def fits_one_row(self, offered):
        """Do the offered options' labels fit one row in every interface language?"""
        def fits():
            # on the page the call is row_fits(labels), the tests' seam; inside a mode segment
            # (#59) the depth is passed too
            depth = self.window.mode_depth(self.keys)
            extra = (depth,) if depth else ()
            return all(
                self.window.row_fits([option_label(self.path, self.meta, o, language)
                                      for o in offered], *extra)
                for language in i18n.LANGUAGES)
        return fits

    def fits_every_state(self, states):
        """fits_one_row for options that follow another setting: every state's options fit."""
        def fits():
            return all(self.fits_one_row(state)() for state in states)
        return fits

    # options that follow another setting (#51, `option_when` / `option_same_as`) -----------
    def keep(self, value):
        """Show a stored value: as the option it runs as (`option_same_as`), kept unchanged
        until another option is chosen."""
        self.kept = value
        self._shown_kept = None
        self.refresh_options()

    def _widget_options(self):
        if self.kind == 'button_group':
            return self.widget.options()
        return [self.widget.itemData(i) for i in range(self.widget.count())]

    def _show_option(self, option, visible):
        if self.kind == 'button_group':
            self.widget.set_option_visible(option, visible)
            return
        # a dropdown: the row leaves the list, and is disabled so the arrow keys and the wheel
        # of a closed dropdown skip it too (an option greyed for its requirement stays greyed)
        index = self._widget_options().index(option)
        self.widget.set_item_hidden(index, not visible)
        self.widget.set_item_enabled(index, visible and option not in self.greyed,
                                     self.greyed.get(option, ''))

    def shown_options(self):
        """The options in view now, in order (a button group's or a dropdown's)."""
        if self.kind == 'button_group':
            return self.widget.visible_options()
        return [o for i, o in enumerate(self._widget_options())
                if not self.widget.is_item_hidden(i)]

    def tip_options(self):
        """The options the tooltip's list names (#55): those in view, not the stored value that
        is no option (it has no help)."""
        if self.kind not in ('button_group', 'dropdown'):       # (the cards say it themselves, #255)
            return []
        return [o for o in self.shown_options() if o != self.extra_option]

    def refresh_tooltip(self):
        """The tooltip names the options in view now."""
        field = getattr(self, 'field', None)
        if field is not None and self.meta.get('option_help'):
            field.set_description(self.tooltip_text())

    def tooltip_text(self):
        """The setting's tooltip, with what this computer says about its automatic number."""
        text = setting_tooltip(self.path, self.meta, self.tip_options())
        help_of = AUTO_HELP.get(self.meta.get('auto_from'))
        if help_of is None:
            return text
        kept = self.over_limit
        return '\n\n'.join((text, help_of(None if kept is None else kept[0])))

    # a stored number over this computer's limit (#435) --------------------------------------
    over_limit = None       # (the stored number, what the field showed for it)

    def keep_over_limit(self, stored):
        """The field has just been given `stored`. Over its maximum it shows the maximum, and the
        stored number stays the value for as long as the field shows that."""
        self.over_limit = None
        if self.meta.get('auto_from') in AUTO_LIMITS and isinstance(stored, int) \
                and stored > self.spin.maximum():
            self.over_limit = stored, self.spin.lineEdit().text()

    def forget_changed_over_limit(self):
        """At an Apply: the number over the limit is gone when the field shows another value."""
        if self.over_limit is not None and self.raw() != self.over_limit[1]:
            self.over_limit = None
            self.field.set_description(self.tooltip_text())

    def refresh_options(self):
        """Offer the options of the controlling setting's current value; the option selected
        stays in view. A kept stored value follows to the option it runs as now."""
        if self.option_controller is None or self.kind not in ('button_group', 'dropdown'):
            return
        self.offer_current_options()
        self.refresh_tooltip()

    def offer_current_options(self):
        values = self.window.shown_value
        current = self.widget.value()
        selected = current
        if self.kept is not None:
            if self._shown_kept is None or current == self._shown_kept:
                selected = config_models.option_shown_as(self.keys, self.kept, values)
                if selected not in self._widget_options():
                    selected = self.kept
                self._shown_kept = selected
            else:
                self.kept = None            # another option was chosen since
        availability = config_models.option_availability(self.keys, self.window.environment,
                                                         values)
        for option in self._widget_options():
            verdict = availability.get(option)
            self._show_option(option, option == selected or verdict is None
                              or not verdict.hidden)
        if selected != current:
            self.widget.set_value(selected)

    def choices(self, stored, offered):
        """([(value, label)], selected value) of a button group or a dropdown, the stored value
        added as one more choice (and selected) when it is not an option."""
        meta = self.meta
        if meta.get('options_from'):
            items = list(options_from(meta['options_from']))
        else:
            items = [(o, option_label(self.path, meta, o)) for o in offered]
        values = [value for value, _label in items]
        stored = on_off(stored, values)
        if stored is not None and stored not in values:
            self.extra_option = stored
            if self.kind == 'dropdown':
                text = translate('settings_window', '{value} (not an available option)').format(
                    value=stored)
            else:
                text = str(stored)
            items.append((stored, text))
        return items, stored

    def build_widget(self, stored, offered, greyed):
        meta, window, kind = self.meta, self.window, self.kind
        if kind == 'place':
            return PlaceButton(stored)
        if kind == 'toggle':
            return Toggle(self.label, bool(stored))
        if kind == 'number':
            low = meta.get('min', 0)
            if meta.get('unlimited') is not None and low <= meta['unlimited']:
                low = meta['unlimited'] + 1     # the sentinel is the toggle's, not a number
            if meta.get('auto_text'):
                low = meta['min'] - 1           # one under the range: automatic (null)
            high = meta.get('max', 2 ** 31 - 1)
            if meta.get('auto_from') in AUTO_LIMITS:
                high = min(high, AUTO_LIMITS[meta['auto_from']]())
            args = (low, high, meta.get('step', 1), stored)
            unit = (meta.get('suffix') or '').strip()
            widget = number_with_unit(*args, unit) if unit else NumberInput(*args)
            if meta.get('auto_text'):
                widget.set_automatic_text(setting_text(self.path, meta['auto_text']).format(
                    value=AUTO_VALUES[meta['auto_from']]()))
            return widget
        if kind == 'slider':
            return LabeledSlider(meta.get('min', 0), meta.get('max', 100), meta.get('step', 1),
                                 stored, (meta.get('suffix') or '').strip())
        if kind == 'decimal':
            args = (meta.get('min', 0.0), meta.get('max', 1.0), meta.get('step', 0.1),
                    meta.get('decimals', 2), stored)
            unit = (meta.get('suffix') or '').strip()
            if unit:
                return number_with_unit(args[0], args[1], args[2], stored, unit, decimals=args[3])
            return DecimalInput(*args)
        if kind in ('button_group', 'dropdown'):
            items, selected = self.choices(stored, offered)
            if kind == 'button_group':
                # a mode switch: Fomantic `top attached buttons` over its segment (#59)
                group = ButtonGroup(items, selected,
                                    attached='top' if meta.get('mode_switch') else None)
                for option, reason in greyed.items():
                    group.set_option_enabled(option, False, reason)
                return group
            dropdown = Dropdown(items, selected)
            for index, (option, _label) in enumerate(items):
                if option in greyed:
                    dropdown.set_item_enabled(index, False, greyed[option])
            return dropdown
        if kind == 'style_cards':
            return StyleCards([(o, option_label(self.path, meta, o), option_help(self.path, meta, o))
                               for o in offered], stored, compositor=composited())
        if kind == 'editable_dropdown':
            return EditableDropdown(meta['suggestions'], stored)
        if kind == 'textarea':
            return TextArea(stored or '', meta.get('rows') or 4)
        if kind == 'list':
            editor = settings_widgets.make_list_editor(meta['list'])
            editor.set_value(stored)
            return editor
        if kind == 'hotkey_list':
            editor = HotkeyListEditor(window.capture_source_for_widgets)
            editor.set_value(stored)
            return editor
        if kind == 'hotkey':
            editor = WinHotkeyInput(window.capture_source_for_widgets)
            editor.set_text(stored)
            return editor
        if kind == 'sound_device':
            editor = SoundDeviceInput()
            editor.set_value(stored)
            return editor
        if kind == 'path':
            editor = SettingPathField(
                meta['path'], default_text=path_default(meta),
                unset_text=meta.get('unset_text') or None, env=meta.get('env') or None,
                start_folder=browse_start(meta), clear_text=meta.get('clear_text'))
            editor.set_value(stored)
            return editor
        edit = TextInput('' if stored is None else str(stored))
        if meta.get('placeholder'):
            edit.setPlaceholderText(meta['placeholder'])
        if meta.get('secret'):
            # #48: the field only takes input. A stored key is never put back on the screen.
            edit.setEchoMode(QLineEdit.Password)
            edit.setText('')
            edit.setPlaceholderText(key_placeholder())
        return edit

    def error_targets(self):
        """The widgets that turn red with the field, when not just the control itself."""
        widget = self.widget
        if self.kind == 'path':
            return [widget]         # it shows a problem of its own as well (PathField, #286)
        if self.kind == 'hotkey':
            return [widget.display]
        if self.kind in ('list', 'hotkey_list'):
            inner = widget if self.kind == 'list' else widget.editor
            return [inner.view if hasattr(inner, 'view') else inner.area]
        return None

    @property
    def spin(self):
        """The number input of a number or decimal setting (its unit, if any, is its right label)."""
        return self.widget

    # reading and writing -------------------------------------------------------------------
    def changed_signals(self):
        widget, kind = self.widget, self.kind
        if kind == 'toggle':
            return [widget.toggled]
        if kind in ('number', 'decimal'):
            signals = [self.spin.valueChanged, self.spin.lineEdit().textChanged]
            if self.unlimited_toggle is not None:
                signals.append(self.unlimited_toggle.toggled)
            return signals
        if kind in ('button_group', 'slider', 'style_cards'):
            return [widget.valueChanged]
        if kind == 'dropdown':
            return [widget.currentIndexChanged]
        if kind == 'editable_dropdown':
            return [widget.currentIndexChanged, widget.editTextChanged]
        if kind == 'textarea':
            return [widget.textChanged]
        if kind == 'list':
            return [widget.changed]
        if kind == 'hotkey_list':
            return [widget.editor.changed]
        if kind in ('hotkey', 'sound_device', 'path', 'place'):
            return [widget.changed]
        return [widget.textChanged]

    def edited(self, *_):
        """Every signal of `changed_signals` comes here (SettingsWindow.wire_validation)."""
        self.window.setting_edited(self)

    def raw(self):
        """What the widget shows, untyped; never raises on half-typed input."""
        widget, kind = self.widget, self.kind
        if kind == 'toggle':
            return widget.isChecked()
        if kind in ('number', 'decimal'):
            if self.is_unlimited:
                return str(self.unlimited)
            if self.is_automatic:
                return ''
            return self.spin.lineEdit().text()
        if kind in ('button_group', 'dropdown', 'editable_dropdown', 'sound_device', 'slider',
                    'style_cards', 'place'):
            return widget.value()
        if kind == 'textarea':
            return widget.toPlainText()
        if kind in ('list', 'hotkey_list'):
            return config_models.list_items(widget.value())     # always the list of items
        return widget.text()

    def peek(self):
        """The typed value now, without committing pending list input (a list setting: its
        list of items, empty when there are none)."""
        if self.kind in ('list', 'hotkey_list'):
            return self.raw()
        return self.value()

    def flush(self):
        """Commit what is typed into a list editor but not yet added."""
        if self.kind == 'list':
            self.widget.flush()
        elif self.kind == 'hotkey_list':
            self.widget.editor.flush()

    def value(self):
        """The typed value to store."""
        kind = self.kind
        if kind == 'toggle':
            return bool(self.widget.isChecked())
        if kind == 'number':
            if self.is_automatic:
                return None
            if self.over_limit is not None and self.raw() == self.over_limit[1]:
                return self.over_limit[0]       # not changed by the user (#435)
            return self.unlimited if self.is_unlimited else int(self.spin.value())
        if kind == 'decimal':
            return float(self.spin.value())
        if kind == 'slider':
            return int(self.widget.value())
        if kind == 'place':
            return self.widget.value()
        if kind in ('button_group', 'dropdown', 'sound_device'):
            shown = self.widget.value()
            if self.kept is not None and shown == self._shown_kept:
                return self.kept        # #51: a stored value shown as the option it runs as
            return shown
        self.flush()
        if kind in ('list', 'hotkey_list'):
            return self.raw()
        return self.raw() or None

    def unplaced(self, value):
        """A stored value equal to the setting's placeholder is shown empty: the placeholder is
        the address an empty field stands for (#86), so the field must not look typed."""
        placeholder = self.meta.get('placeholder')
        return None if placeholder and value == placeholder else value

    def set_value(self, value):
        kind, widget = self.kind, self.widget
        value = self.unplaced(value)
        if value is None and kind not in ('dropdown', 'button_group', 'sound_device', 'list',
                                          'hotkey_list', 'hotkey'):
            value = self.meta.get('value')
        if kind == 'toggle':
            widget.setChecked(bool(value))
        elif kind == 'number':
            if self.unlimited_toggle is not None:
                self.unlimited_toggle.setChecked(value == self.unlimited)
                if self.is_unlimited:
                    return
            self.spin.setValue(int(value) if value else 0)
            self.keep_over_limit(value)
            if self.meta.get('auto_from') in AUTO_HELP:
                self.field.set_description(self.tooltip_text())
        elif kind == 'decimal':
            self.spin.setValue(float(value) if value else 0.0)
        elif kind == 'slider':
            widget.setValue(int(value) if value else widget.minimum())
        elif kind == 'place':
            widget.set_value(value)
        elif kind in ('button_group', 'style_cards'):
            widget.set_value(on_off(value, widget.options()))
        elif kind in ('dropdown', 'editable_dropdown'):
            values = [widget.itemData(i) for i in range(widget.count())]
            widget.set_value(on_off(value, values))
        elif kind == 'textarea':
            widget.setPlainText('' if value is None else str(value))
        elif kind in ('list', 'hotkey_list'):
            widget.set_value(value)
        elif kind == 'hotkey':
            widget.set_text(value)
        elif kind in ('sound_device', 'path'):
            widget.set_value(value)
        elif self.meta.get('secret'):
            widget.setText('')
            widget.setPlaceholderText(key_placeholder())
        else:
            widget.setText('' if value is None else str(value))
        if self.option_controller is not None and kind in ('button_group', 'dropdown'):
            self.keep(widget.value())       # #51: shown as the option it runs as

    def validate(self):
        """A message in the interface language saying what is wrong, or None."""
        kind, widget = self.kind, self.widget
        if self.extra_option is not None and self.peek() == self.extra_option:
            return config_models.option_error(self.extra_option)
        if kind in ('number', 'decimal') and not self.is_unlimited and not self.is_automatic \
                and not self.spin.hasAcceptableInput():
            spin = self.spin
            if kind == 'number':
                return translate('settings_window',
                                 'Enter a whole number from {low} to {high}').format(
                    low=self.meta['min'] if self.meta.get('auto_text') else spin.minimum(),
                    high=spin.maximum())
            return translate('settings_window', 'Enter a number from {low} to {high}').format(
                low=f'{spin.minimum():.{spin.decimals()}f}',
                high=f'{spin.maximum():.{spin.decimals()}f}')
        if kind == 'list':
            return widget.error() or None
        if kind == 'hotkey_list':
            if not widget.editor.rows():
                return config_models.no_hotkey_error()
            return widget.editor.error() or None
        if kind == 'hotkey':
            return widget.error() or None
        check = config_models.FORMAT_CHECKS.get(self.meta.get('format'))
        if check is not None:
            return check(self.raw()) or None
        return None

    def show_option_help(self, *_):
        """The selected option's sentence as the field's hint (cleared when it has none)."""
        self.field.set_hint(option_help(self.path, self.meta, self.peek()))


class PageLink:
    """What the form shows of a list that a tab of another page edits (`ui(edited_in=...)`, #224): its
    title and tooltip as before, and a button with the number of items that opens the tab."""
    ICON = 'book-open-text'

    def __init__(self, keys, meta, requested):
        self.keys, self.path = keys, '.'.join(keys)
        self.where = meta['edited_in']
        self.button = Button('', icon=self.ICON)
        self.button.setObjectName(f'{"_".join(keys)}_link')
        self.button.setAutoDefault(False)
        self.button.clicked.connect(lambda _checked=False: requested.emit(self.where))
        title = setting_text(self.path, meta.get('title') or keys[-1])
        self.field = Field(title, self.button, setting_tooltip(self.path, meta, []),
                           min_control_height=theme.row_min_height(), stretch_control=False)
        self.field.setObjectName(f'{"_".join(keys)}_field')
        self.refresh()

    def refresh(self):
        count = len(config_models.list_items(ConfigManager.get_config_value(*self.keys)))
        if self.where == 'words':       # literals: lupdate takes a plural from the call only
            text = translate('settings_window', 'Edit in the Dictionary (%n word(s))', '', count)
        else:
            text = translate('settings_window', 'Edit in the Dictionary (%n rule(s))', '', count)
        if text != self.button.text():
            self.button.setText(text)


# -- the window ----------------------------------------------------------------------------------

class SettingsWindow(Window):
    FRAMELESS = False

    settings_closed = Signal()
    settings_applied = Signal(str, list)     # (strongest apply level, the changed paths)
    restart_requested = Signal()
    page_requested = Signal(str)             # the `edited_in` of a list whose button was pressed
    # #254: the ids of the editing view's windows while it is open, [] when it has ended
    place_windows_changed = Signal(object)

    def __init__(self, environment=None, at_once=True):
        """at_once False: the window is made in short pieces (#409), because all of it takes 1 to 4 s and
        nothing else gets the GUI thread meanwhile. Whoever makes it calls `build_piece()` until that says
        False, or `finish()` for all the rest, and nobody else sees the window before."""
        super().__init__(translate('settings_window', 'Settings'), *PREFERRED_SIZE)
        self.environment = environment or config_models.current_environment()
        self.unfinished = []        # generators that end what a Setting has begun (the model list)
        self._building = self._build()
        if at_once:
            self.finish()

    def build_piece(self):
        """One piece; False when the window is complete."""
        try:
            next(self._building)
        except StopIteration:
            return False
        return True

    def finish(self):
        while self.build_piece():
            pass

    def _build(self):
        """A subclass goes on after `yield from super()._build()`."""
        self.schema = ConfigManager.get_schema()
        self.capture_source = None
        self.hotkey_controller = None
        self.settings = {}
        self.links = {}             # path -> PageLink of a list another page edits (#224)
        self.sections = []
        self.rows = []              # the FieldRows (`ui(row=...)`)
        self.mode_blocks = {}       # mode switch path -> its field + segment (#59)
        self.mode_segments = {}     # mode switch path -> its AttachedSegment (#59)
        self.panels = []            # the blocks of `ui(panel=...)` (#65: the model list)
        self.model_controller = None
        self.tab_categories = []
        self.tab_pages = {}
        self.saved_values = None
        self.hotkey_connected = False
        self.category_fields = {}
        self.category_settings = {}
        self.messages = {}          # path -> what is wrong with its value, as the last check found
        self.unapplied = set()      # the settings marked as not applied yet
        self._restart_settings = None   # see pending_restart
        self._apply_and_restart = False     # while restart_clicked() runs
        self.shared = []            # the settings that share a field with another (`ui(beside=...)`)
        self.check_everything = True    # the next edit checks the whole form (setting_edited)
        self.upgrade_asked = False
        self.place_editor = None    # the view of 「調整位置」 (ui/label_editor.py), from its first use
        self._place_edit = None     # while it is open: what to come back to (adjust_place)
        self._place_return = 'front'    # ... and how
        self._hinted_field = None   # the field that says why the view did not open
        self._handle = self._followed = None    # the QWindow and the QScreen that follow_screen listens to
        self.recording_provider = None  # () -> bool: a dictation is under way (main.py)
        yield
        self.build_schema_notice()
        yield
        yield from self.build_tabs()
        self.running_engine = lambda: None      # set_engine_provider
        self.token_budget = TokenBudget(self)
        yield
        self.build_action_bar()
        yield
        self.wire_conditions()
        yield
        self.apply_conditions()
        yield
        self.refresh_tabs()
        yield
        self.wire_validation()
        yield
        self.build_transfer_block()
        self.build_wayland_block()
        self.build_run_as_admin_block()
        yield
        self.fit_to_screen()
        self.mark_clean()
        self.refresh_scopes()

    # building (generators: each `yield` ends a piece) -------------------------------------------
    def build_tabs(self):
        self.tabs = VerticalTabs()
        self.main_layout.addWidget(self.tabs, 1)
        base = max(1, self.fontInfo().pixelSize())
        for category in self.schema:
            page, layout = new_page()
            layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM * 0.4, base))
            self.tabs.addTab(page, tab_title(category), tab_icon(category, base))
            self.tab_categories.append(category)
            self.tab_pages[category] = page
            yield from self.fill_tab(category, layout)
            layout.addItem(QSpacerItem(0, theme.px(theme.FIELD_MARGIN_EM * 2, base),
                                       QSizePolicy.Minimum, QSizePolicy.Expanding))

    def fill_tab(self, tab, layout):
        """The fields of one tab (its own category's settings, then those that declare `tab`
        for it), a dividing header before the first of each section. A setting keeps the keys
        of its own category whichever tab shows it.

        A mode switch (`ui(mode_switch=True)`, 0.2.1 #59) is followed by its attached segment,
        and the settings of its modes (mode_container) go into that segment instead of the
        page; the rest of the rules (sections, rows) apply inside a segment as on the page."""
        current = None       # the section being built: only an entry with a section changes it
        row = None           # (container, name, FieldRow) while settings name the same `row`
        self.category_fields[tab] = []
        self.category_settings[tab] = []
        entries = [entry for entry in tab_settings(self.schema, tab)
                   if widget_kind(entry[3]) is not None]
        switches = {'.'.join(part for part in entry[:3] if part) for entry in entries
                    if entry[3].get('mode_switch')}
        self.building_switches = switches      # mode_depth, while this tab's settings are made
        # What goes where, in display order: container (a mode switch's path, None for the
        # page) -> widgets. Collected first and laid out at the end, because a mode's settings
        # may be declared before their switch.
        items = {None: []}
        # `ui(beside=...)`: after the others, so that the field it stands in exists
        entries.sort(key=lambda entry: bool(entry[3].get('beside')))
        for category, sub_category, key, meta in entries:
            yield
            while self.unfinished:
                yield from self.unfinished.pop(0)
            keys = tuple(part for part in (category, sub_category, key) if part)
            if meta.get('beside'):      # nothing of its own on the page: no field, no header
                setting = Setting(self, category, sub_category, key, meta)
                setting.tab = tab
                self.settings[setting.path] = setting
                self.category_settings[tab].append(setting)
                self.shared += [s for s in (setting.anchor, setting) if s not in self.shared]
                continue
            container = mode_container(keys, switches)
            target = items.setdefault(container, [])
            section = meta.get('section')
            if section and section != current:
                header = DividingHeader(section_title(section))
                header.setObjectName(f'{tab}_{section}_header')
                target.append(header)
                self.sections.append((header, []))
                current = section
                row = None
            if meta.get('edited_in'):       # #224: only a way to the page that edits it
                link = PageLink(keys, meta, self.page_requested)
                self.links[link.path] = link
                self.category_fields[tab].append(link.field)
                target.append(link.field)
                row = None
                continue
            setting = Setting(self, category, sub_category, key, meta)
            setting.tab = tab
            self.settings[setting.path] = setting
            self.category_fields[tab].append(setting.field)
            self.category_settings[tab].append(setting)
            if meta.get('row'):      # 0.2.1 #35: side by side with the neighbour of the same row
                if row is None or row[:2] != (container, meta['row']):
                    holder = FieldRow(layout.spacing())
                    holder.setObjectName(f'{tab}_{meta["row"]}_row')
                    target.append(holder)
                    self.rows.append(holder)
                    row = (container, meta['row'], holder)
                row[2].add_field(setting.field)
            elif meta.get('mode_switch'):
                row = None
                target.append(self.build_mode_block(setting, layout.spacing())[0])
            else:
                row = None
                target.append(setting.field)
            if setting.panel is not None:   # #65: a block of its own right after the field
                setting.panel.hide()        # until refresh_tabs shows it with its field
                target.append(setting.panel)
            if section:
                self.sections[-1][1].append(setting)
            if setting.kind == 'hotkey':
                self.win_hotkey_panel = WinHotkeyPanel()
                self.win_hotkey_setting = setting
                target.append(self.win_hotkey_panel)
        while self.unfinished:
            yield from self.unfinished.pop(0)
        for container, widgets in items.items():
            yield
            target = layout if container is None else self.mode_segments[container].content_layout
            for widget in widgets:
                target.addWidget(widget)

    def build_mode_block(self, setting, spacing):
        """A mode switch's field with its bottom attached segment right under the buttons (no
        gap, as wide as the button group); returns (the block, the segment)."""
        block = QWidget()
        block.setObjectName(f'{setting.prefix}_block')
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 0, 0, 0)
        block_layout.setSpacing(0)
        margins = setting.field.layout().contentsMargins()
        setting.field.layout().setContentsMargins(margins.left(), margins.top(),
                                                  margins.right(), 0)
        block_layout.addWidget(setting.field)
        segment = AttachedSegment(spacing=spacing)
        segment.setObjectName(f'{setting.prefix}_segment')
        if setting.meta.get('option_help'):
            # between the buttons and the segment the line would part the two: it opens the segment
            segment.content_layout.addWidget(setting.field.hint_label)
        holder = QVBoxLayout()
        holder.setContentsMargins(margins.left(), 0, margins.right(), margins.bottom())
        holder.addWidget(segment)
        block_layout.addLayout(holder)
        self.mode_blocks[setting.path] = block
        self.mode_segments[setting.path] = segment
        return block, segment

    def build_schema_notice(self):
        """The Message above the tabs about the file's schema version (rc.7 item 1): a newer
        file is read-only; an upgrade whose questions nobody has answered runs on the defaults."""
        self.schema_notice = Message(translate('settings_window', SCHEMA_NOTICE_TITLE), '',
                                     parent=self)
        self.schema_notice.setObjectName('settings_schema_notice')
        self.schema_notice.hide()
        self.refresh_schema_notice()

    @staticmethod
    def schema_state():
        """ConfigManager's UpgradeState, or None while no configuration is loaded."""
        try:
            return ConfigManager.get_upgrade_state()
        except RuntimeError:
            return None

    def is_read_only(self):
        state = self.schema_state()
        return bool(state and state.read_only)

    def refresh_schema_notice(self):
        try:
            notices = ConfigManager.get_notices()
        except RuntimeError:
            notices = []
        notice = self.schema_notice
        notice.setText('\n'.join(notices))
        notice.set_variant('warning' if self.is_read_only() else 'info')
        # In the layout (above the tabs) only while there is something to say, so the window's
        # structure is the pinned one (tabs, restart message, action bar) the rest of the time.
        in_layout = self.main_layout.indexOf(notice) >= 0
        if notices and not in_layout:
            self.main_layout.insertWidget(0, notice)
        elif not notices and in_layout:
            self.main_layout.removeWidget(notice)
        notice.setVisible(bool(notices))

    def showEvent(self, event):
        super().showEvent(event)
        self.follow_screen()
        if self._place_edit is not None:    # #254: shown while the view is open, by whoever asked
            self.end_place_editor('shown')
        if self._hinted_field is not None:  # ... and what was true at the last press may not be now
            self._hinted_field.set_hint('')
            self._hinted_field = None
        self.token_budget.window_shown()    # #3: the counters load no tokenizer while hidden
        self.refresh_restart_notice()       # #486: something else may have written the settings
        # The upgrade's questions are asked the first time the window is shown, never while
        # it is only built (a start into the tray has nothing to ask a person about).
        if not self.upgrade_asked:
            QTimer.singleShot(0, self.ask_upgrade_questions)

    def ask_upgrade_questions(self):
        """Show the questions of the configuration upgrade in ONE modal, once per window.

        Apply saves the answers through ConfigManager.answer_upgrade (the file is then in the new
        version and nobody asks again); dismissing it leaves the recommended answers in use and
        the notice above the tabs, and the same questions come back at the next start."""
        if self.upgrade_asked:
            return
        state = self.schema_state()
        if state is None or state.read_only or not state.pending:
            return
        self.upgrade_asked = True
        modal = ChoiceModal(translate('settings_window', UPGRADE_TITLE),
                            translate('settings_window', UPGRADE_TEXT), self)
        for question in state.pending:
            options = []
            for option in question.options:
                label = translate('config_upgrade', option.label)
                if option.value == question.default:
                    label = translate('settings_window', RECOMMENDED).format(option=label)
                options.append((option.value, label))
            modal.add_choice(question.id, translate('config_upgrade', question.title),
                             translate('config_upgrade', question.explanation), options,
                             value=question.default)
        modal.add_action(translate('settings_window', 'Decide later'), REJECT)
        modal.add_action(translate('settings_window', 'Apply'), 'accept', primary=True)
        try:
            modal.exec()
            role, answers = modal.clicked_role(), modal.choices()
        finally:
            modal.dispose()
        if role == 'accept':
            try:
                ConfigManager.answer_upgrade(answers)
            except SAVE_ERRORS as error:
                cannot_save(self, error)
            else:
                self.update_widgets_from_config()
                self.mark_clean()
        self.refresh_schema_notice()

    def build_action_bar(self):
        # A plain button like Apply: the default grey ui button, no variant. The label is the
        # short word; the full sentence is the tooltip.
        self.reset_button = Button(translate('settings_window', 'Revert'))
        self.reset_button.setObjectName('settings_reset_button')
        self.reset_button.setToolTip(translate('settings_window', 'Reset to saved settings'))
        self.reset_button.clicked.connect(self.reset_settings)
        self.apply_button = Button(translate('settings_window', 'Apply'))
        self.apply_button.setObjectName('settings_apply_button')
        self.apply_button.clicked.connect(self.apply_settings)
        self.ok_button = Button(translate('settings_window', 'OK'), 'primary')
        self.ok_button.setObjectName('settings_ok_button')
        self.ok_button.clicked.connect(self.ok_clicked)
        group = Buttons()
        group.add_button(self.apply_button)
        group.add_button(self.ok_button)
        for button in (self.reset_button, self.apply_button, self.ok_button):
            button.setAutoDefault(True)
        self.ok_button.setDefault(True)
        # #486: what waits for a restart, said once for the whole window, whatever tab is in front
        # (#505: a `ui labeled button`, so that both are of one height; grey: one main action in a row, and
        # that is OK)
        self.restart_pair = LabeledButton(translate('settings_window', 'Restart now'), colour='orange')
        self.restart_notice, self.restart_now_button = self.restart_pair.label_widget, self.restart_pair.button
        self.restart_notice.setObjectName('settings_restart_notice')
        self.restart_now_button.setObjectName('settings_restart_now_button')
        # the button's own signal: that of the pair comes for a click on the label too, which only tells
        self.restart_now_button.clicked.connect(self.restart_clicked)
        self.restart_pair.hide()
        self.action_row = row = QHBoxLayout()
        row.addWidget(self.reset_button)    # in the corner: a notice never moves it
        row.addWidget(self.restart_pair)
        row.addStretch(1)
        row.addWidget(group)
        self.main_layout.addLayout(row)

    def wire_conditions(self):
        """Settings that other settings' values decide: re-evaluated on every such edit."""
        self.ruled = [s for s in self.settings.values() if config_models.has_rules(s.keys)]
        controlling = {c['setting'] for s in self.settings.values()
                       for c in config_models.conditions_of(s.keys)}
        # #51: settings whose options follow another one
        self.option_ruled = [s for s in self.settings.values()
                             if s.option_controller is not None]
        controlling |= {s.option_controller for s in self.option_ruled}
        # #383: settings that also apply when the server says that it uses them
        if any(s.meta.get('request_field') for s in self.ruled):
            controlling |= set(config_models.SERVER_SETTINGS)
            self.token_budget.serverAnswered.connect(self.refresh_conditions)
        # a control beside a setting may follow what that one shows (`follow`, place_button.py)
        for setting in self.settings.values():
            if setting.anchor is not None and hasattr(setting.widget, 'follow'):
                self.wire_follower(setting)
            if setting.kind == 'place':
                setting.widget.clicked.connect(
                    lambda _checked=False, chosen=setting: self.adjust_place(chosen))
        for path in controlling:
            if path in self.settings:
                for signal in self.settings[path].changed_signals():
                    signal.connect(self.refresh_conditions)
        for panel in self.panels:       # a panel that follows settings of any tab (#235)
            if hasattr(panel, 'wire'):
                panel.wire()

    def wire_follower(self, setting):
        def follow(*_):
            anchor = setting.anchor
            setting.widget.follow(anchor.peek(), ConfigManager.get_config_value(*anchor.keys))
        follow()
        for signal in setting.anchor.changed_signals():
            signal.connect(follow)

    def wire_validation(self):
        for setting in self.settings.values():
            for signal in setting.changed_signals():
                signal.connect(setting.edited)
        self.refresh_validation()

    # hooks for subclasses --------------------------------------------------------------------
    def tab_has_extra(self, category):
        """True when a subclass put more than the settings' fields into this tab."""
        return False

    # reading the configuration ---------------------------------------------------------------
    def get_config_value(self, category, sub_category, key, meta):
        """The stored value, or the schema default only when nothing (None) is stored."""
        keys = (category, sub_category, key) if sub_category else (category, key)
        value = ConfigManager.get_config_value(*keys)
        return meta.get('value') if value is None else value

    def shown_value(self, path):
        """A setting's value as the widgets show it (the stored value for one with no widget)."""
        if path in self.settings:
            return self.settings[path].peek()
        return ConfigManager.get_config_value(*path.split('.'))

    # applicability ---------------------------------------------------------------------------
    def refresh_conditions(self, *_):
        self.apply_conditions()
        self.refresh_tabs()
        self.refresh_validation()

    def apply_conditions(self):
        for setting in getattr(self, 'option_ruled', ()):
            setting.refresh_options()
        for setting in self.ruled:
            verdict = config_models.applicability(setting.keys, self.shown_value,
                                                  self.environment)
            if setting.anchor is not None:      # its own control only: the field is another's
                setting.widget.setEnabled(verdict.applies)
                # greyed, it says why; else it has the field's text, as what stands beside does
                setting.widget.setToolTip(setting.field.control.toolTip() if verdict.applies
                                          else reason_text(verdict.reason))
                continue
            setting.field.setVisible(not verdict.hidden)
            setting.field.set_enabled_with_reason(verdict.applies or verdict.hidden,
                                                  reason_text(verdict.reason))

    def refresh_tabs(self):
        """Hide section headers and tabs none of whose settings is shown; show the hotkey panel
        once a controller is set."""
        for header, members in self.sections:
            header.setVisible(any(not s.field.isHidden() for s in members))
        for path, block in self.mode_blocks.items():   # a hidden switch takes its segment along
            block.setVisible(not self.settings[path].field.isHidden())
        # #65: a panel goes with its field; one that may have nothing to say (`wanted`, #235) takes
        # no place on the page then
        for setting in self.settings.values():
            if setting.panel is not None:
                wanted = getattr(setting.panel, 'wanted', None)
                setting.panel.setVisible(not setting.field.isHidden()
                                         and (wanted is None or wanted()))
                setting.panel.setEnabled(not setting.field.disabled_reason())
        panel = getattr(self, 'win_hotkey_panel', None)
        if panel is not None:
            panel.setVisible(not self.win_hotkey_setting.field.isHidden()
                             and self.hotkey_controller is not None)
        for category in self.tab_categories:
            fields = self.category_fields[category]
            visible = (not fields or any(not f.isHidden() for f in fields)
                       or self.tab_has_extra(category))
            index = self.tabs.indexOf(self.tab_pages[category])
            if self.tabs.isTabVisible(index) != visible:
                self.tabs.setTabVisible(index, visible)

    # validation ------------------------------------------------------------------------------
    def widget_config(self):
        """A copy of the whole configuration with the widgets' values in it."""
        config = copy.deepcopy(ConfigManager.get_config_section())
        for setting in self.settings.values():
            node = config
            for part in setting.keys[:-1]:
                node = node.setdefault(part, {})
            node[setting.keys[-1]] = setting.peek()
        return config

    def model_errors(self):
        """{dotted path: message} of what the configuration models reject in the widgets' values.

        A finding that does not apply (a clash with a setting that has no effect here) is
        dropped for a setting that itself applies: it is a warning on the other one only."""
        config = self.widget_config()
        errors = {}
        for path, message, applies in config_models.findings(config, self.environment):
            if not applies and config_models.applicability(
                    path.split('.'), config, self.environment).applies:
                continue
            errors.setdefault(path, message)
        return errors

    def _plain_http_errors(self):
        """{Base URL's path: message} for an address that would carry a key unencrypted over a
        public network (#355): the connection file's rule and words. Without a key, typed or
        saved, such an address stays as it was."""
        url = (self.shown_value('model_options.api.base_url') or '').strip()
        try:
            connection_file.check_url(url)
        except connection_file.ConnectionFileError as error:
            if error.kind != connection_file.INSECURE:
                return {}           # empty, or not a URL: the field's own check says that
            cached = credentials.peek(url)
            if (self.shown_value('model_options.api.api_key') or (cached and cached[0])
                    or credentials.env_key_applies(url)):
                return {'model_options.api.base_url': '\n'.join((
                    setting_actions.import_error_text(error), translate('settings_window', PLAIN_HTTP_WHAT)))}
        return {}

    def invalid_settings(self):
        """[(Setting, message)] of the shown, enabled settings in error; every setting's field
        shows its own error, a hidden or greyed one just does not block."""
        errors = self.model_errors()
        errors.update(self._plain_http_errors())
        self.messages = {}
        for setting in self.settings.values():
            self.show_message(setting, setting.validate() or errors.get(setting.path))
        return self.blocking()

    def show_message(self, setting, message):
        if message:
            self.messages[setting.path] = message
        else:
            self.messages.pop(setting.path, None)
        # (settings beside one another share a field, #254: it shows the first message)
        setting.field.set_error(message or next(
            (self.messages[other.path] for other in self.sharing(setting) if other.path in self.messages), None))

    def sharing(self, setting):
        """The other settings whose control stands in the same field (`ui(beside=...)`)."""
        return [] if setting not in self.shared else [
            other for other in self.shared if other is not setting and other.field is setting.field]

    def blocking(self):
        """[(Setting, message)] of the settings in error that are shown and enabled now."""
        if not self.messages:
            return []
        return [(setting, self.messages[setting.path]) for setting in self.settings.values()
                if setting.path in self.messages and not setting.field.isHidden()
                and setting.control.isEnabled()]

    def refresh_validation(self, *_):
        """Check the whole form and show what it says."""
        invalid = self.invalid_settings()
        self.refresh_unapplied()
        self.show_form_state(invalid)
        self.check_everything = False

    def setting_edited(self, setting):
        """The control of one setting changed (#337: each character typed comes here). What the others
        show depends on their own values, so only this one is checked and marked, unless
        - its value can clash with another one's (config_models.CAN_CLASH, KEY_OVER_HTTP), or
        - a saved value changed without a look at the form since (_mark_setting_clean).
        A setting that decides about others is connected to `refresh_conditions` too, which checks
        the whole form."""
        if self.check_everything or setting.keys in config_models.CAN_CLASH or setting.path in KEY_OVER_HTTP:
            self.refresh_validation()
            return
        self.show_message(setting, setting.validate()
                          or config_models.field_error(setting.keys, setting.peek()))
        if self.is_unapplied(setting) != (setting in self.unapplied):
            self.unapplied ^= {setting}
            self.show_bar(setting)
            self.show_tab_mark(setting.tab)
        self.show_form_state(self.blocking())

    def show_form_state(self, invalid):
        """The buttons and their tooltip, for the settings `invalid` that block."""
        read_only = self.is_read_only()
        self.ok_button.setEnabled(not invalid and not read_only)
        self.apply_button.setEnabled(not invalid and not read_only and bool(self.unapplied))
        tip = ''
        if read_only:
            tip = translate('settings_window', READ_ONLY_TIP)
        elif invalid:
            setting, message = invalid[0]
            tip = translate('settings_window', 'Cannot apply: "{setting}" {message}').format(
                setting=setting.label, message=message)
        self.apply_button.setToolTip(tip)
        self.ok_button.setToolTip(tip)
        # (with nothing to apply it only restarts, whatever the form says)
        blocked = bool(self.unapplied) and bool(invalid or read_only)
        self.restart_now_button.setEnabled(not blocked)
        self.restart_now_button.setToolTip(tip if blocked else '')
        self.refresh_restart_notice()

    # what is unapplied -----------------------------------------------------------------------
    def widget_values(self):
        return {(s.category, s.sub_category, s.key): s.raw() for s in self.settings.values()}

    def flush_lists(self):
        for setting in self.settings.values():
            setting.flush()

    def mark_clean(self):
        """Take what the widgets show as the applied state."""
        self.flush_lists()
        for setting in self.settings.values():
            if setting.anchor is not None and hasattr(setting.widget, 'settle'):
                setting.widget.settle()     # (a control beside a setting: place_button.py)
        for setting in self.settings.values():
            setting.forget_changed_over_limit()
        self.saved_values = self.widget_values()
        self.scoped_baseline = {s.keys: s.value() for s in self.settings.values()
                                if s.scope_toggle is not None}
        self.refresh_links()
        self.refresh_validation()       # (and the restart notice)

    def refresh_links(self):
        """The lists another page edits (#224) may have become longer or shorter."""
        for link in self.links.values():
            link.refresh()

    def _mark_setting_clean(self, setting):
        """Take one setting's widget as applied (its saved form and its baseline)."""
        if self.saved_values is None:
            return
        setting.flush()
        setting.forget_changed_over_limit()
        self.saved_values[(setting.category, setting.sub_category, setting.key)] = setting.raw()
        if setting.scope_toggle is not None:
            self.scoped_baseline[setting.keys] = setting.value()
        self.check_everything = True

    def is_unapplied(self, setting):
        """Whether its widget differs from the applied state."""
        if self.saved_values is None:
            return False
        key = (setting.category, setting.sub_category, setting.key)
        return key not in self.saved_values or setting.raw() != self.saved_values[key]

    def unapplied_settings(self):
        """The settings whose widgets differ from the applied state: what Apply would write."""
        return [s for s in self.settings.values() if self.is_unapplied(s)]

    def has_unsaved_changes(self):
        return bool(self.unapplied_settings())

    def refresh_unapplied(self):
        """The unapplied marks (#94): an orange dot on each tab with some, and a bar on each such
        field. Updated in place (pages are built once, #88), with each Apply-state refresh."""
        self.unapplied = set(self.unapplied_settings())
        for setting in self.settings.values():
            self.show_bar(setting)
        for category in self.tab_categories:
            self.show_tab_mark(category)

    def show_bar(self, setting):
        marked = setting in self.unapplied or any(other in self.unapplied for other in self.sharing(setting))
        setting.field.set_bar(theme.ORANGE if marked else None)

    def show_tab_mark(self, category):
        count = sum(1 for setting in self.category_settings[category] if setting in self.unapplied)
        index = self.tabs.indexOf(self.tab_pages[category])
        news = self.unseen_news(category)
        if count:
            # orange wins over blue (#156); blue comes back once the changes are applied
            self.tabs.set_tab_mark(index, theme.ORANGE, translate(
                'settings_window', '%n change(s) not applied yet', '', count))
        elif news is not None:
            self.tabs.set_tab_mark(index, theme.BLUE, news[1])
        else:
            self.tabs.set_tab_mark(index, None)

    # news marks (#156) ---------------------------------------------------------------------
    def unseen_news(self, category):
        """(key, text) of the news on `category`'s page not looked at yet, or None."""
        news = getattr(self, 'news', {}).get(category)
        if news is None or getattr(self, 'news_seen', {}).get(category) == news[0]:
            return None
        return news

    def set_news(self, category, key, text=''):
        """Something new on `category`'s page (#156): `key` names it (a version, a model round),
        `text` says what it is (tooltip and accessible text of the blue dot); None clears it.
        The same key once looked at stays without a dot; a different one shows it again. A page
        open and in front of an active, unminimised window is being looked at, so no dot.
        What was looked at is kept in memory only, never in the configuration."""
        if not hasattr(self, 'news'):
            self.news, self.news_seen = {}, {}
            self.tabs.currentChanged.connect(self._news_looked_at)
        if category not in self.tab_pages:
            return
        self.news[category] = None if key is None else (key, text)
        if key is not None and self._page_looked_at(category):
            self.news_seen[category] = key
        self.refresh_unapplied()

    def _page_looked_at(self, category):
        return (self.tabs.currentWidget() is self.tab_pages[category] and self.isVisible()
                and not self.isMinimized() and self.isActiveWindow())

    def _news_looked_at(self, index):
        """Opening a page removes its blue dot (#156)."""
        for category, news in self.news.items():
            if news is not None and self.tabs.indexOf(self.tab_pages[category]) == index:
                self.news_seen[category] = news[0]
                self.refresh_unapplied()

    def changed_paths(self):
        self.flush_lists()
        saved = self.saved_values or {}
        missing = object()
        return [s.path for s in self.settings.values()
                if s.raw() != saved.get((s.category, s.sub_category, s.key), missing)]

    # Apply, OK, Reset ------------------------------------------------------------------------
    @staticmethod
    def level_of(path):
        """When a change of the setting takes effect; a setting the models give no level counts
        as needing a restart."""
        return config_models.apply_level(path.split('.')) or 'restart'

    def apply_settings(self, program_ends=False):
        """Write the form. Returns the strongest apply level of what changed, '' when nothing
        did, None when nothing was applied: the form is invalid, or the key or the file could not
        be written. Then the settings in force are the old ones (#400): the program must not work
        with values it said it did not take ("keep 1 recording" deletes at the next dictation).
        `program_ends`: they are only saved. Nobody is told, or an engine would start that the next run of the
        program finds on the graphics card (#505)."""
        if self.invalid_settings() or self.is_read_only():
            return None
        changed = self.changed_paths()
        if not changed:
            return ''
        # The API key lives in the credential store, never in the configuration file (#48). An
        # empty field means "unchanged": the stored key is not shown, so it cannot be emptied
        # here. It is stored (and read back) BEFORE anything of the form is in force: the store may
        # refuse it, and it may take seconds while other threads read the settings.
        values = {s.keys: s.value() for s in self.settings.values()}
        key = values.get(API_KEY, ConfigManager.get_config_value(*API_KEY))
        if key:
            base_url = values.get(BASE_URL, ConfigManager.get_config_value(*BASE_URL))
            key_before = credentials.get(base_url)
            try:
                credentials.store(base_url, key)
            except credentials.CredentialError as error:
                Modal.message(self, translate('settings_window', KEY_STORE_FAILED_TITLE), str(error))
                return None
        values[API_KEY] = None
        try:
            with ConfigManager.saved_change():
                # the baseline: what the model-scoped settings showed, so a value the user did not
                # touch is never copied into a layer (utils.set_config_values)
                ConfigManager.set_config_values(list(values.items()),
                                                baseline=getattr(self, 'scoped_baseline', None))
        except SAVE_ERRORS as error:
            if key:
                put_key_back(base_url, key_before)
            cannot_save(self, error)
            return None
        if key:
            # a key typed in is not the one the sign-in details (or an "invalid" marker) described
            app_sign_in.forget(base_url)
        self.clear_secret_fields()
        self.show_model_scoped_values()
        self.mark_clean()
        level = max((self.level_of(path) for path in changed),
                    key=config_models.APPLY_LEVELS.index)
        if not program_ends:
            self.settings_applied.emit(level, changed)
        return level

    def ok_clicked(self):
        """Apply, then close, unless the form is invalid or a restart it asked for has to be seen."""
        result = self.apply_settings()
        if result is None or (result == 'restart' and self.pending_restart):
            return
        self.close()

    # what waits for a restart (#486) -------------------------------------------------------
    @property
    def pending_restart(self):
        """The paths of what differs from the start of the program and needs a restart, in the order
        of the form, applied or not (#505): of an edit that is not applied what stands in the form counts. The
        administrator switch of Windows, which takes effect at once, is restart_state.ADMIN."""
        state = ConfigManager.restart_state()
        config = ConfigManager.get_config_section()
        if self._restart_settings is None:      # (asked for each character that is typed)
            self._restart_settings = [s for s in self.settings.values() if self.level_of(s.path) == 'restart']
        waiting = [setting.path for setting in self._restart_settings
                   if (state.is_other(setting.keys, setting.peek()) if setting in self.unapplied
                       else state.differs(setting.keys, config))]
        if state.waits(restart_state.ADMIN):
            waiting.append(restart_state.ADMIN)
        return waiting

    def restart_clicked(self):
        """「套用並重新啟動」, or 「立即重新啟動」 with nothing to apply. The program asks its questions first and
        then has the form applied (`settle_unapplied`), without a question: whoever stays at one of them has
        applied nothing. Nothing restarts when the form cannot be applied, which says so itself."""
        self.flush_lists()
        if self.has_unsaved_changes() and (self.invalid_settings() or self.is_read_only()):
            return
        self._apply_and_restart = True
        try:
            self.restart_requested.emit()
        finally:
            self._apply_and_restart = False

    def refresh_restart_notice(self):
        """Show how many settings wait for a restart, which ones in the tooltip; nothing when none."""
        waiting = self.pending_restart
        names = [translate('run_as_admin_block', 'Run as administrator')
                 if path == restart_state.ADMIN else self.settings[path].label for path in waiting]
        if names:
            self.restart_pair.set_label(translate(
                'settings_window', '%n setting(s) need a restart', '', len(names)))
            self.restart_pair.set_text(translate('settings_window', 'Apply and restart') if self.unapplied
                                       else translate('settings_window', 'Restart now'))
        self.restart_notice.setToolTip('\n'.join(f'{BULLET}{name}' for name in names))
        self.restart_notice.setAccessibleName(self.restart_notice.text() if names else '')
        said = config_models.list_separator().join(names)
        self.restart_notice.setAccessibleDescription(said)
        self.restart_now_button.setAccessibleDescription(said)
        self.restart_pair.setVisible(bool(names))

    def _admin_layer_known(self, on):
        ConfigManager.restart_state().note(restart_state.ADMIN, on)
        self.refresh_restart_notice()

    def reset_settings(self):
        """Back to what was last applied (or loaded)."""
        ConfigManager.reload_config()
        self.update_widgets_from_config()
        self.mark_clean()
        self.refresh_scopes()

    # the per-model scope (0.2.1 #13) -------------------------------------------------------
    def refresh_scopes(self):
        for setting in self.settings.values():
            setting.refresh_scope()

    def show_model_scoped_values(self):
        """After an Apply that switched the model, the model-scoped settings show the new
        model's values (an unchanged value was not copied to it: utils.set_config_values)."""
        for setting in self.settings.values():
            if setting.scope_toggle is not None:
                setting.set_value(ConfigManager.get_config_value(*setting.keys))
                self._mark_setting_clean(setting)
        self.refresh_scopes()

    def change_scope(self, setting, scope):
        """「只用於目前的模型」 on: the model in use gets its own copy of the value; off, or
        「改回所有模型的值」: its copy is removed and the value for all models is in effect. Saved
        at once; an edit not applied yet stays in the form."""
        before = ConfigManager.get_config_value(*setting.keys)
        self.flush_lists()
        key = (setting.category, setting.sub_category, setting.key)
        edited = self.saved_values is not None and setting.raw() != self.saved_values.get(key)
        try:
            with ConfigManager.saved_change():
                ConfigManager.set_scope(setting.keys, scope)
        except SAVE_ERRORS as error:        # nothing has changed: the switch goes back
            self.refresh_scopes()
            cannot_save(self, error)
            return
        after = ConfigManager.get_config_value(*setting.keys)
        if after != before:
            self._show_saved(setting, after, edited)
            self.settings_applied.emit(self.level_of(setting.path), [setting.path])
        self.refresh_scopes()

    def _show_saved(self, setting, after, edited):
        """The stored value of one setting is `after` now, and it was not the form that changed it."""
        if edited:
            # the unapplied edit stays in the field; what is applied (and the baseline an
            # Apply compares against) is now the new layer's value
            if self.saved_values is not None:
                shown = setting.value()
                setting.set_value(after)
                self._mark_setting_clean(setting)
                setting.set_value(shown)
        else:
            setting.set_value(after)
            self._mark_setting_clean(setting)

    def change_one(self, path, value):
        """A button outside the form changes one setting (#307): saved at once, applied as 「套用」 does
        it. False, with the reason on the screen, when it cannot be saved."""
        setting = self.settings[path]
        edited = self.is_unapplied(setting)
        try:
            with ConfigManager.saved_change():
                ConfigManager.set_config_value(value, *setting.keys)
        except SAVE_ERRORS as error:
            cannot_save(self, error)
            return False
        self._show_saved(setting, ConfigManager.get_config_value(*setting.keys), edited)
        self.settings_applied.emit(self.level_of(path), [path])
        return True

    # export / import (0.2.1 #14) -----------------------------------------------------------
    def build_transfer_block(self):
        """「設定檔」 at the top of the 「其他」 tab (#237): ONE field, its title over a `ui buttons`
        group of the two actions 匯出 / 匯入, each with a Phosphor tray icon. No dividing header:
        a header would make the settings under it look like part of the file. The hint is the
        tooltip of the title and of both buttons. Not in the bottom action bar, whose layout is
        fixed (.claude/rules/ui-design.md)."""
        page = self.tab_pages.get(TRANSFER_TAB)
        if page is None:
            return
        hint = translate('settings_window', TRANSFER_HINT)
        self.export_button = Button(translate('settings_window', EXPORT_BUTTON), icon=EXPORT_ICON)
        self.export_button.setObjectName('transfer_export_button')
        self.export_button.setAutoDefault(False)
        self.export_button.clicked.connect(self.export_settings)
        self.import_button = Button(translate('settings_window', IMPORT_BUTTON), icon=IMPORT_ICON)
        self.import_button.setObjectName('transfer_import_button')
        self.import_button.setAutoDefault(False)
        self.import_button.clicked.connect(lambda: self.import_settings())
        group = Buttons()
        group.setObjectName('transfer_buttons')
        group.add_button(self.export_button)
        group.add_button(self.import_button)
        field = Field(translate('settings_window', TRANSFER_TITLE), group, hint,
                      min_control_height=theme.row_min_height(), stretch_control=False)
        field.setObjectName('transfer_block')
        field.form.setObjectName('transfer_label')
        for button in (self.export_button, self.import_button):
            button.setToolTip(hint)         # a plain-text tooltip is a Fomantic popup
        self.transfer_field = field
        page.widget().layout().insertWidget(0, field)

    def build_wayland_block(self):
        """「Wayland」 at the top of Recording options (#49 steps 7 and 8): only in a Wayland session
        on Linux; the block hides itself until the desktop has said what it offers."""
        self.wayland_block = None
        page = self.tab_pages.get(WAYLAND_TAB)
        from whispernib.wayland.session import is_wayland
        if page is None or self.environment.platform != 'linux' or not is_wayland():
            return
        from whispernib.ui.wayland_block import WaylandBlock
        from whispernib.wayland import remote_keys, shortcut
        self.wayland_block = WaylandBlock(remote_keys.shared(), keys=shortcut.shared())
        page.widget().layout().insertWidget(0, self.wayland_block)

    def build_run_as_admin_block(self, exe=None, system=None, winreg=None, run=None):
        """The section 「相容性」 (Compatibility) after the settings of the 「其他」 (Misc) page
        (#159): Windows only. The arguments are the tests' stand-ins; by default the installed
        exe (None from source: the toggles are greyed with the reason) and the real Win32 calls."""
        self.run_as_admin_block = None
        page = self.tab_pages.get(RUN_AS_ADMIN_TAB)
        if page is None or self.environment.platform != 'win32':
            return
        import subprocess
        from whispernib import run_as_admin
        from whispernib.ui.run_as_admin_block import RunAsAdminBlock
        block = RunAsAdminBlock(run_as_admin.installed_exe() if exe is None else exe,
                                run_as_admin.default_system() if system is None else system,
                                winreg=winreg, run=run or subprocess.run,
                                header=False)     # 「相容性」 is the section header above (#184)
        block.layerKnown.connect(self._admin_layer_known)
        self.run_as_admin_block = block
        layout = page.widget().layout()
        layout.insertWidget(layout.count() - 1, block)       # before the page's closing spacer

    def export_settings(self):
        from whispernib import config_transfer
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, translate('settings_window', EXPORT_TITLE),
            dialog_folder.file(EXPORT_NAME, 'settings_export'),
            translate('settings_window', FILE_FILTER))
        if not path:
            return
        dialog_folder.used('settings_export', path)
        try:
            config_transfer.export_to(ConfigManager._require(), path)
        except OSError as e:
            Modal.message(self, translate('settings_window', EXPORT_TITLE),
                          translate('settings_window', EXPORT_FAILED).format(
                              reason=e))

    def import_settings(self, path=None):
        """Pick a file, review its differences (ui.review_dialog), apply the ticked ones."""
        from whispernib import config_transfer
        from whispernib.ui.review_dialog import IMPORT, ReviewDialog
        title = translate('settings_window', IMPORT_TITLE)
        if self.is_read_only():
            return
        if self.has_unsaved_changes() and not Modal.confirm(
                self, title, translate('settings_window', IMPORT_DISCARDS)):
            return
        if not path:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getOpenFileName(
                self, title, dialog_folder.folder('settings_export', 'settings_import'),
                translate('settings_window', FILE_FILTER))
            dialog_folder.used('settings_import', path)
        if not path:
            return
        manager = ConfigManager._require()
        try:
            prepared = config_transfer.read_import(path)
        except config_transfer.ImportError_ as e:
            Modal.message(self, title, translate('settings_window', IMPORT_FAILED).format(
                reason=e))      # (it may quote the file: a Modal shows a text as it is)
            return
        rows = config_transfer.import_review_rows(manager, prepared)
        if not rows:
            Modal.message(self, title, translate('settings_window', IMPORT_SAME))
            return
        dialog = ReviewDialog(rows, IMPORT, os.path.basename(path), self)
        try:
            if dialog.exec() != ReviewDialog.Accepted:
                return
        finally:
            dialog.dispose()
        ticked = [row for row in rows if row.checked]
        if not ticked:
            return
        try:
            with ConfigManager.saved_change():
                config_transfer.apply_import(ConfigManager, rows)
        except SAVE_ERRORS as error:
            cannot_save(self, error)
            return
        self.update_widgets_from_config()
        self.mark_clean()
        self.refresh_scopes()
        changed = sorted({row.path for row in ticked if row.model is None})
        if changed:
            level = max((self.level_of(p) for p in changed), key=config_models.APPLY_LEVELS.index)
            self.settings_applied.emit(level, changed)

    def clear_secret_fields(self):
        """After an Apply the typed key is in the store, not on the screen (#48)."""
        for setting in self.settings.values():
            if setting.meta.get('secret'):
                setting.set_value(None)

    def update_widgets_from_config(self):
        for setting in self.settings.values():
            setting.set_value(ConfigManager.get_config_value(*setting.keys))
        self.refresh_conditions()

    # keys and closing ------------------------------------------------------------------------
    def keyPressEvent(self, event):
        if event.isAutoRepeat() and event.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
            event.accept()      # a key still held after it closed or answered something else (#400)
        elif event.key() == Qt.Key_Escape:
            self.close()
            event.accept()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not isinstance(self.focusWidget(), ENTER_OWNERS) and self.ok_button.isEnabled():
                self.ok_button.click()
            event.accept()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._place_edit is not None:
            # #254: closed while the view is open. The form is unchanged; the window comes back
            # first only when it has to ask about unapplied changes (which may keep it open)
            self._place_return = 'front' if self.has_unsaved_changes() else None
            self.place_editor.end(False)
        for setting in self.settings.values():
            capture = getattr(setting.widget, 'capture', None)
            if capture is not None and capture.is_recording():
                capture.stop(cancel=True)
        if not self.settle_unapplied():
            event.ignore()
            return
        self.settings_closed.emit()
        super().closeEvent(event)

    def settle_unapplied(self, program_ends=False):
        """Ask about the edits that are not applied; False when the user stays with them. Without edits
        it asks nothing, so a second call (the close of the window at the end of the program) is silent.
        `program_ends`: settings that need a restart are saved like any other then; without it the window
        stays, because its message about the restart has to be seen. After 「套用並重新啟動」 it asks nothing."""
        if self.is_read_only() and self.has_unsaved_changes():
            # nothing can be saved to a newer file: the edits are dropped, not offered
            self.update_widgets_from_config()
            self.mark_clean()
        if not self.has_unsaved_changes():
            return True
        answer = 'apply' if program_ends and self._apply_and_restart else ask_unapplied(self)
        if answer == 'apply':
            level = self.apply_settings(program_ends)
            return level is not None and (program_ends or level != 'restart' or not self.pending_restart)
        if answer == 'discard':
            ConfigManager.reload_config()
            self.update_widgets_from_config()
            self.mark_clean()
            return True
        return False

    # size and position -----------------------------------------------------------------------
    def fit_to_screen(self):
        """The preferred size, not below the smallest one and never larger than the screen allows; centred."""
        available = QGuiApplication.primaryScreen().availableGeometry()
        least = self.fit_minimum(available)
        most = self.room_on(available)
        width = min(PREFERRED_SIZE[0] + self.tabs.column_reserve(), most.width())
        self.resize(width, min(max(self.opening_height(width), least.height()), most.height()))
        self.center_on_screen()

    @staticmethod
    def room_on(available):
        """The largest size this window takes by itself where `available` (a QRect) is free."""
        return QSize(max(1, available.width() - FRAME_ALLOWANCE[0]),
                     max(1, available.height() - FRAME_ALLOWANCE[1]))

    def fit_minimum(self, available):
        """Set the smallest size for a screen with `available` free, and return it. A window that is
        smaller grows to it."""
        most = self.room_on(available)
        width = min(MINIMUM_SIZE[0] + self.tabs.column_reserve() + self.minimum_room(), most.width())
        least = QSize(width, min(self.minimum_height(width), most.height()))
        self.setMinimumSize(least)
        return least

    def minimum_room(self):
        """What the smallest width has on top of the form and the column of tabs (the main
        window adds room for its pages, #374). A screen too narrow for it gives it up."""
        return 0

    def minimum_height(self, width):
        """The smallest height of a window `width` wide (the main window has a page that needs more,
        #518). A screen too low for it gives it up."""
        return MINIMUM_SIZE[1]

    def opening_height(self, width):
        """The height that a window `width` wide opens with, where the screen has it."""
        return PREFERRED_SIZE[1]

    def follow_screen(self):
        """#518: the smallest size belongs to the screen the window is on, and to its scaling and taskbar."""
        handle = self.windowHandle()
        if handle is not None and handle is not self._handle:
            self._handle = handle
            handle.screenChanged.connect(self._other_screen)
        self._watch_screen(self.screen())
        self._room_changed()

    def _watch_screen(self, screen):
        old, self._followed = self._followed, screen
        if old is screen:
            return
        if old is not None and shiboken6.isValid(old):
            old.availableGeometryChanged.disconnect(self._room_changed)
        if screen is not None:
            screen.availableGeometryChanged.connect(self._room_changed)

    def _other_screen(self, screen):
        """The window came to `screen`, mostly while it is dragged: only the smallest size changes now, a
        window too high for this screen is cut down when it is shown the next time."""
        self._watch_screen(screen)
        if screen is not None:
            self.fit_minimum(screen.availableGeometry())

    def _room_changed(self, *_):
        """Shown, or the free area of its screen changed: the window is no higher than that. Its width stays:
        a window that somebody stretched over two screens is still that wide when it comes back."""
        if self._followed is None or not shiboken6.isValid(self._followed):
            return
        available = self._followed.availableGeometry()
        before = self.size()
        self.fit_minimum(available)
        if self.isMaximized() or self.isFullScreen():
            return
        if self.height() > available.height():
            self.resize(self.width(), self.room_on(available).height())
        if self.size() != before:
            self.center_on_screen()

    def control_width_at_minimum(self):
        """The width a control gets in a field on the page itself when the window is at its
        minimum width: exactly what the layout gives (#58), not an estimate."""
        return MINIMUM_SIZE[0] - self.form_overhead()

    def form_overhead(self):
        """What the window takes from the form's minimum width before a control gets its width,
        each part measured on the real widgets (so it follows the theme, the font and the
        scale, and nothing is guessed in em): the window's own margins, less the room the
        column of tabs reserves for a scroll bar it does not show (`column_reserve` counts
        it, the page does not lose it), the tab pane's frame, the page's vertical scroll bar,
        the margins of the page's body layout and a field's own padding. Before #58 this was
        4 em, 15 px too much (a label set that fit was turned into a dropdown)."""
        if getattr(self, '_form_overhead', None) is None:
            page, layout = new_page()
            field = Field(None, QWidget())
            try:
                outer = self.main_layout.contentsMargins()
                body = layout.contentsMargins()
                pad = field.layout().contentsMargins()
                column_bar = self.tabs.column_reserve() - self.tabs.column_width()
                page_bar = page.verticalScrollBar().sizeHint().width()
                self._form_overhead = (outer.left() + outer.right() - column_bar
                                       + self.tabs.pane_frame_width() + page_bar
                                       + body.left() + body.right() + pad.left() + pad.right())
            finally:
                page.deleteLater()
                field.deleteLater()
        return self._form_overhead

    def row_fits(self, labels, depth=0):
        """Would a button group of these labels fit one row at the minimum width, in a field
        `depth` mode segments deep (0.2.1 #59: each one takes its padding off the width)?"""
        group = ButtonGroup(list(labels))
        try:
            group.ensurePolished()
            for button in group.buttons:
                button.ensurePolished()
            budget = self.control_width_at_minimum() - depth * self.segment_overhead()
            return group.sizeHint().width() <= budget
        finally:
            group.deleteLater()

    def segment_overhead(self):
        """The width one mode segment takes from a control inside it: its border and padding
        on both sides, plus the field padding of the block that holds it (measured on
        the real widgets, so it follows the tokens)."""
        if getattr(self, '_segment_overhead', None) is None:
            segment = AttachedSegment()
            field = Field(None, QWidget())
            try:
                pad = segment.content_layout.contentsMargins()
                margins = field.layout().contentsMargins()
                self._segment_overhead = (pad.left() + pad.right()
                                          + margins.left() + margins.right())
            finally:
                segment.deleteLater()
                field.deleteLater()
        return self._segment_overhead

    def mode_depth(self, keys):
        """How many mode segments (#59) the setting at `keys` sits in, on the tab being built."""
        switches = getattr(self, 'building_switches', set())
        depth, container = 0, mode_container(keys, switches)
        while container:
            depth += 1
            container = mode_container(tuple(container.split('.')), switches)
        return depth

    def bring_to_front(self):
        self.end_place_editor('front')      # #254: this window is what was asked for
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    # 「調整位置」: the view on the real screen (#254) --------------------------------------------
    def adjust_place(self, setting):
        """Put this window away and open the editing view with what the form shows, applied or
        not; `setting` is the place the view edits."""
        if self._place_edit is not None:
            return
        if self.recording_provider is not None and self.recording_provider():
            setting.field.set_hint(translate('settings_window', RECORDING_HINT))
            self._hinted_field = setting.field
            return
        setting.field.set_hint('')
        self._hinted_field = None
        if self.place_editor is None:
            self.build_place_editor()
        width = self.settings[setting_actions.BOX_WIDTH_PATH]
        start = Start(read_place(setting.widget.value()), width.value(),
                      style_from(self.shown_value),
                      self.settings[setting_actions.OPACITY_PATH].value(), self.screen(),
                      self.settings[setting_actions.SIZE_PATH].value())
        self._place_edit = (setting, self.geometry(), self.normalGeometry(), self.isMaximized())
        self._place_return = 'front'
        self.hide()         # not minimised: KDE would take the sample box along (measured)
        try:
            self.place_editor.open(start)
        except Exception:
            self.place_editor.end(False)
            self._place_edit_ended()        # (nothing, when the view did end)
            raise
        # as the platform names a window that has the keyboard (input_simulation.active_window_id)
        self.place_windows_changed.emit([str(int(w.winId())) for w in self.place_editor.windows()])

    def place_sample(self):
        """The sample label of the open view, a RecIndicator; None when it is not open."""
        return None if self.place_editor is None else self.place_editor.sample()

    def build_place_editor(self):
        editor = self.place_editor = LabelEditor()
        editor.done.connect(self._place_kept)
        editor.ended.connect(self._place_edit_ended)

        def with_the_window(*_):        # (no self in here: it would keep the window for ever)
            if shiboken6.isValid(editor):
                editor.blockSignals(True)       # nobody is left to tell
                editor.end(False)

        self.destroyed.connect(with_the_window)
        QApplication.instance().aboutToQuit.connect(self._leave_place_editor)

    def end_place_editor(self, how='quiet'):
        """End the view if it is open, keeping what was dragged so far (unapplied). `how` this
        window comes back: 'quiet' without being activated (a dictation starts: main.py), 'front'
        activated, 'shown' as whoever shows it already does."""
        if self._place_edit is None:
            return
        self._place_return = how
        self.place_editor.end(True)

    def _leave_place_editor(self):
        """The program ends: the view goes, the form stays and nothing comes back."""
        if self._place_edit is not None:
            self._place_return = None
            self.place_editor.end(False)

    def set_recording_provider(self, provider):
        self.recording_provider = provider

    def _place_kept(self, place, percent, size, opacity):
        """What the user kept goes into the form: unapplied, 「套用」 saves it."""
        setting = self._place_edit[0]
        if place._asdict() != setting.widget.value():
            setting.widget.set_value(place._asdict())
        for path, value in ((setting_actions.BOX_WIDTH_PATH, percent), (setting_actions.SIZE_PATH, size),
                            (setting_actions.OPACITY_PATH, opacity)):
            if value != self.settings[path].value():
                self.settings[path].set_value(value)

    def _place_edit_ended(self):
        """The view is gone: come back as `_place_return` says."""
        state, self._place_edit = self._place_edit, None
        how, self._place_return = self._place_return, 'front'
        if state is not None:
            self.place_windows_changed.emit([])
        if state is None or how is None:
            return
        _setting, geometry, ordinary, maximised = state
        if QGuiApplication.screenAt(geometry.center()) is None:
            if QGuiApplication.primaryScreen() is not None:
                self.fit_to_screen()        # its screen is gone
        elif not maximised:
            self.setGeometry(geometry)      # before it is shown: GNOME would move it
        elif how != 'shown' and ordinary.isValid():
            # GNOME and KDE forgot the size it had before it was maximised when it was hidden: it is
            # shown with that one, then maximised (measured with the real program)
            self.setWindowState(self.windowState() & ~Qt.WindowMaximized)
            self.setGeometry(ordinary)
        if how == 'shown':
            return
        if how == 'quiet':          # the focus stays where the user is dictating
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        try:
            self.show()
            if maximised:
                self.showMaximized()
        finally:
            self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        if how == 'front':
            self.raise_()
            self.activateWindow()

    # the model list (0.2.1 #65) --------------------------------------------------------------
    def set_model_controller(self, controller):
        """The update_ui.ModelController behind the model list (main.py hands it over)."""
        self.model_controller = controller
        for panel in self.panels:
            if hasattr(panel, 'set_controller'):
                panel.set_controller(controller)

    def set_unused_models(self, unused):
        """The unused_models.UnusedModels behind the line under the list (#309)."""
        for panel in self.panels:
            if hasattr(panel, 'set_unused_models'):
                panel.set_unused_models(unused)

    def set_engine_provider(self, provider):
        """`provider()` -> the engine that is running, for the panels that say what works with it
        (#235)."""
        self.running_engine = provider
        for panel in self.panels:
            if hasattr(panel, 'set_engine_provider'):
                panel.set_engine_provider(provider)
        self.engine_changed()

    def engine_changed(self):
        """Another engine is running, or none any more."""
        self.token_budget.set_engine(self.running_engine())
        for panel in self.panels:
            if hasattr(panel, 'engine_changed'):
                panel.engine_changed()

    def model_list(self):
        """The model list (ui/model_list.py), or None when no setting declares one."""
        from whispernib.ui.model_list import ModelList
        return next((p for p in self.panels if isinstance(p, ModelList)), None)

    def show_model_settings(self):
        """Switch to the model's settings tab, scrolled to the model list when it is shown."""
        page = self.tab_pages.get('model_options')
        if page is None:
            return
        self.tabs.setCurrentIndex(self.tabs.indexOf(page))
        panel = self.model_list()
        if panel is not None and panel.isVisibleTo(page.widget()):
            page.ensureWidgetVisible(panel)

    # key capture and the popup-hotkey controller ---------------------------------------------
    def set_capture_source(self, source):
        self.capture_source = source

    def capture_source_for_widgets(self):
        """What the key-capture widgets ask when a recording starts (the source may be set
        after the window was built)."""
        return self.capture_source

    def set_hotkey_controller(self, controller):
        self.hotkey_controller = controller
        panel = getattr(self, 'win_hotkey_panel', None)
        if panel is None:
            return
        panel.set_controller(controller)
        if not self.hotkey_connected:
            self.win_hotkey_setting.widget.changed.connect(self.hotkey_edited)
            self.hotkey_connected = True
        self.refresh_tabs()

    def hotkey_edited(self):
        """A valid edit of the popup hotkey registers at once, without Apply."""
        widget = self.win_hotkey_setting.widget
        if (self.hotkey_controller is not None and widget.error() is None
                and not widget.capture.is_recording()):
            self.hotkey_controller.apply(widget.text())
