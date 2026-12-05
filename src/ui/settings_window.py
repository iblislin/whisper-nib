import os
import sys
from dotenv import set_key, load_dotenv
from PySide6.QtWidgets import (
    QApplication, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox,
    QMessageBox, QTabWidget, QWidget, QSizePolicy, QSpacerItem, QToolButton, QStyle, QFileDialog,
    QScrollArea, QFrame
)
from PySide6.QtCore import Qt, QCoreApplication, QProcess, Signal
from PySide6.QtGui import QGuiApplication

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from ui import theme
from ui.base_window import BaseWindow
from utils import ConfigManager

load_dotenv()

# Of model_options.local, the whisper.cpp backend honours only these; the rest (model,
# device, compute_type, condition_on_previous_text, without_timestamps, model_path) are
# faster-whisper/CTranslate2 settings, CUDA-centric, and are hidden while it is selected.
WHISPERCPP_LOCAL_KEYS = ('backend', 'vad_filter')


def model_option_visible(sub_category, key, use_api, backend):
    """
    Whether a model_options.<sub_category>.<key> setting applies, and so is shown.

    api: only with use_api. local and whispercpp: only without it; then the whispercpp
    section only for backend 'whispercpp', and of local only WHISPERCPP_LOCAL_KEYS for it.
    """
    if sub_category == 'api':
        return bool(use_api)
    if use_api:
        return sub_category not in ('local', 'whispercpp')
    whispercpp = backend == 'whispercpp'
    if sub_category == 'whispercpp':
        return whispercpp
    if sub_category == 'local':
        return key in WHISPERCPP_LOCAL_KEYS if whispercpp else True
    return True


# 820 tall since the Semantic UI theme (ui/theme.py, 13 pt base font, roomier inputs): the
# longest tab (Model options) then shows without scrolling where the screen allows it.
PREFERRED_SIZE = (700, 820)
MINIMUM_SIZE = (560, 420)
# The window also widens, up to the screen, until every tab title fits without the tab
# bar's scroll arrows: at 13 pt the six titles alone need more than 700 px.
TAB_BAR_ALLOWANCE = 30  # the layout's side margins plus the pane's border
# Room the native frame (title bar, borders) and the taskbar-side margin take out of
# QScreen.availableGeometry(), which does not include the window decoration.
FRAME_ALLOWANCE = (40, 90)

DISCARD_TITLE = '尚未儲存的變更'
DISCARD_QUESTION = '設定有變更尚未儲存，要放棄變更並關閉嗎？'


