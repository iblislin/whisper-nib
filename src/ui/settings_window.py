import copy
import os
import sys

from dotenv import set_key, load_dotenv
from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QAbstractItemView, QAbstractSpinBox,
    QComboBox, QPlainTextEdit, QTextEdit, QWidget, QSizePolicy, QSpacerItem,
    QScrollArea, QFrame
)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import config_models
import i18n
import icons
from i18n import QT_TRANSLATE_NOOP, translate
from semantic_qt import (
    ButtonGroup, Buttons, DecimalInput, DividingHeader, Dropdown, Field, FocusFade, Message,
    Modal, NumberInput, TextArea, Toggle, VerticalTabs, number_with_unit,
)
from semantic_qt.modal import REJECT
from semantic_qt.stylesheet import BASIC_VARIANT
from ui import theme
from ui.window_base import Window
from ui.settings_widgets import (
    HotkeyListEditor, SettingPathField, SoundDeviceInput, WinHotkeyInput, WinHotkeyPanel,
    make_list_editor,
)
from utils import ConfigManager

load_dotenv()

# A `str` setting with up to this many fixed options (the ones the platform offers) is a button
# group, with more a dropdown; the one exception is exactly one more option than this, which is
# still a button group when its labels fit one row at the window's minimum width in every
# language (ui-design.md).
BUTTON_GROUP_MAX_OPTIONS = 3
# What the form around a control takes from the window's width, in em of the base font: the
# window's margins, the tab pane's frame, the scroll bar and a field's padding (measured at the
# minimum window width: 64 px at a 17 px base font; tests/test_settings_layout.py guards it).
CONTROL_WIDTH_OVERHEAD_EM = 4.0


def model_option_visible(sub_category, key, use_api, backend):
    """
    Whether a model_options.<sub_category>.<key> setting belongs to the current mode, and
    so is shown: the mode part of config_models.applicability() (the models hold the rules).
    """
    modes = {'model_options': {'use_api': bool(use_api), 'local': {'backend': backend}}}
    keys = ('model_options', sub_category, key) if sub_category else ('model_options', key)
    return not config_models.applicability(keys, modes).hidden


def widget_kind(meta, offered=None, fits_one_row=None):
    """The input widget a schema entry gets, by rule (docs: .claude/rules/ui-design.md).

    Driven by the type and the optional metadata keys documented in config_models.ui(),
    never by the setting's name.

    `offered`: the fixed options this platform offers (default: all of them); their count
    decides button group or dropdown. `fits_one_row`: a callable saying whether the labels of
    those options fit one row (asked only when the count is exactly one over the button-group
    limit).
    """
    if meta.get('in_window') is False:
        return None    # kept only so older files load (config_models.ui)
    meta_type = meta.get('type')
    if meta_type == 'bool':
        return 'toggle'
    if meta_type == 'int':
        return 'number'
    if meta_type == 'float':
        return 'decimal'
    if meta_type != 'str':
        return None
    if meta.get('list') == 'hotkeys':
        return 'hotkey_list'
    if meta.get('list'):
        return 'list'
    if meta.get('hotkey'):
        return 'hotkey'
    if meta.get('options_from') == 'sound_devices':
        return 'sound_device'
    if meta.get('options_from'):
        return 'dropdown'
    if 'options' in meta:
        count = len(meta['options'] if offered is None else offered)
        if count <= BUTTON_GROUP_MAX_OPTIONS:
            return 'button_group'
        if count == BUTTON_GROUP_MAX_OPTIONS + 1 and fits_one_row is not None and fits_one_row():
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
    """[(value, label)] for an `options_from` provider."""
    if name == 'whisper_languages':
        from whisper_languages import language_options
        return language_options()
    raise ValueError(f'unknown options_from {name!r}')


def path_default(meta):
    """A callable for what a null path setting resolves to (its `default_from`), or None."""
    import app_paths
    return {'recordings_dir': lambda: app_paths.default_recordings_dir(),
            'log_dir': lambda: app_paths.default_log_dir()}.get(meta.get('default_from'))


def setting_label(key):
    return key.replace('_', ' ').capitalize()


def setting_text(path, text):
    """A config field's title or description in the interface language: each field has its
    own context, 'config:<dotted path>' (the same English title can then read differently)."""
    return translate(f'config:{path}', text) if text else text


def tab_title(category):
    """A settings tab's title (a config category) in the interface language."""
    return translate('config:tabs', setting_label(category))


# The icon of each settings tab (rc.5 item 16; Phosphor core 2.1.1).
TAB_ICONS = {
    'model_options': 'cpu',
    'recording_options': 'microphone',
    'post_processing': 'magic-wand',
    'correction_popup': 'pencil-simple',
    'misc': 'dots-three-circle',
    'updates': 'arrows-clockwise',
}


def tab_icon(name, base_px):
    """The column icon for a settings tab (a config category) or a window page (a Phosphor
    name), drawn in the item text colour at the item icon size."""
    from semantic_qt import tokens
    from semantic_qt.form import qcolor
    return icons.icon(TAB_ICONS.get(name, name), tokens.px(tokens.VTAB_ICON_EM, base_px),
                      qcolor(tokens.TEXT))


