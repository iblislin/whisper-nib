#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Semantic gap inventory (rc.5 item 2): what every window of WhisperNib is made of, and how
close each element is to the Fomantic UI component it stands for.

Two independent passes find the elements:

  (a) a LIVE walk: every window, page, modal and popup is built offscreen
      at its minimum size in zh-TW, and every widget in it is listed with its class, object
      name, the app widget it is (if any), its dynamic properties and the states the
      stylesheet gives it (hover / pressed / focus / disabled / checked);
  (b) a SOURCE scan (AST) for raw Qt widgets created outside src/whisperwriter/ui/widgets/.

`tools/semantic_gap_elements.py` is the hand-kept registry that says, per element kind, which
Fomantic component and variation it is, its status (harness / styled / plain) and which states
it has. This tool refuses to finish while a widget it walked has no registry entry, so a new
widget cannot slip in unclassified; `--doc` writes docs/semantic-gap.md from walk + scan +
registry.

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/semantic_gap.py --walk
    QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/semantic_gap.py --doc docs/semantic-gap.md

The scenes use synthetic data in a temporary directory; nothing of the user's recordings or
configuration is read or written.
"""
import argparse
import ast
import collections
import os
import re
import sys
import tempfile
import wave
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
# the application package (#18): what is walked and what paths are relative to
PACKAGE = os.path.join(SRC, 'whisperwriter')
sys.path.insert(0, SRC)
sys.path.insert(0, os.path.join(REPO, 'tools'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

PSEUDO_STATES = ('hover', 'pressed', 'focus', 'disabled', 'checked')
# QSS pseudo-states that stand for the same thing in the registry's vocabulary
STATE_ALIASES = {'on': 'checked', 'selected': 'checked', 'active': 'pressed'}

PROPERTY_NAMES = ('semanticRole', 'semantic', 'semanticGroup', 'semanticError', 'semanticMessage')


# -- the stylesheet as rules ---------------------------------------------------------------------

_COMPOUND = re.compile(r'^(?P<type>[A-Za-z_*]\w*)?(?P<rest>.*)$')


def parse_compound(text):
    """'QLabel[semanticRole="count"]:disabled' ->
    (type, {property: value}, object name, {pseudo-states}, has sub-control)."""
    subcontrol = text.split('::', 1)[1].split(':')[0] if '::' in text else ''
    # a sub-control's pseudo-states follow it: 'QListWidget::item:hover'
    text = text.replace('::' + subcontrol, '', 1) if subcontrol else text
    m = _COMPOUND.match(text)
    kind = m.group('type') or ''
    rest = m.group('rest')
    attrs = dict(re.findall(r'\[(\w+)="([^"]*)"\]', rest))
    ident = re.search(r'#([\w-]+)', rest)
    rest_no_attrs = re.sub(r'\[[^\]]*\]', '', rest)
    states = set()
    for name in re.findall(r':(!?\w+)', rest_no_attrs):
        if not name.startswith('!'):
            states.add(STATE_ALIASES.get(name, name))
    return kind, attrs, (ident.group(1) if ident else None), states, subcontrol


def parse_rules(sheet):
    """[(subject compound, [ancestor compounds])]; a sheet with no selector at all (a widget's
    bare declarations) yields [None], meaning 'this widget itself'."""
    sheet = re.sub(r'/\*.*?\*/', '', sheet or '', flags=re.S)
    if sheet.strip() and '{' not in sheet:
        return [None]
    rules = []
    for block in sheet.split('}'):
        if '{' not in block:
            continue
        for selector in block.split('{', 1)[0].split(','):
            parts = [p for p in re.split(r'\s*>\s*|\s+', selector.strip()) if p]
            if parts:
                rules.append((parse_compound(parts[-1]), [parse_compound(p) for p in parts[:-1]]))
    return rules


def class_chain(widget):
    names = []
    meta = widget.metaObject()
    while meta is not None:
        names.append(meta.className())
        meta = meta.superClass()
    return names


def _matches(widget, compound):
    kind, attrs, ident, _states, _sub = compound
    if kind and kind != '*' and kind not in class_chain(widget):
        return False
    if ident and widget.objectName() != ident:
        return False
    for name, value in attrs.items():
        actual = widget.property(name)
        if isinstance(actual, bool):
            actual = 'true' if actual else 'false'
        if actual is None or str(actual) != value:
            return False
    return True


def _ancestors(widget):
    parent = widget.parentWidget()
    while parent is not None:
        yield parent
        parent = parent.parentWidget()


def matching_rules(widget, rules):
    """The subject compounds of `rules` that apply to `widget` (ancestor selectors honoured)."""
    out = []
    chain = list(_ancestors(widget))
    for rule in rules:
        if rule is None:
            continue
        subject, ancestors = rule
        if _matches(widget, subject) and all(any(_matches(a, c) for a in chain) for c in ancestors):
            out.append(subject)
    return out


def style_states(widget, app_rules):
    """(rules reaching the widget, its pseudo-states, its sub-controls' pseudo-states as
    'item:hover' strings)."""
    reached = 0
    states = set()
    sub_states = set()
    owners = [(widget, app_rules)]
    for owner in [widget] + list(_ancestors(widget)):
        own = parse_rules(owner.styleSheet())
        if own == [None]:
            if owner is widget:
                reached += 1
            continue
        owners.append((widget, own))
    for target, rules in owners:
        for subject in matching_rules(target, rules):
            reached += 1
            if not subject[4]:       # a sub-control's states belong to the sub-control
                states |= {s for s in subject[3] if s in PSEUDO_STATES}
            else:
                sub_states |= {f'{subject[4]}:{s}' for s in subject[3] if s in PSEUDO_STATES}
    return reached, states, sub_states


# -- the live walk -------------------------------------------------------------------------------

class Row:
    """One widget seen in one scene."""
    __slots__ = ('scene', 'cls', 'qt_base', 'module', 'object_name', 'props', 'text', 'rules',
                 'states', 'sub_states', 'enabled', 'path', 'fomantic')

    def key(self):
        return element_key(self)


def qt_base(widget):
    from PySide6 import QtWidgets
    for name in class_chain(widget):
        if hasattr(QtWidgets, name):
            return name
    return class_chain(widget)[0]


def describe(widget, scene, app_rules, path):
    row = Row()
    row.scene = scene
    row.cls = type(widget).__name__
    row.qt_base = qt_base(widget)
    row.module = type(widget).__module__
    # an adapter in ui/widgets that subclasses a fomantic_qt class (`Toggle(Checkbox)`) is that
    # fomantic_qt class: the first one along its MRO, module-qualified
    row.fomantic = next((f'{c.__module__}.{c.__name__}' for c in type(widget).__mro__
                         if c.__module__.startswith(FOMANTIC_PREFIX)), '')
    row.object_name = widget.objectName()
    row.props = {n: widget.property(n) for n in PROPERTY_NAMES
                 if isinstance(widget.property(n), str) and widget.property(n)}
    text = ''
    for getter in ('text', 'title', 'windowTitle'):
        fn = getattr(widget, getter, None)
        if callable(fn):
            try:
                value = fn()
            except TypeError:
                continue
            if isinstance(value, str) and value:
                text = value
                break
    row.text = text.replace('\n', ' ')[:40]
    row.rules, row.states, row.sub_states = style_states(widget, app_rules)
    row.enabled = widget.isEnabled()
    row.path = path
    return row


FOMANTIC_PREFIX = 'fomantic_qt.'


def element_key(row):
    """The registry key of a widget: '<class>' or '<class>[role]' (the app's widget classes keep
    their own name; a plain Qt class is told apart by its semanticRole / variant)."""
    role = row.props.get('semanticRole')
    variant = row.props.get('semantic')
    if row.module.startswith(FOMANTIC_PREFIX):
        # #16 (Task A3): a fomantic-qt widget is reported with its own class, module-qualified
        # (`fomantic_qt.button.Button`): the registry can then say which one a row is
        return f'{row.module}.{row.cls}'
    if getattr(row, 'fomantic', ''):
        # #198: the app's adapter over a fomantic_qt class is reported as that class
        return row.fomantic
    key = row.cls
    # #16 (Task A2): the widgets that moved to ui/widgets keep their registry names
    if row.module.startswith(('whisperwriter.ui.widgets',)):
        key = f'widgets.{row.cls}'
    if role:
        key += f'[{role}]'
    elif variant:
        key += f'[{variant}]'
    return key


def widget_path(widget):
    names = []
    while widget is not None and len(names) < 6:
        names.append(widget.objectName() or type(widget).__name__)
        widget = widget.parentWidget()
    return '/'.join(reversed(names))


def walk(window, scene, app_rules, extra=()):
    """Every widget of `window` (itself included) plus `extra` top-levels (popups)."""
    from PySide6.QtWidgets import QWidget
    rows = []
    for top in (window, *extra):
        for widget in [top] + top.findChildren(QWidget):
            # the plumbing Qt creates inside scroll areas / combo boxes is part of its parent
            if widget.objectName().startswith('qt_') and widget.objectName() not in ('qt_scrollarea_viewport',):
                continue
            rows.append((describe(widget, scene, app_rules, widget_path(widget)), widget))
    return rows


def at_minimum_size(window):
    """Show `window` at its minimum size (the larger of minimumSize and minimumSizeHint)."""
    window.ensurePolished()
    hint = window.minimumSizeHint()
    minimum = window.minimumSize()
    width = max(hint.width(), minimum.width())
    height = max(hint.height(), minimum.height())
    if window.layout() is not None:
        window.layout().activate()
    if window.maximumWidth() == window.minimumWidth() and window.maximumHeight() == window.minimumHeight():
        pass                        # fixed-size window: it IS its minimum
    else:
        window.resize(width, height)
    window.show()


# -- the scenes ----------------------------------------------------------------------------------

def write_wav(path, frames=1600):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\x00\x00' * frames)


class Scenes:
    """Builds every scene once. `build()` yields (name, window, extra top-levels)."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='ww-gap-')
        self.keep = []

    def close(self):
        for widget in self.keep:
            widget.hide()
            widget.deleteLater()
        self.tmp.cleanup()

    def patches(self):
        from whisperwriter import sound_devices
        from whisperwriter.utils import ConfigManager
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        from whisperwriter.ui import correction_popup as cp
        # the popup reads the synthetic recordings folder and remembers its position under
        # APPDATA; both are put back when the walk ends (nothing leaks into a test run)
        env = {cp.RECORDINGS_DIR_ENV: os.path.join(self.tmp.name, 'rec'),
               'APPDATA': os.path.join(self.tmp.name, 'appdata')}
        return (mock.patch.object(ConfigManager, '_instance', cm),
                mock.patch.object(ConfigManager, 'reload_config', lambda: None),
                mock.patch.object(sound_devices, 'list_input_devices',
                                  return_value=(['Built-in Mic', 'USB Mic'], 'Built-in Mic')),
                mock.patch.dict(os.environ, env),
                mock.patch.object(cp, 'active_window_id', lambda: '0xGAP'))

    def recordings(self):
        rec = os.path.join(self.tmp.name, 'rec')
        os.makedirs(rec, exist_ok=True)
        names = [f'20261023-1015{i:02d}-123.wav' for i in range(6)]
        with open(os.path.join(rec, 'index.tsv'), 'w', encoding='utf-8') as f:
            for i, name in enumerate(names):
                f.write(f'{name}\t1.50\t測試句子編號{i} hello {i} \n')
        for name in names[3:]:
            write_wav(os.path.join(rec, name))
        script = os.path.join(rec, 'script.txt')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('一句測試用的句子\n')
        return rec, script

    def build(self):
        from whisperwriter.ui.widgets.number_input import NumberInput
        from whisperwriter.ui.widgets.chip_editor import ChipEditor
        from whisperwriter.ui.widgets.form import Field
        from whisperwriter.ui import correction_popup as cp
        from whisperwriter import update_ui
        from whisperwriter import updater
        from PySide6.QtWidgets import QMenu, QVBoxLayout, QWidget
        from whisperwriter.audio_player import AudioPlayer
        from whisperwriter.evalset import ui as eval_ui
        from whisperwriter.ui.app_window import AppWindow
        from whisperwriter.ui.rec_indicator import RecIndicator
        from whisperwriter.ui.updates_block import UpdatesBlock
        from whisperwriter.ui.widgets.tiny_progress import TinyProgress
        from whisperwriter.ui.widgets.choice_modal import ChoiceModal
        from whisperwriter.ui.widgets.modal import Modal

        rec, script = self.recordings()

        # -- the one window. Every tab's page is in the widget tree at once, so the window is
        # walked ONCE and each widget is attributed to the page that holds it.
        window = AppWindow()
        self.keep.append(window)
        window.setWindowTitle('WhisperNib')
        window.diagnostics_page.refresh()
        window.status_page.set_reloading(True)
        window.status_page.set_reloading(False)
        for variant, text in (('positive', 'a success'), ('info', 'a note'), ('warning', 'a warning')):
            window.updates_block._say(variant, text)     # the Message's three variants
        pages = [(window.tabs.tabText(i), window.tabs.widget(i)) for i in range(window.tabs.count())]
        yield 'main window', window, (), pages

        # -- the correction popup (frameless), with synthetic history
        player = AudioPlayer(stream_factory=lambda sr, ch, cb: mock.MagicMock())
        popup = cp.CorrectionPopup(player=player)
        popup.refresh()                 # reads the synthetic index.tsv
        self.keep.append(popup)
        yield 'correction popup', popup, (), ()

        # -- modals
        # the plain ones are fomantic-qt's Modal in a window of its own (no window to be in); a
        # modal is shown first and its window is the scene
        modal = Modal('標題', '內容')
        modal.add_action('取消', 'reject')
        modal.add_action('確定', 'accept', primary=True)
        modal.show_modal()
        self.keep.append(modal)
        yield 'modal / confirm', modal.window(), (), ()

        # the other shapes of the same family (#203): three actions, one action with a long
        # text, the several-questions modal, and the notice with a link
        from whisperwriter.i18n import translate
        from whisperwriter.ui import settings_window as sw
        three = Modal(translate('settings_window', sw.UNAPPLIED_TITLE),
                         translate('settings_window', sw.UNAPPLIED_QUESTION))
        three.add_action(translate('settings_window', 'Discard changes'), 'discard')
        three.add_action(translate('settings_window', 'Keep editing'), 'reject')
        three.add_action(translate('settings_window', 'Apply and close'), 'apply', primary=True)
        three.show_modal()
        self.keep.append(three)
        yield 'modal / unapplied changes', three.window(), (), ()

        told = Modal('匯入失敗', '無法讀取這個檔案。\n\n第 3 行：缺少「language」欄位，'
                        '請確認檔案是由 WhisperNib 匯出的設定。')
        told.add_action('確定', 'accept', primary=True)
        told.show_modal()
        self.keep.append(told)
        yield 'modal / message', told.window(), (), ()

        choice = ChoiceModal('設定需要你的選擇', '新版本改了兩個設定，請選擇舊設定要怎麼處理。')
        choice.add_choice('speed', '速度', '舊的設定要換成哪一個？',
                          [('fast', '快'), ('slow', '慢（建議）')], value='slow')
        choice.add_choice('punct', '標點', '要不要自動加標點？',
                          [('on', '要'), ('off', '不要')], value='on')
        choice.add_action('稍後決定', 'reject')
        choice.add_action('套用', 'accept', primary=True)
        choice.show_modal()
        self.keep.append(choice)
        yield 'modal / settings upgrade (choices)', choice.window(), (), ()

        from whisperwriter import models
        prompt = update_ui.new_model_modal(
            models.ModelRound('r9', 'whisper-turbo-zhtw r9', 'models-r9', 'https://example.invalid/card'))
        prompt.show_modal()
        self.keep.append(prompt)
        yield 'modal / update prompt (new model)', prompt.window(), (), ()

        # -- the Updates page with an update under way (#144)
        for name, show in (('updates page / question', lambda c: c.start_update()),
                           ('updates page / download', lambda c: c._enter(update_ui.DOWNLOADING)),
                           ('updates page / installing', lambda c: c._enter(update_ui.INSTALLING)),
                           ('updates page / download failed', lambda c: c._fail('connection reset'))):
            controller = update_ui.UpdateController(
                lambda *_a: None, lambda: None, upd=mock.Mock(installed='0.3.3'), updates_dir=self.tmp.name)
            controller.pending = updater.Update(
                '0.3.4', 'v0.3.4', 'https://example.invalid/v0.3.4', {'size': 109_800_000}, {})
            controller.progress = (49_500_000, 109_800_000)
            block = UpdatesBlock([('版本', '0.3.3')])
            block.setWindowTitle('updates page')
            block.set_controller(controller, '')
            show(controller)
            self.keep.append(block)
            yield name, block, (), ()

        # -- a modal over a window that is on screen: the dimmer behind it
        host = QWidget()
        host.setWindowTitle('host')
        host.resize(400, 300)
        host.show()
        over = Modal('標題', '內容', host)
        over.add_action('確定', 'accept', primary=True)
        over.show_modal()
        self.keep += [over, host]
        yield 'modal over a window (dimmer)', host, (), ()

        # -- the states a form control and a progress bar can be in
        states = QWidget()
        states.setWindowTitle('states')
        column = QVBoxLayout(states)
        normal = Field('Number', NumberInput(0, 10, 1, 5), 'a tooltip')
        errored = Field('Number (error)', NumberInput(0, 10, 1, 5), 'a tooltip')
        errored.set_error('out of range')
        off = Field('Number (disabled)', NumberInput(0, 10, 1, 5), 'a tooltip')
        off.set_enabled_with_reason(False, 'only with another setting')
        done = TinyProgress()
        done.set_percent(100)
        chips = ChipEditor()
        chips.set_text('alpha, beta')
        keycaps = ChipEditor(keycap=True)
        keycaps.set_text('alpha, beta')
        for widget in (normal, errored, off, done, chips, keycaps):
            column.addWidget(widget)
        self.keep.append(states)
        yield 'form field and progress states', states, (), ()

        # -- the eval tool's two windows
        listen = eval_ui.ListenWindow(rec)
        read = eval_ui.ReadWindow(rec, script)
        self.keep += [listen, read]
        yield 'eval tool / listen', listen, (), ()
        yield 'eval tool / read', read, (), ()

        # -- the recording badge
        badge = RecIndicator()
        self.keep.append(badge)
        yield 'recording badge', badge, (), ()

        # -- transient popups the walk would otherwise never see
        menu = QMenu()
        for text in ('設定', '修正', '結束'):
            menu.addAction(text)
        self.keep.append(menu)
        yield 'tray menu', menu, (), ()