class SettingsWindow(BaseWindow):
    # A real window with the platform's title bar (minimise / maximise / close), resizable
    # and scrollable. The frameless fixed 700x700 window of the other windows cannot be
    # minimised or closed by anything but its own button, and did not fit a 1080p screen at
    # 125-150 % scaling, which put its bottom buttons out of reach.
    FRAMELESS = False

    settings_closed = Signal()
    settings_saved = Signal()

    def __init__(self):
        """Initialize the settings window."""
        super().__init__('Settings', *PREFERRED_SIZE)
        self.schema = ConfigManager.get_schema()
        self.init_settings_ui()
        self.fit_to_screen()
        self.mark_clean()

    def fit_to_screen(self):
        """Start at the preferred size, but never taller or wider than the screen allows."""
        available = QGuiApplication.primaryScreen().availableGeometry()
        wanted = max(PREFERRED_SIZE[0], self.tabs.tabBar().sizeHint().width() + TAB_BAR_ALLOWANCE)
        width = max(1, min(wanted, available.width() - FRAME_ALLOWANCE[0]))
        height = max(1, min(PREFERRED_SIZE[1], available.height() - FRAME_ALLOWANCE[1]))
        self.setMinimumSize(min(MINIMUM_SIZE[0], width), min(MINIMUM_SIZE[1], height))
        self.resize(width, height)
        self.setWindowPosition()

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
        self.tabs = QTabWidget()
        self.main_layout.addWidget(self.tabs)

        self.create_tabs()
        self.create_buttons()

        # Show only the model options that apply: the use_api checkbox picks api vs local,
        # and the local backend combobox picks faster-whisper's keys vs the whispercpp section.
        self.use_api_checkbox = self.findChild(QCheckBox, 'model_options_use_api_input')
        self.backend_combobox = self.findChild(QComboBox, 'model_options_local_backend_input')
        if self.use_api_checkbox:
            self.use_api_checkbox.stateChanged.connect(self.refresh_model_option_visibility)
        if self.backend_combobox:
            self.backend_combobox.currentTextChanged.connect(self.refresh_model_option_visibility)
        self.refresh_model_option_visibility()

    def create_tabs(self):
        """Create tabs for each category in the schema."""
        for category, settings in self.schema.items():
            tab = QWidget()
            tab_layout = QVBoxLayout()
            tab.setLayout(tab_layout)
            # Each tab scrolls on its own, so a long tab (or a small screen) never pushes
            # the buttons below the tabs out of the window.
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(tab)
            self.tabs.addTab(scroll, category.replace('_', ' ').capitalize())

            self.create_settings_widgets(tab_layout, category, settings)
            tab_layout.addSpacerItem(QSpacerItem(20, 40, QSizePolicy.Minimum, QSizePolicy.Expanding))

    def create_settings_widgets(self, layout, category, settings):
        """Create widgets for each setting in a category."""
        for sub_category, sub_settings in settings.items():
            if isinstance(sub_settings, dict) and 'value' in sub_settings:
                self.add_setting_widget(layout, sub_category, sub_settings, category)
            else:
                for key, meta in sub_settings.items():
                    self.add_setting_widget(layout, key, meta, category, sub_category)

    def create_buttons(self):
        """Create reset, save and close buttons."""
        reset_button = QPushButton('Reset to saved settings')
        reset_button.setObjectName('settings_reset_button')
        reset_button.clicked.connect(self.reset_settings)

        save_button = QPushButton('Save')
        save_button.setObjectName('settings_save_button')
        theme.mark(save_button, theme.PRIMARY_VARIANT)
        save_button.clicked.connect(self.save_settings)

        close_button = QPushButton('關閉')
        close_button.setObjectName('settings_close_button')
        close_button.clicked.connect(self.close)

        row = QHBoxLayout()
        row.addWidget(reset_button, 2)
        row.addWidget(save_button, 2)
        row.addWidget(close_button, 1)
        self.main_layout.addLayout(row)

    def add_setting_widget(self, layout, key, meta, category, sub_category=None):
        """Add a setting widget to the layout."""
        item_layout = QHBoxLayout()
        label = QLabel(f"{key.replace('_', ' ').capitalize()}:")
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        widget = self.create_widget_for_type(key, meta, category, sub_category)
        if not widget:
            return

        help_button = self.create_help_button(meta.get('description', ''))

        item_layout.addWidget(label)
        if isinstance(widget, QWidget):
            item_layout.addWidget(widget)
        else:
            item_layout.addLayout(widget)
        item_layout.addWidget(help_button)
        layout.addLayout(item_layout)

        # Set object names for the widget, label, and help button
        widget_name = f"{category}_{sub_category}_{key}_input" if sub_category else f"{category}_{key}_input"
        label_name = f"{category}_{sub_category}_{key}_label" if sub_category else f"{category}_{key}_label"
        help_name = f"{category}_{sub_category}_{key}_help" if sub_category else f"{category}_{key}_help"
        
        label.setObjectName(label_name)
        help_button.setObjectName(help_name)
        
        if isinstance(widget, QWidget):
            widget.setObjectName(widget_name)
        else:
            # If it's a layout (for model_path), set the object name on the QLineEdit
            line_edit = widget.itemAt(0).widget()
            if isinstance(line_edit, QLineEdit):
                line_edit.setObjectName(widget_name)

    def create_widget_for_type(self, key, meta, category, sub_category):
        """Create a widget based on the meta type."""
        meta_type = meta.get('type')
        current_value = self.get_config_value(category, sub_category, key, meta)

        if meta_type == 'bool':
            return self.create_checkbox(current_value, key)
        elif meta_type == 'str' and 'options' in meta:
            return self.create_combobox(current_value, meta['options'])
        elif meta_type == 'str':
            return self.create_line_edit(current_value, key)
        elif meta_type in ['int', 'float']:
            return self.create_line_edit(str(current_value))
        return None

    def create_checkbox(self, value, key):
        widget = QCheckBox()
        widget.setChecked(value)
        if key == 'use_api':
            widget.setObjectName('model_options_use_api_input')
        return widget

    def create_combobox(self, value, options):
        widget = theme.style_combo_items(QComboBox())
        widget.addItems(options)
        # YAML 1.1 reads a bare on/off as a boolean (whispercpp.flash_attn: off -> False).
        if isinstance(value, bool) and {'on', 'off'} <= set(options):
            value = 'on' if value else 'off'
        widget.setCurrentText('' if value is None else str(value))
        return widget

    def create_line_edit(self, value, key=None):
        widget = QLineEdit(value)
        if key == 'api_key':
            widget.setEchoMode(QLineEdit.Password)
            widget.setText(os.getenv('OPENAI_API_KEY') or value)
        elif key == 'model_path':
            layout = QHBoxLayout()
            layout.addWidget(widget)
            browse_button = QPushButton('Browse')
            browse_button.clicked.connect(lambda: self.browse_model_path(widget))
            layout.addWidget(browse_button)
            layout.setContentsMargins(0, 0, 0, 0)
            container = QWidget()
            container.setLayout(layout)
            return container
        return widget

    def create_help_button(self, description):
        help_button = QToolButton()
        help_button.setIcon(self.style().standardIcon(QStyle.SP_MessageBoxQuestion))
        help_button.setAutoRaise(True)
        help_button.setToolTip(description)
        help_button.setCursor(Qt.PointingHandCursor)
        help_button.setFocusPolicy(Qt.TabFocus)
        help_button.clicked.connect(lambda: self.show_description(description))
        return help_button

    def get_config_value(self, category, sub_category, key, meta):
        # Fall back to the schema default only when the key is absent (None). `or` also
        # replaced legitimate falsy values — False, 0, "" — so an unchecked box was shown
        # checked and saved back as True the next time the user pressed Save.
        if sub_category:
            value = ConfigManager.get_config_value(category, sub_category, key)
        else:
            value = ConfigManager.get_config_value(category, key)
        return meta['value'] if value is None else value

    def browse_model_path(self, widget):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select Whisper Model File", "", "Model Files (*.bin);;All Files (*)")
        if file_path:
            widget.setText(file_path)

    def show_description(self, description):
        """Show a description dialog."""
        QMessageBox.information(self, 'Description', description)

    def save_settings(self):
        """Save the settings to the config file and .env file."""
        self.iterate_settings(self.save_setting)

        # Save the API key to the .env file
        api_key = ConfigManager.get_config_value('model_options', 'api', 'api_key') or ''
        set_key('.env', 'OPENAI_API_KEY', api_key)
        os.environ['OPENAI_API_KEY'] = api_key

        # Remove the API key from the config
        ConfigManager.set_config_value(None, 'model_options', 'api', 'api_key')

        ConfigManager.save_config()
        # What is on screen is now what is on disk, so closing below must not ask again.
        self.mark_clean()
        QMessageBox.information(self, 'Settings Saved', 'Settings have been saved. The application will now restart.')
        self.settings_saved.emit()
        self.close()

    def save_setting(self, widget, category, sub_category, key, meta):
        value = self.get_widget_value_typed(widget, meta.get('type'))
        if sub_category:
            ConfigManager.set_config_value(value, category, sub_category, key)
        else:
            ConfigManager.set_config_value(value, category, key)

    def reset_settings(self):
        """Reset the settings to the saved values."""
        ConfigManager.reload_config()
        self.update_widgets_from_config()
        self.mark_clean()

    def update_widgets_from_config(self):
        """Update all widgets with values from the current configuration."""
        self.iterate_settings(self.update_widget_value)

    def update_widget_value(self, widget, category, sub_category, key, meta):
        """Update a single widget with the value from the configuration."""
        if sub_category:
            config_value = ConfigManager.get_config_value(category, sub_category, key)
        else:
            config_value = ConfigManager.get_config_value(category, key)

        self.set_widget_value(widget, config_value, meta.get('type'))

    def set_widget_value(self, widget, value, value_type):
        """Set the value of the widget."""
        if isinstance(widget, QCheckBox):
            widget.setChecked(value)
        elif isinstance(widget, QComboBox):
            widget.setCurrentText(value)
        elif isinstance(widget, QLineEdit):
            widget.setText(str(value) if value is not None else '')
        elif isinstance(widget, QWidget) and widget.layout():
            # This is for the model_path widget
            line_edit = widget.layout().itemAt(0).widget()
            if isinstance(line_edit, QLineEdit):
                line_edit.setText(str(value) if value is not None else '')

    def get_widget_value_typed(self, widget, value_type):
        """Get the value of the widget with proper typing."""
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        elif isinstance(widget, QComboBox):
            return widget.currentText() or None
        elif isinstance(widget, QLineEdit):
            text = widget.text()
            if value_type == 'int':
                return int(text) if text else None
            elif value_type == 'float':
                return float(text) if text else None
            else:
                return text or None
        elif isinstance(widget, QWidget) and widget.layout():
            # This is for the model_path widget
            line_edit = widget.layout().itemAt(0).widget()
            if isinstance(line_edit, QLineEdit):
                return line_edit.text() or None
        return None

    def refresh_model_option_visibility(self, *_):
        """Re-apply model_option_visible() to every model_options widget."""
        use_api = bool(self.use_api_checkbox and self.use_api_checkbox.isChecked())
        backend = self.backend_combobox.currentText() if self.backend_combobox else 'ctranslate2'
        self.iterate_settings(
            lambda w, c, s, k, m: self.toggle_widget_visibility(w, c, s, k, use_api, backend))

    def toggle_api_local_options(self, use_api):
        """Toggle visibility of API and local options (kept for callers of the old name)."""
        self.refresh_model_option_visibility()

    def toggle_widget_visibility(self, widget, category, sub_category, key, use_api, backend='ctranslate2'):
        if category != 'model_options' or sub_category not in ('api', 'local', 'whispercpp'):
            return
        visible = model_option_visible(sub_category, key, use_api, backend)
        widget.setVisible(visible)

        # Also toggle visibility of the corresponding label and help button
        label = self.findChild(QLabel, f"{category}_{sub_category}_{key}_label")
        help_button = self.findChild(QToolButton, f"{category}_{sub_category}_{key}_help")
        if label:
            label.setVisible(visible)
        if help_button:
            help_button.setVisible(visible)


    def iterate_settings(self, func):
        """Iterate over all settings and apply a function to each."""
        for category, settings in self.schema.items():
            for sub_category, sub_settings in settings.items():
                if isinstance(sub_settings, dict) and 'value' in sub_settings:
                    widget = self.findChild(QWidget, f"{category}_{sub_category}_input")
                    if widget:
                        func(widget, category, None, sub_category, sub_settings)
                else:
                    for key, meta in sub_settings.items():
                        widget = self.findChild(QWidget, f"{category}_{sub_category}_{key}_input")
                        if widget:
                            func(widget, category, sub_category, key, meta)

    def raw_widget_value(self, widget):
        """The value a widget shows, untyped: unlike get_widget_value_typed it never raises
        on half-typed text such as 'abc' in an int field."""
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QWidget) and widget.layout():
            line_edit = widget.layout().itemAt(0).widget()  # the model_path container
            if isinstance(line_edit, QLineEdit):
                return line_edit.text()
        return None

    def widget_values(self):
        """Every setting widget's current value, keyed by (category, sub_category, key)."""
        values = {}
        self.iterate_settings(
            lambda w, category, sub_category, key, meta:
                values.__setitem__((category, sub_category, key), self.raw_widget_value(w)))
        return values

    def mark_clean(self):
        """Remember what the widgets show now as the saved state.

        This is a snapshot of the widgets, not a comparison against ConfigManager's values:
        the API key field is filled from the OPENAI_API_KEY environment variable while the
        config holds none, so a value-by-value comparison would call a window nobody touched
        'changed'."""
        self._clean_values = self.widget_values()

    def has_unsaved_changes(self):
        return self.widget_values() != self._clean_values

    def keyPressEvent(self, event):
        """Esc closes the window, like the native close button."""
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        """Close silently when nothing changed; otherwise ask before discarding changes."""
        if self.has_unsaved_changes():
            reply = QMessageBox.question(
                self,
                DISCARD_TITLE,
                DISCARD_QUESTION,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            ConfigManager.reload_config()  # Revert to last saved configuration
            self.update_widgets_from_config()
            self.mark_clean()

        self.settings_closed.emit()
        super().closeEvent(event)