def reason_text(reason):
    """An applicability reason from config_models (English source) in the interface language."""
    return translate('config_models', reason) if reason else reason


def section_title(title):
    """A `section` title of config_models (English source) in the interface language."""
    return translate('config_models', title) if title else title


def option_label(path, meta, option, language=None):
    """What an option of a fixed-option setting reads as: its `option_labels` entry (English
    source, translated in the setting's own context) or the stored value itself. `language`
    ('zh_TW' / 'en') reads it in that language whichever one is installed (the fit check)."""
    labels = meta.get('option_labels') or {}
    if option not in labels:
        return str(option)
    context = f'config:{path}'
    if language is None:
        return translate(context, labels[option])
    return i18n.translate_in(language, context, labels[option])


def option_help(path, meta, option):
    """The one-line description of an option (`option_help`) in the interface language, or ''."""
    text = (meta.get('option_help') or {}).get(option)
    return translate(f'config:{path}', text) if text else ''


def ordered_settings(settings):
    """[(sub_category, key, meta)] of one schema category, in display order.

    Schema order, except that the settings of one `section` (the `ui dividing header` they sit
    under) are gathered at the place of the section's first setting, keeping their order, and
    that an entry with `display_after: "<sub>.<key>"` (or "<key>") moves to just after that
    entry (user, 2026-12-05: Use api after Hotwords, before Model).
    """
    declared = []
    for sub_category, sub_settings in settings.items():
        if isinstance(sub_settings, dict) and 'value' in sub_settings:
            declared.append((None, sub_category, sub_settings))
        else:
            for key, meta in sub_settings.items():
                declared.append((sub_category, key, meta))
    entries = []
    for entry in declared:
        section = entry[2].get('section')
        members = [i for i, e in enumerate(entries) if section and e[2].get('section') == section]
        if members:
            entries.insert(members[-1] + 1, entry)
        else:
            entries.append(entry)
    for entry in [e for e in entries if e[2].get('display_after')]:
        target = entry[2]['display_after']
        names = [f'{s}.{k}' if s else k for s, k, _ in entries]
        if target not in names:
            continue
        entries.remove(entry)
        names = [f'{s}.{k}' if s else k for s, k, _ in entries]
        entries.insert(names.index(target) + 1, entry)
    return entries