def walk_everything():
    """[Row] of every scene, plus {scene: window class name}."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    from whisperwriter import i18n
    from whisperwriter.ui import theme
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    theme.apply_theme(app)
    app_rules = parse_rules(app.styleSheet())
    scenes = Scenes()
    rows, scene_names = [], []
    patches = scenes.patches()
    for p in patches:
        p.start()
    try:
        for name, window, extra, pages in scenes.build():
            at_minimum_size(window)
            app.processEvents()
            found = walk(window, name, app_rules, extra)
            for row, widget in found:
                for title, page in pages:
                    if page is widget or page.isAncestorOf(widget):
                        row.scene = f'{name} / {title}'
                        break
                else:
                    if pages:
                        row.scene = f'{name} / frame'
            rows += [row for row, _ in found]
            order = [f'{name} / {title}' for title, _page in pages] + ([f'{name} / frame'] if pages else [name])
            present = {row.scene for row, _ in found}
            scene_names += [n for n in order if n in present]
    finally:
        for p in patches:
            p.stop()
        scenes.close()
        theme.remove_theme_helpers(app)
        i18n.uninstall(app)
    return rows, scene_names


# -- the source scan -----------------------------------------------------------------------------

def fomantic_names(tree):
    """The names a module binds to fomantic_qt: `from fomantic_qt.button import Button as B`
    binds B, `import fomantic_qt.button as b` binds b, `import fomantic_qt` binds fomantic_qt."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module \
                and (node.module == 'fomantic_qt' or node.module.startswith(FOMANTIC_PREFIX)):
            names |= {a.asname or a.name for a in node.names}
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name == 'fomantic_qt' or a.name.startswith(FOMANTIC_PREFIX):
                    names.add(a.asname or a.name.split('.')[0])
    return names


