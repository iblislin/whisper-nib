# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt: Semantic UI 2.5.0 components for PySide6 (Qt 6).

Self-contained: imports nothing but PySide6 and the standard library. See README.md for the
component list and their Semantic UI counterparts.

#16 (Task A2): the app-owned modules (tokens, stylesheet, motion, fonts, scrollbar, theme
helpers, icons, flow layout, waveform, list editor, chip editor, path field) moved to
whisperwriter.ui; the old module names are aliases of the moved modules and go with this
package in Task Z. The list editor, chip editor and path field build on this package's form
and toggle modules, so their names are resolved on first use (`__getattr__`) instead of
being imported here: importing them eagerly would make this package and theirs wait for each
other when the moved module is the first one imported.
"""
from .app import ThemeHelpers, install_theme_helpers, remove_theme_helpers, theme_helpers
from .button_group import ButtonGroup
from .buttons import Buttons
from .choice_modal import ChoiceModal
from .dimmer import Dimmer
from .field_row import FieldRow, RowLayout
from .fonts import base_font, pin_base_font
from .form import (
    Field, FocusFade, PromptLabel, has_error_state, popup_text, set_error_state, set_note,
)
from .header import DividingHeader
from .inputs import DecimalInput, Dropdown, NumberInput, TextArea
from .labeled_buttons import LabeledButtonGroup
from .labeled_input import IconLabel, IconPrefixedInput, LabeledInput, number_with_unit
from .loader import Loader, LoaderRing
from .loading import LoadingSpinner, is_loading, set_loading
from .message import Message
from .modal import Modal
from .progress import Progress
from .scrollbar import ScrollbarFade
from .segment import AttachedSegment
from .slider import LabeledSlider, Slider
from .stylesheet import build_stylesheet
from .table import Span, Table
from .toggle import Toggle, paint_toggle
from .vertical_tabs import VerticalTabs

__all__ = [
    'AttachedSegment', 'ButtonGroup', 'Buttons', 'Chip', 'ChipEditor', 'ChoiceModal', 'Column', 'DecimalInput', 'Dimmer', 'DividingHeader', 'Dropdown', 'Field', 'FieldRow', 'FocusFade',
    'IconLabel', 'IconPrefixedInput', 'LabeledButtonGroup', 'LabeledInput', 'LabeledSlider', 'Slider', 'ListEditor', 'Loader', 'LoaderRing', 'LoadingSpinner', 'Message', 'Modal', 'base_font', 'number_with_unit', 'pin_base_font',
    'NumberInput', 'PathField', 'Progress', 'PromptLabel', 'ScrollbarFade', 'TEXT', 'TOGGLE', 'TextArea', 'ThemeHelpers', 'RowLayout',
    'Span', 'Table', 'Toggle', 'VerticalTabs', 'build_stylesheet', 'has_error_state', 'install_theme_helpers', 'paint_toggle',
    'is_loading', 'popup_text', 'remove_theme_helpers', 'set_error_state', 'set_loading', 'set_note',
    'theme_helpers',
]


_MOVED_LAZY = {
    'Chip': 'chip_editor', 'ChipEditor': 'chip_editor',
    'Column': 'list_editor', 'ListEditor': 'list_editor', 'TEXT': 'list_editor',
    'TOGGLE': 'list_editor',
    'PathField': 'path_field',
}


def __getattr__(name):
    module = _MOVED_LAZY.get(name)
    if module is None:
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    import importlib
    return getattr(importlib.import_module(f'{__name__}.{module}'), name)