class Setting:
    """One setting's field and widget, with uniform get / set / validate."""

    def __init__(self, window, category, sub_category, key, meta):
        self.window = window
        self.category, self.sub_category, self.key, self.meta = category, sub_category, key, meta
        path = '.'.join(p for p in (category, sub_category, key) if p)
        # The widget follows the options this platform offers, not the schema's whole list.
        offered = None
        if 'options' in meta and not meta.get('options_from'):
            value = window.get_config_value(category, sub_category, key, meta)
            options = list(meta['options'])
            offered = self._offered(options, self._options_value(value, options))
        self.kind = widget_kind(meta, offered, lambda: self._labels_fit_one_row(offered))
        # The models' English title and description, translated in the field's own context
        # (src/i18n_config_strings.py marks them for lupdate).
        self.label = setting_text(path, meta.get('title') or setting_label(key))
        description = setting_text(path, meta.get('description', ''))
        # A stored value that is not one of the options: shown as an extra choice, in error.
        self.extra_option = None
        self.widget = self._create()
        prefix = f'{category}_{sub_category}_{key}' if sub_category else f'{category}_{key}'
        self.prefix = prefix
        self.widget.setObjectName(f'{prefix}_input')
        stacked_label = None if self.kind == 'toggle' else self.label
        stretch = self.kind not in ('toggle', 'button_group')
        self.field = Field(stacked_label, self.widget, description,
                           min_control_height=theme.row_min_height(), stretch_control=stretch)
        self.field.setObjectName(f'{prefix}_field')
        if self.field.label is not None:
            self.field.label.setObjectName(f'{prefix}_label')
        if meta.get('apply') == 'restart':
            # rc.5 item 3: a setting only read at start-up says so next to its title
            self.field.set_badge(translate('settings_window', RESTART_BADGE))
        if self.kind == 'line_edit':
            self.field.error_targets = [self.widget]
        elif self.kind == 'path':
            self.field.error_targets = [self.widget.display]
        elif self.kind == 'hotkey':
            self.field.error_targets = [self.widget.display]
        elif self.kind in ('hotkey_list', 'list'):
            editor = self.widget.editor if self.kind == 'hotkey_list' else self.widget
            # a pair table (ListEditor) has a view; a chip grid marks its own chips
            self.field.error_targets = [getattr(editor, 'view', None) or editor.area]
        if meta.get('option_help'):
            for signal in self.changed_signals():
                signal.connect(self.show_option_help)
            self.show_option_help()

    @property
    def path(self):
        return '.'.join(p for p in (self.category, self.sub_category, self.key) if p)

    # creation -------------------------------------------------------------------------------
    def _create(self):
        meta, kind = self.meta, self.kind
        value = self.window.get_config_value(self.category, self.sub_category, self.key, meta)
        if kind == 'toggle':
            return Toggle(self.label, bool(value))
        unit = (meta.get('suffix') or '').strip()
        if kind == 'number':
            lo, hi, step = meta.get('min', 0), meta.get('max', 2 ** 31 - 1), meta.get('step', 1)
            if unit:    # Fomantic `right labeled input`, the unit in a filled label (rc.4)
                return number_with_unit(lo, hi, step, value, unit)
            return NumberInput(lo, hi, step, value)
        if kind == 'decimal':
            lo, hi, step = meta.get('min', 0.0), meta.get('max', 1.0), meta.get('step', 0.1)
            if unit:
                return number_with_unit(lo, hi, step, value, unit, decimals=meta.get('decimals', 2))
            return DecimalInput(lo, hi, step, meta.get('decimals', 2), value)
        if kind == 'button_group':
            options = list(meta['options'])
            value = self._options_value(value, options)
            options = self._offered(options, value)
            if value is not None and value not in options:
                options.append(value)
                self.extra_option = value
            group = ButtonGroup([(o, self._label(o)) for o in options], value)
            for option, verdict in self._availability().items():
                if option in options and not verdict.applies:
                    group.set_option_enabled(option, False, reason_text(verdict.reason))
            return group
        if kind == 'dropdown':
            items = options_from(meta['options_from']) if meta.get('options_from') \
                else [(o, self._label(o)) for o in meta['options']]
            values = [i[0] if isinstance(i, tuple) else i for i in items]
            value = self._options_value(value, values)
            offered = self._offered(values, value)
            items = [i for i, v in zip(items, values) if v in offered]
            values = offered
            if value is not None and value not in values:
                items.append((value, translate('settings_window', '{value} (not an available option)')
                              .format(value=value)))
                self.extra_option = value
            dropdown = Dropdown(items, value)
            for option, verdict in self._availability().items():
                if option in values and not verdict.applies:
                    item = dropdown.model().item(values.index(option))
                    item.setEnabled(False)
                    item.setToolTip(reason_text(verdict.reason))
            return dropdown
        if kind == 'editable_dropdown':
            return Dropdown(list(meta['suggestions']), value, editable=True)
        if kind == 'textarea':
            return TextArea(value or '', rows=meta.get('rows', 4))
        if kind == 'list':
            editor = make_list_editor(meta['list'])
            editor.set_text(value)
            return editor
        if kind == 'hotkey_list':
            editor = HotkeyListEditor(self.window.capture_source_for_widgets)
            editor.set_text(value)
            return editor
        if kind == 'hotkey':
            widget = WinHotkeyInput(self.window.capture_source_for_widgets)
            widget.set_text(value)
            return widget
        if kind == 'sound_device':
            widget = SoundDeviceInput()
            widget.set_value(value)
            return widget
        if kind == 'path':
            widget = SettingPathField(meta['path'], default_text=path_default(meta),
                                      unset_text=meta.get('unset_text'), env=meta.get('env'))
            widget.set_value(value)
            return widget
        edit = QLineEdit('' if value is None else str(value))
        if meta.get('secret'):
            edit.setEchoMode(QLineEdit.Password)
            edit.setText(os.getenv('OPENAI_API_KEY') or ('' if value is None else str(value)))
        FocusFade.install(edit)
        return edit

    def _keys(self):
        return tuple(p for p in (self.category, self.sub_category, self.key) if p)

    def _label(self, option):
        return option_label(self.path, self.meta, option)

    def _labels_fit_one_row(self, options):
        """True when these options' labels fit one row at the window's minimum width, in
        every language (the label of one language can be wider than the other's)."""
        return all(self.window.row_fits([option_label(self.path, self.meta, o, language)
                                         for o in options]) for language in i18n.LANGUAGES)

    def show_option_help(self, *_):
        """The `option_help` line under the control: what the selected option does."""
        self.field.set_hint(option_help(self.path, self.meta, self.value()))

    def _availability(self):
        """{option: Applicability} under the window's environment (config_models)."""
        return config_models.option_availability(self._keys(), self.window.environment)

    def _offered(self, options, value):
        """The options this platform offers; another platform's option stays only while it is
        the stored value (so it is not lost; it shows as greyed)."""
        availability = self._availability()
        return [o for o in options
                if not (o in availability and availability[o].hidden) or o == value]

    @staticmethod
    def _options_value(value, options):
        # YAML 1.1 reads a bare on/off as a boolean (whispercpp.flash_attn: off -> False).
        if isinstance(value, bool) and {'on', 'off'} <= set(o for o in options if isinstance(o, str)):
            return 'on' if value else 'off'
        return value

    # values ---------------------------------------------------------------------------------
    def changed_signals(self):
        w, kind = self.widget, self.kind
        if kind == 'toggle':
            return [w.toggled]
        if kind in ('number', 'decimal'):
            return [w.valueChanged, w.lineEdit().textChanged]
        if kind == 'button_group':
            return [w.valueChanged]
        if kind == 'dropdown':
            return [w.currentIndexChanged]
        if kind == 'editable_dropdown':
            return [w.currentIndexChanged, w.editTextChanged]
        if kind == 'textarea':
            return [w.textChanged]
        if kind == 'list':
            return [w.changed]
        if kind == 'hotkey_list':
            return [w.editor.changed]
        if kind in ('hotkey', 'sound_device'):
            return [w.changed]
        if kind == 'path':
            return [w.changed]
        return [w.textChanged]

    def raw(self):
        """What the widget shows, untyped; never raises on half-typed input."""
        w, kind = self.widget, self.kind
        if kind == 'toggle':
            return w.isChecked()
        if kind in ('number', 'decimal'):
            return w.lineEdit().text()
        if kind in ('button_group', 'dropdown', 'editable_dropdown', 'sound_device'):
            return w.value()
        if kind == 'textarea':
            return w.toPlainText()
        if kind in ('list', 'hotkey_list', 'hotkey', 'path'):
            return w.text()
        return w.text()

    def peek(self):
        """The typed value the widget holds now, without committing a list editor's pending
        input (value() does that; this runs on every edit, for validation)."""
        if self.kind in ('list', 'hotkey_list'):
            return self.raw() or None
        return self.value()

    def value(self):
        """The typed value to store."""
        w, kind = self.widget, self.kind
        if kind == 'toggle':
            return w.isChecked()
        if kind == 'number':
            return w.value()
        if kind == 'decimal':
            return w.value()
        if kind in ('button_group', 'dropdown', 'sound_device'):
            return w.value()
        if kind == 'editable_dropdown':
            return w.value() or None
        if kind == 'textarea':
            return w.toPlainText() or None
        if kind == 'list':
            w.flush()
        if kind == 'hotkey_list':
            w.editor.flush()
        return self.raw() or None

    def set_value(self, value):
        w, kind = self.widget, self.kind
        if value is None and kind not in ('dropdown', 'button_group', 'sound_device', 'list',
                                          'hotkey_list', 'hotkey'):
            value = self.meta.get('value')
        if kind == 'toggle':
            w.setChecked(bool(value))
        elif kind == 'number':
            w.setValue(int(value or 0))
        elif kind == 'decimal':
            w.setValue(float(value or 0.0))
        elif kind == 'button_group':
            w.set_value(self._options_value(value, w.options()))
        elif kind in ('dropdown', 'editable_dropdown'):
            w.set_value(self._options_value(value, [w.itemData(i) for i in range(w.count())]))
        elif kind == 'textarea':
            w.setPlainText(value or '')
        elif kind in ('list', 'hotkey_list', 'hotkey'):
            w.set_text(value)
        elif kind == 'sound_device':
            w.set_value(value)
        elif kind == 'path':
            w.set_value(value)
        elif self.meta.get('secret'):
            w.setText(os.getenv('OPENAI_API_KEY') or ('' if value is None else str(value)))
        else:
            w.setText('' if value is None else str(value))

    # validation -----------------------------------------------------------------------------
    def validate(self):
        """A zh-TW message saying what is wrong and what is allowed, or None."""
        w, kind, meta = self.widget, self.kind, self.meta
        if self.extra_option is not None and self.value() == self.extra_option:
            return config_models.option_error(self.extra_option)
        if kind in ('number', 'decimal'):
            if not w.hasAcceptableInput():
                lo, hi = w.minimum(), w.maximum()
                if kind == 'decimal':
                    return translate('settings_window', 'Enter a number from {low} to {high}').format(
                        low=f'{lo:.{w.decimals()}f}', high=f'{hi:.{w.decimals()}f}')
                return translate('settings_window', 'Enter a whole number from {low} to {high}').format(
                    low=lo, high=hi)
            return None
        if kind == 'list':
            return w.error() or None
        if kind == 'hotkey_list':
            if not w.editor.rows():
                return config_models.no_hotkey_error()
            return w.editor.error() or None
        if kind == 'hotkey':
            return w.error()
        check = config_models.FORMAT_CHECKS.get(meta.get('format'))
        if check:
            return check(w.text())    # the loader's own check (config_models)
        return None