def _root_name(func):
    """The leftmost name of a call target: `b.Button` -> 'b', `Button` -> 'Button'."""
    while isinstance(func, ast.Attribute):
        func = func.value
    return func.id if isinstance(func, ast.Name) else None


def enclosing_scopes(tree):
    """[(scope, call)] for every call in a module. The scope is the dotted chain of the classes and
    functions the call sits in (`ClassName.method`), '' at module level. Unlike a line number it
    does not move when an edit above the call adds or removes lines."""
    out = []

    def visit(node, scope):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, f'{scope}.{child.name}' if scope else child.name)
                continue
            if isinstance(child, ast.Call):
                out.append((scope, child))
            visit(child, scope)

    visit(tree, '')
    return out


def raw_widgets_in_source(package=PACKAGE):
    """[(file, scope, class)] of every QtWidgets widget class CALLED outside src/whisperwriter/ui/widgets/
    (a call is a creation; an isinstance check or an import is not). The scope names the class or
    function the call sits in (see enclosing_scopes), so the document does not depend on line numbers.

    A constructor of a fomantic_qt class is not a raw Qt widget even when its name is one Qt also
    has (#16, Task A3): calls through a name or module alias imported from fomantic_qt are skipped."""
    from PySide6 import QtWidgets
    from PySide6.QtWidgets import QWidget
    found = []
    for root, _dirs, files in os.walk(package):
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = os.path.join(root, name)
            rel = os.path.relpath(path, package).replace(os.sep, '/')
            if rel.startswith(('ui/widgets/',)):
                continue
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read())
            fomantic = fomantic_names(tree)
            for scope, node in enclosing_scopes(tree):
                fn = node.func
                if _root_name(fn) in fomantic:
                    continue
                cls_name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
                cls = getattr(QtWidgets, cls_name or '', None)
                if isinstance(cls, type) and issubclass(cls, QWidget):
                    found.append((rel, scope, cls_name))
    return sorted(found)


