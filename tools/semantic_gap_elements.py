# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The registry behind docs/semantic-gap.md (rc.5 item 2): one entry per KIND of UI element, saying
which Fomantic UI component and variation it is, how close it gets, and which states it has.

`tools/semantic_gap.py` walks the live windows and refuses to finish while a widget it found is
claimed by no entry (or by two); it also checks that every entry's declared states agree with the
states the application stylesheet gives those widgets. So this file cannot silently go stale
in either direction: a new widget needs an entry, and a style rule that gains or loses a state
needs the entry updated.

Status
  harness    the widget IS a fomantic_qt class (#16): the walk reports it as
             `fomantic_qt.<module>.<Class>`, every key of the row is such a class, and fomantic-qt
             ($FOMANTIC_QT_DIR, else ~/git/fomantic-qt; coverage.yaml) has a component with a
             harness for this component AND variation; `harness` names its coverage row. A row
             still on an app-owned widget is `styled` and says `harness after #16 F<n>` in its notes.
  styled     approximated by our theme: the look comes from Fomantic's values, no harness
             verifies this variation (or the element is app-specific).
  plain      the plain Qt look, or absent where Fomantic has the element.
  container  no look of its own (layout widgets, pages, windows' content areas); not counted.

States, per element: hover / active (pressed, or the selected / on look Fomantic calls
`.active`) / focus / disabled / loading.
  yes        present        no   missing: Fomantic defines it and the application can reach it
  n/a        Fomantic has no such state for this component, or the application never shows it
`source` says how the states were established: 'qss' = read from the stylesheet rules that reach
the live widgets (checked by the tool on every run; 'qss-sub' also counts the states of
sub-controls such as `::item` and `::handle`); 'painted' = a custom paintEvent, read from
the named code; 'composite' = made of other elements; 'none' = no states exist.
"""
from collections import namedtuple

Y, N, NA = 'yes', 'no', 'n/a'
HARNESS, STYLED, PLAIN, CONTAINER = 'harness', 'styled', 'plain', 'container'
STATE_NAMES = ('hover', 'active', 'focus', 'disabled', 'loading')

Element = namedtuple('Element', [
    'name', 'keys', 'fomantic', 'status', 'harness', 'states', 'source', 'notes', 'fixed', 'was',
    'deferred', 'masked'])


def element(name, keys, fomantic='', status=STYLED, harness=None, states=(), source='none',
            notes='', fixed='', was=None, deferred='', masked=None):
    """`states`: (hover, active, focus, disabled, loading) as Y / N / NA, in that order.
    `was`: {'status': ..., 'states': {...}} for what rc.5 changed. `masked`: {state: reason} where
    the stylesheet gives the state but a widget-local stylesheet overrides it in the live app."""
    state_map = dict(zip(STATE_NAMES, states)) if states else {}
    return Element(name, tuple(keys), fomantic, status, harness, state_map, source, notes, fixed,
                   was, deferred, masked or {})


def S(hover=NA, active=NA, focus=NA, disabled=NA, loading=NA):
    return (hover, active, focus, disabled, loading)


ELEMENTS = [
    # -- buttons ---------------------------------------------------------------------------------
    element('Button (grey, primary, basic, red)', ['fomantic_qt.button.Button'],
            'elements/button: ui button, ui primary button, ui basic button, ui icon button, '
            'ui loading button', HARNESS, 'button', S(Y, Y, Y, Y, Y), 'painted',
            notes='#199 (#16 F2, fomantic-qt row `button`): `ui/widgets/buttons.py` `Button` '
                  'is a subclass of fomantic-qt\'s `Button` (grey, primary, basic, red; the icon '
                  'button, the icon before the text and `set_icon`, `circular`, `set_menu`, '
                  '`set_loading`), every action button of the app. The red destructive button '
                  '(#103, #128), the circular play button of the recording timeline, the dev '
                  'menu button of the recent errors, KeyCaptureButton (it shows the pressed look '
                  'while it records) and the members of a button group are these buttons too. '
                  'The few raw QPushButtons left (the colour swatches, the vertical tab items, '
                  'the chip delete icon) keep the stylesheet',
            fixed='loading: `Button.set_loading` (button.css `.ui.loading.button`); icon button: '
                  'fomantic-qt\'s own padding',
            was={'states': {'loading': N}},
            deferred='nothing calls `set_loading` yet: 「檢查更新」 (ui/app_window.py UpdatesBlock) '
                     'could show it while a check runs'),
    element('Button group (choose a state)', ['widgets.ButtonGroup'],
            'elements/button: ui buttons (the selected member primary)', STYLED, None,
            S(Y, Y, Y, Y, NA), 'composite',
            notes='#199: `ui/widgets/buttons.py` `ButtonGroup`, a row of the app\'s fomantic-qt '
                  'buttons; fomantic-qt\'s own `ButtonGroup` marks the chosen member `.active` '
                  '(grey) and wraps at the ends, the app\'s chosen one is primary, the arrows '
                  'stop at the ends, Home / End jump, an option can be greyed or hidden'),
    element('Labeled button group (choose a state)',
            ['widgets.LabeledButtonGroup', 'fomantic_qt.button.LabeledButton',
             'fomantic_qt.label.Label'],
            'elements/button: ui labeled button (a basic label joined to a button), as a choice',
            STYLED, None, S(Y, Y, Y, Y, NA), 'composite',
            notes='0.2.2 #73, #199: `LabeledButtonGroup`, a ButtonGroup whose options are '
                  'fomantic-qt\'s `LabeledButton`s (a button with a basic label, the unit, joined '
                  'to its right); the chosen one is primary; the buttons are the Button states, '
                  'the label has none'),
    element('Button group (actions)', ['widgets.Buttons', 'SkillButtons'],
            'elements/button: ui buttons (grey + primary)', STYLED, None,
            S(Y, Y, Y, Y, NA), 'composite',
            notes='#199: `Buttons` sets the corners (`Button.set_corners`) so only the group\'s '
                  'outer ones are round. SkillButtons (ui/skill_buttons.py, #128) is this group '
                  'for 「安裝到 Claude Code」: a grey button and an icon-only red trash button'),
    element('Vertical tab item', ['widgets._TabButton[vtab]', 'widgets._Highlight'],
            'collections/menu: ui vertical tabular menu .item', STYLED, None,
            S(Y, Y, Y, Y, NA), 'qss',
            notes='stays app-side after #16 F7: fomantic-qt 0.8.0\'s `Menu` has no icon items in '
                  'a vertical menu (ValueError), a fixed 15rem width, no group headers, hidden '
                  'items, dot marks, keyboard focus or moving highlight; the active item\'s box '
                  'is one widget that glides from item to item (#147), drawn by the same qss'),
    element('Tabs of a page', ['fomantic_qt.menu.Menu'],
            'collections/menu: ui tabular menu', STYLED, None, S(Y, Y, Y, NA, NA), 'painted',
            notes='ui/widgets/tab_menu.py (#224, the 「詞庫」 page): fomantic-qt\'s `Menu` as one tab stop '
                  'with Left / Right / Home / End and a focus frame (an extension: an `a.item` '
                  'without an href takes no focus)'),
    element('Chip delete icon', ['widgets._DeleteButton[chip-delete]'],
            'elements/label: .delete.icon', STYLED, None, S(Y, NA, NA, NA, NA), 'painted',
            notes='opacity .5, 1 under the pointer (ChipEditor._DeleteButton.paintEvent); the chip '
                  'is the keyboard stop'),
    # -- toggles and inputs ----------------------------------------------------------------------
    element('Toggle', ['fomantic_qt.checkbox.Checkbox'], 'modules/checkbox: ui toggle checkbox',
            HARNESS, 'checkbox', S(Y, Y, Y, Y, NA), 'painted',
            notes='#198 (fomantic-qt row `checkbox`, 0.8.1): `ui/widgets/toggle.py` is a `Toggle(Checkbox)` '
                  'adapter that keeps `Toggle(text, checked)`; the list editor\'s toggle cells are '
                  '`checkbox.paint_toggle`. The label text .95 black while pressed or on '
                  '(checkbox.css `input:active ~ label`) is the module\'s own. One deviation in the '
                  'adapter: Enter is not taken (the window\'s default button gets it; the module '
                  'toggles on it)',
            fixed='active: the pressed label text (checkbox.css `input:active ~ label`)',
            was={'states': {'active': N}}),
    element('Text input', ['fomantic_qt.input.Input', 'fomantic_qt._editor.LineEditor'],
            'elements/input: ui input', HARNESS,
            'input', S(NA, NA, Y, Y, NA), 'painted',
            notes='#16 F3 (fomantic-qt row `input`): `ui/widgets/inputs.py` `TextInput` is '
                  '`Input(fluid=True)` with the names of a `QLineEdit`; `ui/widgets/stat_input.py` '
                  '`StatInput` is the same input with a label on each side (#207, the statistics '
                  'of the 修正 page, fomantic-qt 0.14.0). Fomantic\'s input has no '
                  'hover rule (the stylesheet input darkened its border under the pointer); '
                  '`:active` is overridden by `:focus` (later in input.css) and a pressed input '
                  'is always focused, so it is never visible. The path field, 詞庫\'s field for a '
                  'new word (#276) and the chip editor\'s (#460) are `ui action input`: the same '
                  '`Input` with `Button`s attached (`set_action`)'),
    element('Plain line edit (list editor)', ['QLineEdit'], 'elements/input: ui input',
            STYLED, None, S(Y, NA, Y, Y, NA), 'qss',
            notes='the add row of a list editor stays on the stylesheet (fomantic-qt\'s `Input` '
                  'has no icon-and-button row to put in a table cell)',
            fixed='hover: border rgba(34,36,38,.35) (input.css `input:hover:not(:focus)`)',
            was={'states': {'hover': N}}),
    element('Number input', ['fomantic_qt.number_input.NumberInput',
                             'fomantic_qt.number_input._IntEditor',
                             'fomantic_qt.number_input._DoubleEditor'],
            'elements/input: ui input (type=number)', HARNESS, 'number-input',
            S(NA, NA, Y, Y, NA), 'painted',
            notes='#207 (fomantic-qt row `number-input`): `ui/widgets/number_input.py` `NumberInput` '
                  'and `DecimalInput` keep the names of a `QSpinBox`; the unit is the module\'s right '
                  'label (`ui right labeled input`). Fomantic\'s input has no hover rule, so the '
                  'border no longer darkens under the pointer'),
    element('Textarea', ['widgets.TextArea[textarea]'], 'collections/form: ui form textarea',
            STYLED, None, S(Y, NA, Y, Y, NA), 'qss',
            fixed='hover (as the text input)', was={'states': {'hover': N}}),
    element('Text with a path', ['widgets.WrappingText'], 'collections/message: the text of a ui message',
            STYLED, None, S(), 'none',
            notes='#510: an app widget, a read-only text control for a text that names a path, because the '
                  'library\'s label breaks between words only. It has no box and looks like that label; '
                  '`Message` and `Modal` take it with `anywhere=True`'),
    element('Plain text box', ['QPlainTextEdit', '_TextEdit', '_RefEdit', 'widgets.DiffPlainTextEdit'],
            'collections/form: ui form textarea', STYLED, None, S(Y, NA, Y, Y, NA), 'qss',
            notes='border, radius and focus colour only (no padding rule, so a window may size the '
                  'box from the font)',
            fixed='hover (as the text input)', was={'states': {'hover': N}},
            masked={'disabled': 'no rule: Fusion\'s own disabled text (#BEBEBE) is within 4 '
                                'levels of DISABLED_TEXT over white (tests/test_semantic_states.py '
                                'measures it)'}),
    element('Dropdown', ['fomantic_qt.dropdown.Dropdown'], 'modules/dropdown: ui selection dropdown',
            HARNESS, 'dropdown', S(Y, Y, Y, Y, NA), 'painted',
            notes='#16 F3 (fomantic-qt row `dropdown`, 0.12.0): `ui/widgets/inputs.py` `Dropdown` '
                  'and `EditableDropdown` hold fomantic-qt\'s box and add the items with any '
                  'value, the wheel that edits only while focused and the cut-off of a long label. '
                  'Everything else is the box\'s: the scrolling menu of the languages, the menu '
                  'opening upward inside the window, disabled and hidden items with their '
                  'tooltip, the error state, type-ahead, `search` with `allow_additions` (the API '
                  'model name, `clearable`) and the icon label of the sound-device dropdown (`label_icon`); '
                  '`active` is the open look'),
    # -- form pieces -----------------------------------------------------------------------------
    element('Field (label above its control)', ['fomantic_qt.form.FormField'],
            'collections/form: ui form .field', HARNESS, 'form-field', S(NA, NA, NA, Y, NA),
            'painted',
            notes='#16 F4 (fomantic-qt row `form-field`, 0.13.0): `ui/widgets/form.py` `Field` '
                  'holds a `FormField` (the label, its error colour, the pointing prompt that '
                  'scales in, the label row\'s widgets, the field with no label, the control '
                  'that wraps) and adds what Fomantic has no counterpart for, below'),
    element('Field wrapper (whole-row hover, bar, hint)',
            ['widgets.Field[field]', 'widgets._Host', 'QLabel[field-label]'],
            'collections/table: ui selectable table row (the hover); the app\'s own bar and hint',
            STYLED, None, S(Y, NA, NA, Y, NA), 'qss',
            notes='the app\'s composition around the `FormField` (#16 F4). hover is the '
                  'whole-row selectable-table highlight; the 「需要重新啟動」 badge is a '
                  '`Label`; `QLabel[field-label]` is the bold title of the rows that are not a '
                  '`Field` (the model list, the choice modal)'),
    element('Field help line', ['QLabel[field-hint]', 'MiddleElidedLabel[field-hint]'],'globals/site: muted text colour', STYLED,
            None, S(NA, NA, NA, Y, NA), 'qss'),
    element('Table group title with a note', ['widgets._TitleWithNote'],
            'modules/accordion: the summary of fomantic-qt\'s title (0.875em, muted)', STYLED, None,
            S(NA, NA, NA, NA, NA), 'the widget\'s rich text',
            notes='「另一種選擇」 in the model list: fomantic-qt paints a summary only for a row that folds, '
                  'and cuts it; this one wraps'),
    element('Field note line', ['QLabel[field-note]', 'widgets.StateLabel[field-note]'],
            'elements/header: ui orange / ui red header text colours', STYLED, None,
            S(NA, NA, NA, Y, NA), 'qss',
            notes='a live line under a control (the token counters): hint grey, bold orange from '
                  'the warning level, bold red at the error level; the text always says why'),
    element('Error prompt (editors)', ['widgets.PromptLabel'],
            'collections/form: .field .pointing.prompt.label', STYLED, None, S(), 'none',
            notes='the prompt under a list editor, the chip editor and the path field; a `Field` '
                  'shows its own (fomantic-qt\'s `FormField`, #16 F4). harness after those '
                  'editors move'),
    element('Keycap', ['QLabel[key]'], 'elements/label: ui small basic label', STYLED, None,
            S(NA, NA, NA, Y, NA), 'qss',
            notes='harness after #16 (fomantic-qt row `label`; no family task yet in the plan)'),
    element('Chip', ['widgets.Chip[chip]', 'widgets.Chip[keycap]', 'widgets._ElidedLabel[chip-text]'],
            'elements/label: ui label with a delete icon (a keycap chip: ui basic label)', STYLED, None, S(NA, NA, Y, NA, NA), 'qss',
            notes='the harness has no delete icon yet; a chip has no hover look in Fomantic (only a '
                  'link label has)'),
    # -- tables and lists ------------------------------------------------------------------------
    element('Table', ['fomantic_qt.table.Table', 'fomantic_qt.table._GroupClip'],
            'collections/table: ui compact celled striped selectable table, with collapsible '
            'group rows', HARNESS, 'table', S(hover=Y, active=Y, focus=Y), 'painted',
            notes='#205 (#16 F8): ui/widgets/table.py over fomantic-qt\'s `Table`, every cell '
                  'painted by it; every table of the app but the recent errors (an item view, '
                  'below). The `active` row is the open transcript (`tr.active`). A group title '
                  'row may be collapsible '
                  '(the whisper.cpp list\'s 「舊版」, #188): the accordion\'s chevron, summary, '
                  'slide and focusable row (Tab, Enter / Space), an extension (deviation '
                  '`table-collapsible-rows`); `_GroupClip` holds the widgets of a group\'s rows. '
                  '`harness` since #198: the walk reports the app\'s subclass as the fomantic_qt class it is'),
    element('Table as an item view', ['ErrorTable[table]', 'ErrorListView[error-list]', 'ErrorHeader'],
            'collections/table: ui compact celled striped selectable table', STYLED, None,
            S(Y, NA, Y, NA, NA), 'painted',
            notes='ui/error_list.py (#110): the recent errors as a QListView with a delegate that '
                  'paints the rows from the same tokens as `Table` (stripe, hover over '
                  'the whole row, dividers, `.ui.compact.table td` padding), under a painted header; '
                  'only the rows on screen are painted and no widget is made per row. Hover is the '
                  'delegate\'s row under the pointer, focus a 1 px outline on the current row, and '
                  'the 「詳細」「複製」 cells are painted `ui button`s (hover and pressed looks)',
            deferred='the two buttons are painted, not `QPushButton`s: they answer the mouse '
                     'and, through the row, the keyboard (Enter, Space, Ctrl+C), but are not '
                     'separate stops in the tab order'),
    element('List editor rows', ['QTreeWidget[list-editor]', 'QHeaderView'],
            'collections/table: ui selectable table rows', STYLED, None, S(Y, Y, Y, Y, NA), 'qss-sub'),
    element('History list', ['QListWidget'], 'collections/table: ui selectable table rows', STYLED,
            None, S(Y, Y, Y, Y, NA), 'qss-sub',
            notes='row hover and selection are now also in the application stylesheet '
                  '(`QListWidget::item:hover` / `:selected`), the same values as the panel\'s own',
            fixed='the generic `QListWidget::item` rules exist, so a list needs no local sheet',
            deferred='ui/correction_panel.py still gives the list and its text boxes a '
                     'widget-level stylesheet (the same values); it can be deleted',
            masked={'disabled': 'no rule: Fusion\'s own disabled text (#BEBEBE) is within 4 levels '
                                'of DISABLED_TEXT over white'}),
    # -- feedback --------------------------------------------------------------------------------
    element('Message', ['fomantic_qt.message.Message', 'fomantic_qt.message._CloseButton'],
            'collections/message: ui info / warning / positive message', STYLED, None, S(), 'painted',
            notes='#16 F5 (#202): every message of the program (`ui/widgets/message.py`) is '
                  'fomantic-qt\'s `Message` (0.10.0, public API only): the box, the header and the '
                  'type colours painted by it, the text in a selectable label, the row of buttons '
                  '(`add_action`) its content widget, inside the box; collections/message is '
                  'pending in the harness'),
    element('Modal', ['fomantic_qt.modal.Modal', 'fomantic_qt.modal._Box'], 'modules/modal: ui tiny modal', HARNESS, 'modal',
            S(), 'painted',
            notes='#16 F6 (#203): every modal of the program (ui/widgets/modal.py) is fomantic-qt\'s '
                  '`Modal` (0.9.0, public API only): the dimmer and the box scaling in over the '
                  'parent\'s window, the title painted by the box, the text and the content widget '
                  'in its content area (a `QLabel`, so it is selectable and may have links), the '
                  'actions fomantic-qt `Button`s (their own row)'),
    element('Modal adapter (window and plumbing)',
            ['widgets.StandaloneHost'],
            'modules/modal: ui tiny modal', STYLED, None, S(), 'none',
            notes='ui/widgets/modal.py: the program\'s `Modal` is a subclass of fomantic-qt\'s that adds '
                  '`exec()`, the roles, `confirm` / `message` and the choice of options (not '
                  'dimmer-closable, selectable text, width at the configured em). With no window to be '
                  'in it sits in a frameless translucent top-level (`StandaloneHost`) as wide as '
                  'modal.css\'s computer tier needs and cut to the box with `setMask`; no styling of '
                  'its own. ChoiceModal (ui/widgets/choice_modal.py) is its rows of button groups',
            deferred='fomantic-qt has no mode for a modal in a window of its own, so the host is the '
                     'program\'s'),
    element('Modal dimmer', ['fomantic_qt.dimmer.Dimmer'], 'modules/dimmer: ui page dimmer', STYLED,
            None, S(), 'painted',
            notes='fomantic-qt\'s `Dimmer` (0.9.0, #16 F5, #202): the reload overlay\'s inverted dimmer '
                  '(`ui/widgets/dimmer.py` adds the clicks it takes and the following of the window '
                  'and the region), faded in over the module\'s 500 ms with `ease`; modals use the '
                  'dimmer of fomantic-qt\'s `Modal`. It exists only while the reload runs, so the '
                  'walk does not see it (`dimmer` is pending in the harness)',
            fixed='the element did not exist: a modal was a bare window over the app',
            was={'status': PLAIN}),
    element('Page picture under a fading modal', ['widgets.PageBackdrop'],
            'modules/dimmer: the page under ui page dimmer', STYLED, None, S(), 'none',
            notes='ui/widgets/page_picture.py (#345): a picture of the page right under the dimmer of a '
                  'modal while it fades, so that Qt does not paint the page again for each frame. It '
                  'looks like the page itself, has no styling of its own, and is taken away when the '
                  'fade ends'),
    element('Leaving rows (correction list)', ['widgets.LeavingRows', 'widgets._PaintedRows'],
            'modules/transition: fly out, for one row of a list', STYLED, None, S(), 'painted',
            notes='ui/widgets/leaving_rows.py (#346): a cover over the list that paints pictures of the '
                  'rows that were deleted, for 200 ms with ease-in-out; hidden otherwise. `_PaintedRows` is '
                  'never shown: it only paints those pictures. fomantic-qt\'s '
                  '`Transition` moves a widget, and a row of a list is none. The same kind of cover for a '
                  'group of the model list, `FoldSlide` (#328), exists only while it slides, so the walk '
                  'does not see it'),
    element('Text loader', ['fomantic_qt.loader.Loader'],
            'elements/loader: ui text loader (in a ui active inverted dimmer)', STYLED, None,
            S(), 'painted',
            notes='`ui/widgets/loader.py` (#16 F5, #202): fomantic-qt\'s `Loader` (0.10.0: the 0.6 s '
                  'linear ring, its own text of up to three lines, `set_text`), centred in an '
                  'inverted dimmer over the main window\'s content area while the engine reloads '
                  '(rc.5 item 23); it exists only while the reload runs, so the walk does not see it',
            fixed='the element did not exist: a reload showed only a message on the 狀態 page',
            was={'status': PLAIN}),
    element('Download row', ['fomantic_qt.contrib.download.DownloadRow', 'fomantic_qt.contrib.download._Line',
                             'fomantic_qt.contrib.centered_progress.CenteredProgress',
                             'fomantic_qt.progress.Progress'],
            'no Fomantic element: ui primary progress, ui text and a ui button', STYLED, None,
            S(hover=Y, active=Y, focus=Y), 'painted',
            notes='fomantic-qt\'s contrib layer (#143, #144): the Updates page\'s download, with '
                  '「取消」 / 「重試」, and its compact form in the model lists (a tiny bar and the '
                  'percentage, no button); the states are the button\'s. The same `Progress` is the '
                  'status page\'s tiny share bar (`ui/widgets/tiny_progress.py`, #202) and the '
                  'queue\'s and the export row\'s bar (`labelled_progress.py`)'),
    element('Accordion', ['fomantic_qt.accordion.Accordion', 'fomantic_qt.accordion._Clip'],
            'modules/accordion: ui accordion (one title, a table as its content)', STYLED, None,
            S(active=Y, focus=Y), 'painted',
            notes='fomantic-qt 0.7.0 (#188): the whisper.cpp model list\'s 「舊版」 group, closed at '
                  'first; the title is focusable (Tab, Enter / Space: an extension, a `div.title` '
                  'takes no focus in the browser) and carries a summary (also an extension). The '
                  'harness covers the default and styled accordion, not these two options'),
    element('Ratio bar (two segments)', ['RatioBar'], 'modules/progress: ui multiple small progress',
            STYLED, None, S(), 'painted',
            notes='ui/ratio_bar.py (#105): fomantic-qt has one bar with a 2.5em minimum width and '
                  '2.9.4 has no multiple form, so the track and the two segments are painted from '
                  'the small-progress tokens; a tooltip popup per segment, no states'),
    element('Tooltip', [], 'modules/popup: ui popup', STYLED, None, S(), 'none',
            notes='a fomantic-qt `Popup` since #25 (F10), created on demand by '
                  'ui/widgets/tooltip_popup.py (no widget in the tree); rich text keeps QToolTip'),
    # -- structure -------------------------------------------------------------------------------
    element('Dividing header', ['fomantic_qt.header.Header'],
            'elements/header: ui dividing header', HARNESS, 'header', S(), 'none',
            notes='fomantic-qt\'s `Header(dividing=True, width=None)` inside the margins '
                  'header.css gives a header (ui/widgets/header.py, #16 F7); the settings '
                  'sections, the status page, the vertical tabs\' group titles'),
    element('Vertical tabs pane', ['QFrame[vtabs-pane]'],
            'elements/segment: ui attached segment', STYLED, None, S(), 'none',
            notes='the harness has default, basic, raised, stacked and padded segments'),
    element('Mode segment', ['fomantic_qt.segment.Segment'],
            'elements/segment: ui bottom attached segment (under top attached buttons)', HARNESS,
            'segment', S(), 'painted',
            notes='#207 (fomantic-qt 0.14.0 `flush=True`): `ui/widgets/attached_segment.py` '
                  '`AttachedSegment` is `Segment(attached=\'bottom\', follows_attached=True, '
                  'flush=True)` under a `top attached` group; the settings of the mode it selects'),
    element('Scroll bar', ['QScrollBar'], 'globals/site: custom scrollbar', STYLED, None,
            S(Y, NA, NA, NA, NA), 'qss-sub', notes='the thumb fades 0.2 s on hover (ScrollbarFade)'),
    element('Plain text', ['QLabel', 'QLabel[count]', 'QLabel[key-plus]', 'NameLabel', 'TypingPreview'],
            'globals/site: body text', STYLED, None, S(NA, NA, NA, Y, NA), 'qss',
            notes='text colour is the palette\'s WindowText',
            fixed='the palette text colour is Semantic\'s rgba(0,0,0,.87), not pure black',
            was={'status': PLAIN, 'states': {}},
            deferred='ui/correction_panel.py and evalset/ui.py give their labels and text boxes '
                     'local stylesheets with their own `color` rules (theme tokens, but set per '
                     'window instead of coming from the application sheet)'),
    # -- painted elements ------------------------------------------------------------------------
    element('Waveform seek bar', ['widgets.Waveform'], 'modules/slider: ui slider', STYLED,
            None, S(NA, NA, Y, Y, NA), 'painted',
            notes='ui/widgets/waveform.py: focus ring; 0.5 opacity when disabled (slider.css); '
                  'the pointing cursor is the hover cue (Fomantic\'s hover is the thumb\'s '
                  'background, and there is no thumb)',
            fixed='disabled: painted at 0.5 opacity (slider.css `.ui.disabled.slider`)',
            was={'states': {'disabled': N}}),
    element('Slider', ['fomantic_qt.slider.Slider'],
            'modules/slider: ui slider', HARNESS, 'slider', S(Y, NA, Y, Y, NA), 'painted',
            notes='#16 F9: `ui/widgets/slider.py` `Slider(FomanticSlider)`, width=None so it follows its layout; '
                  'the thumb lights (#F2F2F2, 0.3 s) under the pointer and while the '
                  'slider has focus; disabled paints the whole slider at 0.5 opacity as one '
                  'group (slider.css `.ui.disabled.slider`). The read-out beside it is a plain '
                  'label inside `ui/widgets/slider.py` `LabeledSlider`'),
    element('Status dot', ['StatusDot'], 'elements/label: ui empty circular green label', STYLED,
            None, S(), 'painted'),
    element('Recording badge', ['RecIndicator'], 'elements/label: ui red label with an icon',
            STYLED, None, S(), 'painted',
            notes='drawn by ui/rec_indicator.py, pulses while recording (no Fomantic pulse)'),
    element('Label style cards', ['StyleCards', 'Picture'], 'views/card: ui cards, one selectable',
            STYLED, None, S(NA, NA, Y, Y, NA), 'painted',
            notes='ui/style_cards.py (#255): one choice, a card per style with a moving picture '
                  'painted by the real label; the chosen card has a PRIMARY border, darker with '
                  'the keyboard focus'),
    element('Page logo', ['LogoBanner'], 'elements/image: ui centered image', STYLED, None,
            S(), 'painted',
            notes='ui/app_window.py (rc.6 item 4): the engraved logo at the top of the 狀態 and '
                  '診斷 pages, rendered by icons.logo_pixmap; a picture has no states'),
    element('Activity heatmap grid', ['HeatmapGrid'], 'none (Fomantic has no calendar heatmap)',
            STYLED, None, S(Y, NA, NA, NA, NA), 'painted',
            notes='ui/activity_heatmap.py (#16): 53 x 7 cells in 5 levels of PRIMARY, hover ring '
                  'and a popup tooltip; the metric is chosen by three widgets.LabeledButtonGroup totals under it'),
    element('Token rate chart', ['TokenRateCanvas'], 'none (Fomantic has no chart)',
            STYLED, None, S(Y, NA, NA, NA, NA), 'painted',
            notes='ui/token_rate_chart.py (#27): a QPainter line chart with PRIMARY area fill, Y '
                  'from 0, X from dictation 1; the hovered point is ringed and named in a popup '
                  'tooltip; the length is chosen by a widgets.ButtonGroup above it'),
    element('Tray menu', ['QMenu', 'widgets.DangerMenu'], 'modules/dropdown: ui dropdown .menu',
            STYLED, None, S(Y, NA, NA, Y, NA), 'none',
            notes='item hover is `QMenu::item:selected`; widgets.DangerMenu (#327, the menu of a '
                  'record) draws the entry that deletes on the ground of a negative message'),
    element('Shortcut key table', ['_ShortcutTable'], 'collections/table: ui table', STYLED, None,
            S(), 'none',
            deferred='ui/correction_panel.py builds this table by hand; the app table '
                     '(ui/widgets/table.py) would give it the header, stripes and hover'),
    # -- containers (no look of their own) -------------------------------------------------------
    element('Pages, windows and composites',
            ['AboutPage', 'ActivityHeatmap', 'ApiAccountPanel', 'AppWindow', 'CorrectionPage', 'CorrectionPanel', 'CorrectionPopup',
             'Ct2ModelList', 'CursorTraceBlock', 'DiagnosticsPage', 'DictionaryPage','HotkeyListEditor', 'KeyCaps', 'LabelStats', 'ListenWindow', 'ModelList',
             'PreviewNeeds', '_Shown',      # #235: the Message in it is an element of its own
             'ReadWindow', 'RecentErrorsBlock', 'SettingPathField', 'SoundDeviceInput', 'StateCell', 'StatusPage', 'Strip[strip]', 'StyleParts', 'TokenRateChart', 'TrainingSkillRow', 'TranscriptsPage', 'UpdateSteps', 'UpdatesBlock', 'WinHotkeyInput',
             'WinHotkeyPanel',
             'WaitingNote',     # #296: the Message and the button in it are elements of their own
             'widgets.AudioTimeline', 'widgets.ChipEditor',
             'widgets.FieldRow', 'widgets.LabeledSlider', 'widgets.Dropdown', 'widgets.EditableDropdown', 'widgets.ListEditor', 'widgets.InkRoom', 'widgets.SwitchRow', 'widgets.DividingHeader', 'widgets._Header', 'widgets.VerticalTabs',
             'widgets._ChipArea',
             'widgets._Column[vtabs-column]', 'QScrollArea', 'QScrollArea[vtabs-scroll]',
             'QStackedWidget', 'QWidget'],
            '', CONTAINER, None, S(), 'none'),
]

# Elements that are not widgets in the tree, or that the application deliberately leaves to the
# platform. (name, Fomantic component, status, why)
NON_TREE = [
    ('Window frame and title bar', 'none (Fomantic has no window chrome)', PLAIN,
     'deliberate: regular windows use the native frame (ui-design.md, Windows and layout)'),
    ('File picker (QFileDialog)', 'elements/input: ui action file input opens it', PLAIN,
     'deliberate: the OS picker, native on purpose (ui-design.md, allowed native exceptions)'),
    ('Tray icon', 'none', PLAIN, 'deliberate: not stylable; its menu is the themed Tray menu'),
    ('Drag-and-drop drop indicator (list editor reorder)', 'none (Fomantic has no drag and drop)',
     PLAIN, 'Qt\'s own insertion line; Fomantic defines nothing to copy'),
]

# The element a raw Qt class (created outside src/whispernib/ui/widgets/) becomes, for the source scan
# table. A class that is only a layout widget maps to None.
RAW_CLASS_ELEMENT = {
    'QLabel': 'Plain text (a label takes its look from its role: field label, keycap, ...)',
    'QLineEdit': 'Plain line edit (list editor)',
    'QListWidget': 'History list',
    'QMenu': 'Tray menu',
    'QPlainTextEdit': 'Plain text box',
    'QPushButton': None,        # the colour swatch, the vertical tab item and the chip delete icon paint themselves,
    'QScrollArea': None,
    'QToolButton': 'Icon button (the stylesheet\'s QToolButton rule; the only call is the frameless '
                   'Window\'s close button, which no window uses in rc.5)',
    'QWidget': None,
}