class SettingsWindow(Window):
    # A real window with the platform's title bar (minimise / maximise / close), resizable
    # and scrollable. The frameless fixed 700x700 window of the other windows cannot be
    # minimised or closed by anything but its own button, and did not fit a 1080p screen at
    # 125-150 % scaling, which put its bottom buttons out of reach.
    FRAMELESS = False

    settings_closed = Signal()
    # (strongest `apply` level among the settings Apply just changed, their dotted paths):
    # what main.py acts on (config_models.strongest_apply, ui(apply=...)).
    settings_applied = Signal(str, list)
    # the Message's 「立即重新啟動」
    restart_requested = Signal()

    def __init__(self, environment=None):
        """Initialize the settings window.

        `environment` (config_models.Environment): the platform and capabilities the
        applicability rules see; this process's by default, a fake one in tests."""
        super().__init__(translate('settings_window', 'Settings'), *PREFERRED_SIZE)
        self.environment = environment or config_models.current_environment()
        self.schema = ConfigManager.get_schema()
        # Set by main.py once the key listener exists (key_capture.ListenerCaptureSource);
        # until then the 「錄製」 buttons fall back to Qt key events.
        self.capture_source = None
        self.settings = {}
        self.init_settings_ui()
        self.fit_to_screen()
        self.mark_clean()

    def capture_source_for_widgets(self):
        return self.capture_source

    def control_width_at_minimum(self):
        """The width a control gets in a field with the window at its minimum width."""
        base = max(1, self.fontInfo().pixelSize())
        return MINIMUM_SIZE[0] - theme.px(CONTROL_WIDTH_OVERHEAD_EM, base)

    def row_fits(self, labels):
        """True when a button group of these labels fits one row at the minimum window width."""
        group = ButtonGroup(labels)
        try:
            group.ensurePolished()
            for button in group.buttons:
                button.ensurePolished()
            return group.sizeHint().width() <= self.control_width_at_minimum()
        finally:
            group.deleteLater()

    def set_capture_source(self, source):
        self.capture_source = source

    def fit_to_screen(self):
        """Start at the preferred size, but never taller or wider than the screen allows."""
        available = QGuiApplication.primaryScreen().availableGeometry()
        # PREFERRED_SIZE / MINIMUM_SIZE are the form's (the pane's); the column of tabs at its
        # left comes on top of them
        column = self.tabs.column_reserve()
        width = max(1, min(PREFERRED_SIZE[0] + column, available.width() - FRAME_ALLOWANCE[0]))
        height = max(1, min(PREFERRED_SIZE[1], available.height() - FRAME_ALLOWANCE[1]))
        self.setMinimumSize(min(MINIMUM_SIZE[0] + column, width), min(MINIMUM_SIZE[1], height))
        self.resize(width, height)
        self.center_on_screen()

    def bring_to_front(self):
        """Show the window; a minimised one has to be restored, show() alone leaves it down."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def init_settings_ui(self):
        """Initialize the settings user interface."""
        self.tabs = VerticalTabs()
        self.main_layout.addWidget(self.tabs)

        self.create_tabs()
        self.create_buttons()

        # Settings of another mode are hidden, settings without effect greyed out; both by
        # config_models.applicability(), the loader's own rule, re-run live.
        self.wire_conditions()
        self.wire_validation()

    def create_tabs(self):
        """Create tabs for each category in the schema."""
        self.tab_categories = []
        self.tab_pages = {}    # category -> its scroll area (a subclass may add tabs before it)
        self.sections = []     # [(DividingHeader, [Setting])], hidden with their last setting
        base = max(1, self.fontInfo().pixelSize())
        for category, settings in self.schema.items():
            tab = QWidget()
            tab_layout = QVBoxLayout()
            tab_layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM * 0.4, base))
            tab.setLayout(tab_layout)
            # Each tab scrolls on its own, so a long tab (or a small screen) never pushes
            # the buttons below the tabs out of the window.
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(tab)
            self.tabs.addTab(scroll, tab_title(category), tab_icon(category, base))
            self.tab_categories.append(category)
            self.tab_pages[category] = scroll

            self.create_settings_widgets(tab_layout, category, settings)
            tab_layout.addSpacerItem(QSpacerItem(
                0, theme.px(theme.FIELD_MARGIN_EM * 2, base),
                QSizePolicy.Minimum, QSizePolicy.Expanding))

    def create_settings_widgets(self, layout, category, settings):
        """Create a field for each setting in a category, in display order; a setting that
        starts a new `section` gets that section's `ui dividing header` before it."""
        section = None
        for sub_category, key, meta in ordered_settings(settings):
            title = meta.get('section')
            if title and title != section and widget_kind(meta) is not None:
                header = DividingHeader(section_title(title))
                header.setObjectName(f'{category}_{title}_header')
                layout.addWidget(header)
                self.sections.append((header, []))
            if title:
                section = title
            self.add_setting_widget(layout, key, meta, category, sub_category)
            if title and widget_kind(meta) is not None:
                self.sections[-1][1].append(self.settings[self._path(category, sub_category, key)])

    def add_setting_widget(self, layout, key, meta, category, sub_category=None):
        if widget_kind(meta) is None:
            return
        setting = Setting(self, category, sub_category, key, meta)
        self.settings[setting.path] = setting
        layout.addWidget(setting.field)
        if setting.kind == 'hotkey':
            # The Windows popup hotkey: what is registered now, and freeing a Win+letter.
            self.win_hotkey_panel = WinHotkeyPanel()
            self.win_hotkey_setting = setting
            layout.addWidget(self.win_hotkey_panel)

    def set_hotkey_controller(self, controller):
        """win_hotkey.HotkeyController from main.py (Windows): the Correction popup block shows
        it, and a valid edit of the hotkey registers the new one at once."""
        self.hotkey_controller = controller
        panel = getattr(self, 'win_hotkey_panel', None)
        if panel is None:
            return
        panel.set_controller(controller)
        widget = self.win_hotkey_setting.widget
        widget.changed.connect(self._hotkey_edited)
        self.refresh_tabs()

    def _hotkey_edited(self):
        widget = self.win_hotkey_setting.widget
        controller = getattr(self, 'hotkey_controller', None)
        if controller is not None and widget.error() is None \
                and not widget.capture.is_recording():
            controller.apply(widget.text())

    def create_buttons(self):
        """The bottom action bar: 「還原成已儲存的設定」 (basic) on the left, 「套用」 (grey, stays
        open) + 「確定」 (primary, Enter, applies and closes) as one `ui buttons` group on the
        right. No Cancel: the title bar's X closes (and asks about unapplied edits)."""
        # shown after an Apply that changed a setting only read at start-up
        self.restart_message = Message()
        self.restart_message.set_variant('warning')
        self.restart_message.hide()
        self.restart_now_button = QPushButton(translate('settings_window', 'Restart now'))
        self.restart_now_button.setObjectName('settings_restart_now_button')
        theme.mark(self.restart_now_button, theme.PRIMARY_VARIANT)
        self.restart_now_button.clicked.connect(self.restart_requested)
        self.restart_message.add_action(self.restart_now_button)
        self.main_layout.addWidget(self.restart_message)
        self.pending_restart = []       # dotted paths applied but only read at start-up

        reset_button = QPushButton(translate('settings_window', 'Reset to saved settings'))
        reset_button.setObjectName('settings_reset_button')
        theme.mark(reset_button, BASIC_VARIANT)
        reset_button.clicked.connect(self.reset_settings)
        self.reset_button = reset_button

        apply_button = QPushButton(translate('settings_window', 'Apply'))
        apply_button.setObjectName('settings_apply_button')
        apply_button.clicked.connect(self.apply_settings)
        self.apply_button = apply_button

        ok_button = QPushButton(translate('settings_window', 'OK'))
        ok_button.setObjectName('settings_ok_button')
        theme.mark(ok_button, theme.PRIMARY_VARIANT)
        ok_button.clicked.connect(self.ok_clicked)
        self.ok_button = ok_button

        group = Buttons()
        group.add_button(apply_button)
        group.add_button(ok_button)
        for button in (reset_button, apply_button, ok_button):
            button.setAutoDefault(True)       # Enter on a focused button presses it
        ok_button.setDefault(True)

        row = QHBoxLayout()
        row.addWidget(reset_button)
        row.addStretch(1)
        row.addWidget(group)
        self.main_layout.addLayout(row)

    # applicability -------------------------------------------------------------------------
    def wire_conditions(self):
        """Re-evaluate applicability live whenever a setting some condition names changes."""
        controllers = {c['setting'] for s in self.settings.values()
                       for c in config_models.conditions_of(s.path.split('.'))}
        for path in controllers:
            if path in self.settings:
                for signal in self.settings[path].changed_signals():
                    signal.connect(self.refresh_conditions)
        self.refresh_conditions()

    def shown_value(self, path):
        """A setting's value as the window shows it (falls back to ConfigManager's)."""
        if path in self.settings:
            return self.settings[path].peek()
        return ConfigManager.get_config_value(*path.split('.'))

    def refresh_conditions(self, *_):
        """config_models.applicability() for every setting: another mode's settings are
        hidden, settings without effect greyed out with the reason in the tooltip (values
        are kept either way; ui-design.md)."""
        for setting in self.settings.values():
            keys = setting.path.split('.')
            if not config_models.has_rules(keys):
                continue    # always applies: leave the field exactly as created (rc.3)
            verdict = config_models.applicability(keys, self.shown_value, self.environment)
            setting.field.setVisible(not verdict.hidden)
            setting.field.set_enabled_with_reason(verdict.applies or verdict.hidden,
                                                  reason_text(verdict.reason))
        self.refresh_tabs()
        self.refresh_validation()

    def refresh_tabs(self):
        """A tab none of whose settings is shown (another platform's) is hidden too, and so
        is a section header none of whose settings is shown."""
        for header, settings in getattr(self, 'sections', []):
            header.setVisible(any(not s.field.isHidden() for s in settings))
        panel = getattr(self, 'win_hotkey_panel', None)
        if panel is not None:
            # Windows-only exactly as the hotkey setting is (its `platforms` rule), and only
            # with a controller to show.
            panel.setVisible(not self.win_hotkey_setting.field.isHidden()
                             and getattr(self, 'hotkey_controller', None) is not None)
        for category in getattr(self, 'tab_categories', []):
            settings = [s for s in self.settings.values() if s.category == category]
            shown = any(not s.field.isHidden() for s in settings) or not settings
            shown = shown or self.tab_has_extra(category)
            self.tabs.setTabVisible(self.tabs.indexOf(self.tab_pages[category]), shown)

    def tab_has_extra(self, category):
        """True when a tab holds more than its settings' fields (hook for added blocks)."""
        return False

    # validation ----------------------------------------------------------------------------
    def wire_validation(self):
        for setting in self.settings.values():
            for signal in setting.changed_signals():
                signal.connect(self.refresh_validation)
        self.refresh_validation()

    def widget_config(self):
        """The configuration as the widgets show it: ConfigManager's (unknown keys and all)
        with every setting's current widget value in place."""
        config = copy.deepcopy(ConfigManager.get_config_section())
        for setting in self.settings.values():
            *parents, leaf = setting.path.split('.')
            node = config
            for key in parents:
                node = node.setdefault(key, {})
            node[leaf] = setting.peek()
        return config

    def model_errors(self):
        """{dotted path: message} the models find in what the widgets show, conflicts included."""
        config = self.widget_config()
        out = {}
        for path, message, applies in config_models.findings(config, self.environment):
            # A conflict with a setting that does not apply (e.g. the Windows-only popup
            # hotkey on Linux) is a warning; it must not show as an error on the side that
            # does apply, where it would block Save.
            if not applies and config_models.applicability(
                    path.split('.'), config, self.environment).applies:
                continue
            out[path] = message
        return out

    def invalid_settings(self):
        """[(setting, message)] of the shown, enabled settings that are invalid, in tab order.

        A widget's own check (it knows half-typed input) comes first; otherwise the models'
        verdict, so the window reports what the loader would."""
        out = []
        model_errors = self.model_errors()
        for setting in self.settings.values():
            message = setting.validate() or model_errors.get(setting.path)
            setting.field.set_error(message)
            if message and not setting.field.isHidden() and setting.field.control.isEnabled():
                out.append((setting, message))
        return out

    def refresh_validation(self, *_):
        """Apply and OK wait for a valid form (the tooltip names the first invalid field);
        Apply also waits for something unapplied."""
        if not hasattr(self, 'ok_button'):
            return
        invalid = self.invalid_settings()
        dirty = hasattr(self, '_clean_values') and self.has_unsaved_changes()
        self.ok_button.setEnabled(not invalid)
        self.apply_button.setEnabled(not invalid and dirty)
        if invalid:
            setting, message = invalid[0]
            tip = translate('settings_window', 'Cannot apply: "{setting}" {message}').format(
                setting=setting.label, message=message)
        else:
            tip = ''
        self.ok_button.setToolTip(tip)
        self.apply_button.setToolTip(tip)

    # config values -------------------------------------------------------------------------
    def get_config_value(self, category, sub_category, key, meta):
        # Fall back to the schema default only when the key is absent (None). `or` also
        # replaced legitimate falsy values — False, 0, "" — so an unchecked box was shown
        # checked and saved back as True the next time the user pressed Save.
        if sub_category:
            value = ConfigManager.get_config_value(category, sub_category, key)
        else:
            value = ConfigManager.get_config_value(category, key)
        return meta['value'] if value is None else value

    def changed_paths(self):
        """Dotted paths of the settings whose widgets differ from the last applied state."""
        for setting in self.settings.values():
            if setting.kind == 'list':
                setting.widget.flush()
            elif setting.kind == 'hotkey_list':
                setting.widget.editor.flush()
        now = self.widget_values()
        return [s.path for s in self.settings.values()
                if now[(s.category, s.sub_category, s.key)]
                != self._clean_values.get((s.category, s.sub_category, s.key))]

    def apply_settings(self):
        """Save what the widgets show to the config file and .env, and say what changed.

        Returns the strongest `apply` level of the changed settings ('live', 'reload_backend'
        or 'restart'), '' when nothing was changed, None when the form is invalid (nothing
        is written then, whatever enabled the call). The window stays open."""
        if self.invalid_settings():
            return None   # Apply is disabled while a field is in error; never write it anyway
        changed = self.changed_paths()
        if not changed:
            return ''
        # All at once: the facade validates the result as a whole, so a hidden setting's
        # invalid value is stored as a warning whatever order the settings come in.
        ConfigManager.set_config_values([
            (tuple(p for p in (s.category, s.sub_category, s.key) if p), s.value())
            for s in self.settings.values()])

        # Save the API key to the .env file
        api_key = ConfigManager.get_config_value('model_options', 'api', 'api_key') or ''
        set_key('.env', 'OPENAI_API_KEY', api_key)
        os.environ['OPENAI_API_KEY'] = api_key

        # Remove the API key from the config
        ConfigManager.set_config_value(None, 'model_options', 'api', 'api_key')

        ConfigManager.save_config()
        # What is on screen is now what is applied: only later edits are unapplied.
        self.mark_clean()
        level = config_models.strongest_apply(changed)
        if level == 'restart':
            self.show_restart_needed(changed)
        self.settings_applied.emit(level, changed)
        return level

    def show_restart_needed(self, changed):
        """The Message with 「立即重新啟動」, naming every applied setting that waits for it."""
        for path in changed:
            if config_models.apply_level(path.split('.')) == 'restart' \
                    and path not in self.pending_restart:
                self.pending_restart.append(path)
        titles = config_models.list_separator().join(self.settings[p].label for p in self.pending_restart
                                       if p in self.settings)
        self.restart_message.set_header(translate('settings_window', RESTART_TITLE))
        self.restart_message.setText(translate('settings_window', RESTART_TEXT).format(
            settings=titles))
        self.restart_message.show()

    def ok_clicked(self):
        """「確定」: apply, then close -- unless the apply needs a restart, whose message the
        user has to see."""
        level = self.apply_settings()
        if level is None or level == 'restart':
            return
        self.close()

    def reset_settings(self):
        """Reset the settings to the saved values."""
        ConfigManager.reload_config()
        self.update_widgets_from_config()
        self.mark_clean()

    def update_widgets_from_config(self):
        """Update all widgets with values from the current configuration."""
        self.iterate_settings(self.update_widget_value)
        self.refresh_conditions()

    def update_widget_value(self, widget, category, sub_category, key, meta):
        """Update a single widget with the value from the configuration."""
        if sub_category:
            config_value = ConfigManager.get_config_value(category, sub_category, key)
        else:
            config_value = ConfigManager.get_config_value(category, key)
        self.settings[self._path(category, sub_category, key)].set_value(config_value)

    def refresh_model_option_visibility(self, *_):
        """Kept for callers of the old name: visibility is part of refresh_conditions()."""
        self.refresh_conditions()

    def toggle_api_local_options(self, use_api):
        """Toggle visibility of API and local options (kept for callers of the old name)."""
        self.refresh_conditions()

    @staticmethod
    def _path(category, sub_category, key):
        return '.'.join(p for p in (category, sub_category, key) if p)

    def iterate_settings(self, func):
        """Apply func(widget, category, sub_category, key, meta) to every setting."""
        for setting in list(self.settings.values()):
            func(setting.widget, setting.category, setting.sub_category, setting.key, setting.meta)

    def widget_values(self):
        """Every setting widget's current value, keyed by (category, sub_category, key)."""
        return {(s.category, s.sub_category, s.key): s.raw() for s in self.settings.values()}

    def mark_clean(self):
        """Remember what the widgets show now as the saved state.

        This is a snapshot of the widgets, not a comparison against ConfigManager's values:
        the API key field is filled from the OPENAI_API_KEY environment variable while the
        config holds none, so a value-by-value comparison would call a window nobody touched
        'changed'."""
        for setting in self.settings.values():
            if setting.kind == 'list':
                setting.widget.flush()
            elif setting.kind == 'hotkey_list':
                setting.widget.editor.flush()
        self._clean_values = self.widget_values()
        self.refresh_validation()

    def has_unsaved_changes(self):
        """True when the widgets differ from what was last applied (or loaded): edits made
        after the last Apply, not edits as such."""
        return self.widget_values() != self._clean_values

    # Enter belongs to these while one of them has the focus (a list editor adds its item on
    # Enter, a combo box picks one); anywhere else it presses the default 「確定」.
    ENTER_IS_THEIRS = (QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, QAbstractItemView,
                       QComboBox, QPushButton)

    def keyPressEvent(self, event):
        """Esc closes the window, like the native close button; Enter presses 「確定」."""
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) \
                and not isinstance(self.focusWidget(), self.ENTER_IS_THEIRS) \
                and self.ok_button.isEnabled():
            self.ok_button.click()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        """Close silently when nothing is unapplied; otherwise ask what to do with the edits
        made since the last Apply (applied ones stay applied)."""
        for setting in self.settings.values():
            capture = getattr(setting.widget, 'capture', None)
            if capture is not None and capture.is_recording():
                capture.stop(cancel=True)
        if self.has_unsaved_changes():
            answer = ask_unapplied(self)
            if answer == 'apply':
                level = self.apply_settings()
                if level is None or level == 'restart':
                    # invalid: nothing was written; restart needed: its message has to be seen
                    event.ignore()
                    return
            elif answer == 'discard':
                ConfigManager.reload_config()  # back to the last applied configuration
                self.update_widgets_from_config()
                self.mark_clean()
            else:
                event.ignore()
                return

        self.settings_closed.emit()
        super().closeEvent(event)