def _login_home():
    """The account's home from the password database, not $HOME: the parallel test runner gives
    every shard a throwaway $HOME, and the fomantic-qt checkout must still be found there."""
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError):
        return os.path.expanduser('~')


# A checkout of fomantic-qt: $FOMANTIC_QT_DIR, else ~/git/fomantic-qt of the login account (#43:
# no one's home directory in the source). Absent: the harness check is skipped
# (harness_problems returns []).
FOMANTIC_QT_DIR = os.path.expanduser(os.environ.get('FOMANTIC_QT_DIR')
                                     or os.path.join(_login_home(), 'git', 'fomantic-qt'))
COVERAGE = os.path.join(FOMANTIC_QT_DIR, 'coverage.yaml')
HARNESS_DIR = os.path.join(FOMANTIC_QT_DIR, 'harness', 'components')


def observed_states(rows, entry):
    """{state: bool} the stylesheet gives the widgets of `entry` (source 'qss' / 'qss-sub')."""
    states, sub = set(), set()
    for row in rows:
        states |= row.states
        sub |= {s.split(':', 1)[1] for s in row.sub_states}
    if entry.source == 'qss-sub':
        states |= sub
    return {'hover': 'hover' in states, 'focus': 'focus' in states,
            'disabled': 'disabled' in states, 'active': bool(states & {'pressed', 'checked'})}