# 820 tall since the Semantic UI theme (ui/theme.py, 13 pt base font, roomier inputs): the
# longest tab (Model options) then shows without scrolling where the screen allows it.
PREFERRED_SIZE = (700, 820)
MINIMUM_SIZE = (560, 420)
# The column of tabs (semantic_qt.VerticalTabs) is added to these widths.
# Room the native frame (title bar, borders) and the taskbar-side margin take out of
# QScreen.availableGeometry(), which does not include the window decoration.
FRAME_ALLOWANCE = (40, 90)

RESTART_BADGE = QT_TRANSLATE_NOOP('settings_window', 'Restart required')
RESTART_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Restart required')
RESTART_TEXT = QT_TRANSLATE_NOOP(
    'settings_window',
    'These settings take effect after WhisperWriter restarts: {settings}.')
UNAPPLIED_TITLE = QT_TRANSLATE_NOOP('settings_window', 'Unapplied changes')
UNAPPLIED_QUESTION = QT_TRANSLATE_NOOP(
    'settings_window', 'Some changes have not been applied yet. What should happen to them?')


def ask_unapplied(parent):
    """The themed 「有尚未套用的修改」 question: 'apply' (apply and close, the primary / Enter
    action), 'discard' or 'keep' (keep editing; also Esc)."""
    modal = Modal(translate('settings_window', UNAPPLIED_TITLE),
                  translate('settings_window', UNAPPLIED_QUESTION), parent)
    modal.add_action(translate('settings_window', 'Discard changes'), 'discard')
    modal.add_action(translate('settings_window', 'Keep editing'), REJECT)
    modal.add_action(translate('settings_window', 'Apply and close'), 'apply', primary=True)
    try:
        modal.exec()
        role = modal.clicked_role()
        return role if role in ('apply', 'discard') else 'keep'
    finally:
        modal.deleteLater()