def harness_problems(entries, coverage=COVERAGE, components=HARNESS_DIR):
    """Every `harness` row an element names exists in fomantic-qt's coverage.yaml with a
    component module, and is done or in-progress. [] when fomantic-qt is not on this machine."""
    if not os.path.isfile(coverage):
        return []
    import yaml
    with open(coverage, encoding='utf-8') as f:
        rows = yaml.safe_load(f)['components']
    problems = []
    for entry in entries:
        if not entry.harness:
            continue
        row = rows.get(entry.harness)
        if row is None:
            problems.append(f'{entry.name}: fomantic-qt has no coverage row {entry.harness!r}')
            continue
        if row.get('status') not in ('done', 'in-progress'):
            problems.append(f'{entry.name}: coverage row {entry.harness!r} is {row.get("status")!r}')
        if not os.path.isfile(os.path.join(components, entry.harness.replace('-', '_') + '.py')):
            problems.append(f'{entry.name}: no harness module for {entry.harness!r}')
    return problems


def problems(rows, entries=None):
    """Everything wrong with the registry against the walk, as sentences ([] = consistent)."""
    from semantic_gap_elements import CONTAINER, ELEMENTS, HARNESS
    entries = ELEMENTS if entries is None else entries
    out = []
    claimed = {}
    for entry in entries:
        for key in entry.keys:
            if key in claimed:
                out.append(f'{key} is claimed by {claimed[key].name!r} and {entry.name!r}')
            claimed[key] = entry
        if (entry.status == HARNESS) != bool(entry.harness):
            out.append(f'{entry.name}: status {entry.status} and harness row {entry.harness!r} disagree')
        if entry.status == HARNESS:
            # #16 (Task A3): `harness` means the widget IS a fomantic_qt class, named in the row
            if not any(key.startswith(FOMANTIC_PREFIX) for key in entry.keys):
                out.append(f'{entry.name}: status harness, but none of its keys names a '
                           f'fomantic_qt class ({list(entry.keys)})')
            out += [f'{entry.name}: status harness, but its key {key} is not a fomantic_qt class'
                    for key in entry.keys if not key.startswith(FOMANTIC_PREFIX)]
        if entry.was and not entry.fixed:
            out.append(f'{entry.name}: has `was` but no `fixed` text saying what changed')
        for state, before in (entry.was or {}).get('states', {}).items():
            if before == entry.states.get(state):
                out.append(f'{entry.name}: `was` says {state}={before} but it still is')
    walked = collections.defaultdict(list)
    for row in rows:
        walked[row.key()].append(row)
    for key in sorted(walked):
        if key not in claimed:
            out.append(f'walked widget {key} ({len(walked[key])}x, e.g. {walked[key][0].path}) '
                       f'is claimed by no element in tools/semantic_gap_elements.py')
    for entry in entries:
        if entry.source not in ('qss', 'qss-sub') or entry.status == CONTAINER:
            continue
        members = [r for key in entry.keys for r in walked.get(key, [])]
        if not members:
            out.append(f'{entry.name}: none of its keys {list(entry.keys)} was walked')
            continue
        seen = observed_states(members, entry)
        for state, present in seen.items():
            declared = entry.states.get(state)
            if state in entry.masked:
                continue        # explained in the entry: the render differs from the rules
            if declared == 'yes' and not present:
                out.append(f'{entry.name}: declared {state}=yes but no rule gives it')
            elif declared == 'no' and present:
                out.append(f'{entry.name}: declared {state}=no but the stylesheet now has it '
                           f'(update the registry and say what fixed it)')
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--walk', action='store_true', help='print the live walk, grouped by element')
    parser.add_argument('--doc', metavar='PATH', help='write the inventory document to PATH')
    parser.add_argument('--check', action='store_true',
                        help='exit 1 if the registry and the walk disagree')
    args = parser.parse_args(argv)
    rows, scenes = walk_everything()
    if args.check:
        from semantic_gap_elements import ELEMENTS
        found = problems(rows) + harness_problems(ELEMENTS)
        for line in found:
            print('PROBLEM:', line)
        print(f'{len(rows)} widgets walked, {len(found)} problems')
        return 1 if found else 0
    if args.walk:
        groups = collections.defaultdict(list)
        for row in rows:
            groups[row.key()].append(row)
        for key in sorted(groups):
            members = groups[key]
            states = sorted(set.union(*(set(r.states) for r in members)))
            print(f'{key:55s} x{len(members):<4d} {",".join(states) or "-"}  [{members[0].qt_base}]')
    if args.doc:
        import semantic_gap_doc
        with open(args.doc, 'w', encoding='utf-8') as f:
            f.write(semantic_gap_doc.render(rows, scenes, raw_widgets_in_source()))
        print(f'wrote {args.doc}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
