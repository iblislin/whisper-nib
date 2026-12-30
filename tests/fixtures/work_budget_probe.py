# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_work_budget.py (#330): the real main window with invented data, and what
each interaction of a user makes it do, counted by tests/work_counter.py. Prints one JSON line:
{interaction: {'totals': {kind: count}, 'biggest': {kind: [[widget, count], ...]}}}.

    python tests/fixtures/work_budget_probe.py <repo> <few|many> [--fault NAME] [interaction ...]

`few` fills each list a little beyond what is in view, `many` to its cap. `--fault` puts one old fault
back (FAULTS), to show that its interaction finds it. No network, nothing of the user's.
"""
import argparse
import builtins
import contextlib
import functools
import json
import os
import shutil
import sys
import tempfile
import threading
from unittest import mock

parser = argparse.ArgumentParser()
parser.add_argument('repo')
parser.add_argument('rows', choices=('few', 'many'))
parser.add_argument('--fault')
parser.add_argument('only', nargs='*')
args = parser.parse_args()
repo, many = os.path.abspath(args.repo), args.rows == 'many'
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tools'), os.path.join(repo, 'tests')]
import tab_switch_probe as probe  # noqa: E402

root = tempfile.mkdtemp(prefix='work-budget-')
probe.shared.isolate_environment(root)
for name in [name for name in os.environ if name.startswith('LC_') and name != 'LC_ALL']:
    del os.environ[name]        # the 診斷 page has a row for each: 6 more on a computer that sets them
os.environ['QT_SCALE_FACTOR'] = '1.0'
os.environ['QT_QPA_PLATFORM'] = probe.shared.offscreen_platform(1.0, root)

import numpy  # noqa: E402
from fomantic_qt import form as fomantic_form, table as fomantic_table  # noqa: E402
from fomantic_qt.contrib import download  # noqa: E402
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QListWidget, QScrollArea  # noqa: E402

app = QApplication(sys.argv)
app.setCursorFlashTime(0)       # a blinking caret paints by the clock
import semantic_gap  # noqa: E402
from whispernib import app_paths, config_models, daily_stats, error_log, i18n, models  # noqa: E402
from whispernib import prompt_budget, token_table, transcription_timing, update_ui  # noqa: E402
from whispernib import whispercpp_tokens  # noqa: E402
from whispernib.ui import app_window, correction_panel, dictionary_page  # noqa: E402
from whispernib.ui import model_list, motion, rec_indicator  # noqa: E402
from whispernib.ui import recent_errors, settings_window, status_page, transcripts_view  # noqa: E402
from whispernib.ui import typing_preview  # noqa: E402
from whispernib.ui.theme import apply_theme  # noqa: E402
from whispernib.ui.widgets import fold_slide, leaving_rows, modal, vertical_tabs  # noqa: E402
from whispernib.ui.widgets import table as our_table  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
import whole_blur  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402

HISTORY = 5000 if many else 40
# (12 files in the queue are already more than the page shows and makes ahead, #456)
PAST, QUEUED = (100, 60) if many else (20, 12)
WORDS, WORD_ROWS = (2000, 100) if many else (40, 40)
ERRORS = 50 if many else 12


# -- the old faults, put back -----------------------------------------------------------------------

def fault_progress_refreshes():
    """0.3.6-rc.1 (66446015): each report of a download refreshed every row."""
    model_list.ModelList._only_progress = lambda self, key: False


def fault_page_shadow():
    """#328: each new height of the page blurred its whole shadow."""
    whole_blur.put_back()


def fault_fold_layouts():
    """#328: each frame of the fold laid out the table and the page round it."""
    step = fold_slide.FoldSlide._step

    def laid_out(self, value):
        step(self, value)
        self.table.relayout()
        our_table.grow_at_once(self.table)
    fold_slide.FoldSlide._step = laid_out


def fault_question_over_the_page():
    """#345: each frame of a question that opens or closes painted the whole page."""
    modal.Modal._over_picture = lambda self: None


def fault_breath():
    """#260: each step of the icon's breath painted the whole label."""
    rec_indicator.RecIndicator._breathe = lambda self, *_: self.update()


def fault_history_rows():
    """#320: a dictation made every row of the history again."""
    fill = correction_panel.CorrectionPanel._fill_list

    def all_new(self, specs, *_what_stays):
        self.list.clear()
        self._row_specs = []
        fill(self, specs)
    correction_panel.CorrectionPanel._fill_list = all_new


def fault_history_read_again():
    """#516: each visit of 「修正」 read every record and every label again, and made the list from them."""
    read = correction_panel._FILES._read

    def from_the_beginning(*asked):
        correction_panel._FILES._forget()
        return read(*asked)
    correction_panel._FILES._read = from_the_beginning


def fault_history_described_again():
    """#516: a dictation, and each visit, described every row of the list again."""
    correction_panel.CorrectionPanel._moved_on = lambda self, entries: None


def fault_typing_preview():
    """7c418bf2: each character of the typing preview laid the page out."""
    typing_preview.TypingPreview._reserve = lambda self: None


def fault_diagnostics_rebuilt():
    """#88: each visit of the 診斷 page built its tables again."""
    refresh = app_window.DiagnosticsPage.refresh

    def rebuild(self):
        self._shown = []
        refresh(self)
    app_window.DiagnosticsPage.refresh = rebuild


def fault_list_layout():
    """What #346 must not do (no fault of the past): the list is laid out in each frame of the row that
    leaves."""
    step = leaving_rows.LeavingRows._step

    def with_layout(self, at):
        self.parentWidget().parentWidget().doItemsLayout()
        step(self, at)
    leaving_rows.LeavingRows._step = with_layout


def fault_rows_look_again():
    """#337: each row of the model page looked for its files for its state, again for its size, and each time
    for the bundled model."""
    model_list.ModelList._once = lambda self, what, look: look()


def fault_tokenizer_package():
    """#381: the first dictation read the tokenizer with the package, which keeps Python's lock."""
    def refused(path):
        raise ValueError('not read by us')
    whispercpp_tokens.read_merges = refused
    token_table.shipped = lambda: None


def fault_scroll_bar_late():
    """#409: a settings page was laid out without its scroll bar and then again with it."""
    vertical_tabs.bar_from_the_start = lambda area, room: contextlib.nullcontext()


FAULTS = {name[len('fault_'):]: value for name, value in list(globals().items())
          if name.startswith('fault_')}
if args.fault:
    FAULTS[args.fault]()


# -- the window ------------------------------------------------------------------------------------

i18n.install('zh_TW', app, [os.path.join(repo, 'translations')])
apply_theme(app)
folder = os.path.join(root, 'models')
os.makedirs(folder)
scenes = semantic_gap.Scenes()
errors_path = os.path.join(root, 'errors.json')
os.makedirs(root, exist_ok=True)
with open(errors_path, 'w', encoding='utf-8') as handle:
    json.dump({'version': 1, 'entries': probe.synthetic_entries()[:ERRORS]}, handle)
for patcher in (*scenes.patches(),
                mock.patch.object(error_log, '_default', error_log.ErrorLog(errors_path)),
                mock.patch.object(models, 'model_dirs', lambda environ=None: [folder]),
                mock.patch.object(app_paths, 'install_dir',
                                  lambda *a, **k: os.path.join(root, 'install')),
                mock.patch.object(probe, 'place_history',
                                  functools.partial(probe.place_history, count=HISTORY)),
                mock.patch.object(probe, 'synthetic_transcripts', functools.partial(
                    probe.synthetic_transcripts, past=PAST, queued=QUEUED)),
                mock.patch.object(probe, 'synthetic_dictionary',
                                  functools.partial(probe.synthetic_dictionary, count=WORDS)),
                mock.patch.object(probe, 'DICTIONARY_ROWS', WORD_ROWS)):
    patcher.start()
os.chdir(repo)
in_use = os.path.join(folder, models.asset_by_key('r7.1-q8_0').file)
for key in ('r7.1-q8_0', 'r6-q8_0'):
    with open(os.path.join(folder, models.asset_by_key(key).file), 'wb') as handle:
        handle.truncate(874_000_000)
ConfigManager.set_config_value('whispercpp', 'model_options', 'local', 'backend')
ConfigManager.set_config_value(in_use, 'model_options', 'whispercpp', 'model_path')
ConfigManager.set_config_value(HISTORY, 'correction_popup', 'history_length')

clock = FrameClock(app)
clock.__enter__()
download._monotonic = lambda: clock.now_ms / 1000       # a download row limits its repaints by it
motion.motion_reduced = lambda: False      # else Linux asks the desktop, on a thread
# The sample beside the typing speed types by the real clock, 20 ms a character. When the first one came while 「錄音」 was
# still being laid out, the page was painted once more (443 paints, not 355): by chance, more often on a busy machine.
# `typing_preview_runs` takes its steps by hand.
typing_preview.TypingPreview._schedule = lambda self, ms: None
controller = update_ui.ModelController(
    lambda: (None, 'none'), lambda t, m: None, lambda p: None, models_dir=lambda: folder,
    digests=models.DigestCache(), release_cache=models.ResponseCache())
controller.held = lambda: {}
controller.can_download = lambda: True
controller.ensure_listing = controller.start_checks = lambda: None

window = probe.build_window(app, scenes)
window.set_model_controller(controller)
keep = probe.apply_full_data(app, window, scenes, root)
window.resize(1100, 900)
tabs = window.tabs
NAMES = [tabs.tabText(i) for i in range(tabs.count())]


def rest():
    """Until nothing moves and no worker owes an answer."""
    window.status_page.timer.stop()     # a slow machine would get more of its looks
    clock.run()
    stats, tokens = window.correction_page.label_stats, window.token_budget
    for _ in range(2):
        if tokens.timer.isActive():         # as below
            tokens.count_if_shown()
        if tokens.worker is not None:
            tokens.worker.join(30)
        if stats._timer.isActive():         # it waits for a pause in the changes
            stats._timer.stop()
            stats._submit()
        for owner in (stats, window.dictionary_page, window.status_page.heatmap):
            owner._executor.submit(int).result(30)
        clock.run()


def go(name):
    tabs.setCurrentIndex(NAMES.index(name))
    rest()


METHODS = {
    'refreshes': [
        (model_list.ModelList, 'refresh'), (app_window.DiagnosticsPage, 'refresh'),
        (recent_errors.RecentErrorsBlock, 'refresh'), (transcripts_view.TranscriptsView, 'refresh_lists'),
        (dictionary_page.DictionaryPage, '_show_words'), (correction_panel.CorrectionPanel, '_rebuild'),
        (status_page.StatusPage, 'refresh_facts'),
        (settings_window.SettingsWindow, 'refresh_conditions'),
        (settings_window.SettingsWindow, 'refresh_validation')],
    # a settings page: the settings whose value is checked, by the widget and by the models
    'values_checked': [(settings_window.Setting, 'validate'), (config_models, 'field_error')],
    # rows of lists that were built again
    'rows_made': [(correction_panel.CorrectionPanel, '_make_item'),
                  (fomantic_table.Table, 'set_rows', lambda table, rows, *a, **k: len(rows))],
    'table_layouts': [(fomantic_table, 'layout')],
    'list_layouts': [(QListWidget, 'doItemsLayout')],
    # what a field of a form is asked while its page is laid out
    'field_heights': [(fomantic_form.FormField, 'heightForWidth')],
    'blurred_px': [(numpy, 'apply_along_axis', lambda f, axis, a, *r, **k: a.size)],
    'file_calls': [(os, 'stat'), (os, 'listdir'), (os, 'scandir'), (builtins, 'open')],
    # long calls that keep Python's lock: on whatever thread, the window stands still
    'locked_reads': [(prompt_budget, '_from_package')],
    # the records, labels and segments behind 「修正」 that are read, and the rows of its list that are described;
    # on whatever thread, since the page waits for its reader
    'records_read': [(correction_panel, '_entry_of'), (correction_panel, '_label_of'),
                     (correction_panel, '_session_of'), (correction_panel._FILES, '_entry_of'),
                     (correction_panel._FILES, '_label_of'), (correction_panel._FILES, '_session_of'),
                     (correction_panel.CorrectionPanel, '_row_spec')],
}
ON_ANY_THREAD = ('locked_reads', 'records_read')
INTERACTIONS = {}


def interaction(function):
    INTERACTIONS[function.__name__] = function
    return function


def counted(act):
    rest()
    with WorkCounter(app, METHODS, ON_ANY_THREAD) as work:
        act()
        rest()
    return work


# #409: the first opening of each page (the window opened on 狀態), then the others can be counted on pages
# that exist: all of them visited once more
rest()
FIRST = {f'first {name}': counted(functools.partial(tabs.setCurrentIndex, NAMES.index(name)))
         for name in NAMES[1:]}
for name in NAMES:
    go(name)
assert window.findChild(typing_preview.TypingPreview).text() == '', 'the sample typed by itself: the counts hang on the clock'
dictionary = window.dictionary_page
probe.wait_until(app, lambda: dictionary.table.row_count() >= min(WORDS, WORD_ROWS))
history = window.correction_page.panel
rec_dir = correction_panel.recordings_dir()
assert history.list.count() == HISTORY, (history.list.count(), rec_dir)
for _name, _work in FIRST.items():
    INTERACTIONS[_name] = functools.partial(lambda work: work, _work)


def scroll_area_of(widget):
    while not isinstance(widget, QScrollArea):
        widget = widget.parentWidget()
    return widget


def page_of(widget):
    """Show the settings page that `widget` is on."""
    page = next(page for page in window.tab_pages.values() if page.isAncestorOf(widget))
    tabs.setCurrentIndex(tabs.indexOf(page))
    rest()


def models_page():
    window.show_model_settings()
    rest()
    panel = next(p for p in window.findChildren(model_list.ModelList)
                 if type(p) is model_list.ModelList)
    area = scroll_area_of(panel)
    if not panel.folded_open():
        panel.table.open_group(panel.fold_row, animate=False)
        rest()
    area.verticalScrollBar().setValue(panel.mapTo(area.widget(), QPoint(0, 0)).y())
    return panel, area


# -- the interactions ------------------------------------------------------------------------------

def revisit(name):
    def act():
        go('關於' if name != '關於' else '狀態')
        return counted(lambda: tabs.setCurrentIndex(NAMES.index(name)))
    return act


for _name in NAMES:
    INTERACTIONS[f'open {_name}'] = revisit(_name)


@interaction
def fold_older_rounds():
    panel, _area = models_page()
    return counted(lambda: panel.table.toggle_group(panel.fold_row))


@interaction
def ask_and_answer():
    models_page()
    question = modal.Modal('Delete it?', 'It cannot be brought back.', window)
    question.add_action('Delete', modal.ACCEPT, primary=True)

    def act():
        question.show_modal()
        rest()
        question.accept()
    work = counted(act)
    question.deleteLater()
    return work


@interaction
def unfold_an_error():
    go('診斷')
    window.diagnostics_page.errors.model.toggle(0)      # so that its text is there already
    window.diagnostics_page.errors.model.toggle(0)
    return counted(lambda: window.diagnostics_page.errors.toggle_details(0))


def scrolled(bar, step, times=10):
    def act():
        for _ in range(times):
            bar.setValue(bar.value() + step)
            clock.frame()
    bar.setValue(0)
    work = counted(act)
    assert bar.value() > 0, 'nothing scrolled'
    return work


@interaction
def scroll_model_page():
    _panel, area = models_page()
    return scrolled(area.verticalScrollBar(), 40)


@interaction
def scroll_history():
    go('修正')
    return scrolled(history.list.verticalScrollBar(), history.list.verticalScrollBar().singleStep())


@interaction
def scroll_dictionary():
    go('詞庫')
    return scrolled(scroll_area_of(dictionary.table).verticalScrollBar(), 20)


@interaction
def scroll_transcripts():
    go('逐字稿')
    return scrolled(scroll_area_of(window.transcripts_page.view.past_table).verticalScrollBar(), 20)


def typed(edit, text):
    def act():
        for character in text:
            QTest.keyClick(edit, character)
            clock.frame()
    edit.setFocus()
    before = edit.toPlainText()
    work = counted(act)
    assert edit.toPlainText() != before, 'nothing was typed'
    return work


@interaction
def type_a_correction():
    go('修正')

    def act():
        for character in 'abcdefghij':
            QTest.keyClick(history.edit, character)
            clock.frame()
        history.update_diff()       # its timer waits for a pause in the typing
    history.edit.setFocus()
    work = counted(act)
    assert 'abcdefghij' in history.edit.toPlainText()
    return work


@interaction
def type_in_a_setting():
    setting = window.settings['model_options.common.initial_prompt']
    page_of(setting.field)
    return typed(setting.widget, 'abcdefghij')


@interaction
def download_ticks():
    """Ten reports of one download, one second of it."""
    panel, _area = models_page()
    key = 'r7.1-f16'
    controller.download_key = key
    controller._progress[key] = (1, 1000)
    controller.queue._running = (controller, key)
    controller.stateChanged.emit()
    rest()
    limiter = panel.download_row(key)._timer
    assert probe.wait_until(app, lambda: not limiter.isActive())
    for _ in range(7):
        clock.frame()

    def act():
        for done in range(100, 110):
            controller.on_download_progress(key, done, 1000)
            # 112 ms: a report within 100 ms of the last waits for a timer of the row, a real one
            for _ in range(7):
                clock.frame()
    try:
        work = counted(act)
        assert round(panel.download_row(key).percent) == 11, panel.download_row(key).percent
    finally:
        controller.queue._running = controller.download_key = None
        controller.stateChanged.emit()
    return work


@interaction
def transcript_ticks():
    """Ten reports of the running file on the 逐字稿 page."""
    go('逐字稿')
    queue = keep[1]

    def act():
        for done in range(1, 11):
            queue.jobProgress.emit(queue.current, float(done), 60.0)
            clock.frame(100)
    return counted(act)


def dictated(page):
    def act():
        with open(os.path.join(rec_dir, 'index.tsv'), 'a', encoding='utf-8') as index:
            index.write(f'20261202-0000{dictated.number:02d}-000.wav\t1.50\t新的一句\n')
        dictated.number += 1
        history.state.dictated()    # what main.py does through the popup (CorrectionPopup.refresh)
    go(page)
    work = counted(act)
    return work


dictated.number = 0


@interaction
def dictation_ends_on_history():
    return dictated('修正')


@interaction
def dictation_ends_on_status():
    return dictated('狀態')


@interaction
def first_dictation_is_counted():
    """What the first dictation of a start counts on threads of its own: the speed and the day's counts,
    with each engine."""
    go('狀態')
    prompt_budget.forget_tokenizers()
    found = []

    def count():
        for options in ({'local': {'backend': 'whispercpp'}}, {'use_api': True}):
            transcription_timing.output_tokens('今天開會', options)
            found.append(daily_stats.count_text('今天開會', daily_stats.tokenizer_source()())['whisper_tokens'])

    def act():
        worker = threading.Thread(target=count)
        worker.start()
        worker.join(60)
    work = counted(act)
    assert len(found) == 2 and min(found) > 2, found
    return work


@interaction
def record_a_minute():
    """The REC label's own timer, one level every 33 ms, with the main window open behind it."""
    go('狀態')
    label = rec_indicator.RecIndicator(
        position_source=lambda: 'bottom', playful_source=lambda: False, opacity_source=lambda: 80,
        cursor_source=lambda: QPoint(-9, -9), clock=lambda: clock.now_ms / 1000,
        transcript_typing_source=lambda: 0)
    label.updateStatus('recording')
    label._level_timer.stop()       # the frames below are its ticks
    rest()

    def act():
        for n in range(1800):
            label.push_level((n % 9) / 12)
            label._repaint_levels()
            clock.frame(16)     # the icon breathes at 60 frames a second, between the levels too
            clock.frame(17)
    try:
        return counted(act)
    finally:
        label.hide()
        label.deleteLater()


@interaction
def typing_preview_runs():
    """Twenty characters of the sample beside the typing speed."""
    preview = window.findChild(typing_preview.TypingPreview)
    page_of(preview)
    preview._timer.stop()

    def act():
        for _ in range(20):
            preview.advance()
            preview._timer.stop()
            clock.frame()
    return counted(act)


def resized(show):
    def act():
        for step in range(1, 6):
            window.resize(1100 + 20 * step, 900 + 10 * step)
            clock.frame()
    show()
    try:
        return counted(act)
    finally:
        window.resize(1100, 900)


@interaction
def resize_model_page():
    return resized(models_page)


@interaction
def resize_history():
    return resized(lambda: go('修正'))


@interaction
def resize_transcripts():
    return resized(lambda: go('逐字稿'))


@interaction
def delete_an_entry():
    """One entry in the middle of what is in view; its row slides out and the gap closes (#346)."""
    go('修正')
    history.list.setCurrentRow(20)
    history.list.verticalScrollBar().setValue(16)
    history.ask_delete = lambda: True
    moved = []

    def act():
        assert history.delete_record(history._shown_wav)
        moved.append(history.leaving_rows.is_running())
    work = counted(act)
    assert moved == [True] and not history.leaving_rows.is_running()
    return work


result = {}
unknown = set(args.only) - set(INTERACTIONS)
if unknown:
    raise SystemExit(f'no such interaction: {sorted(unknown)}; there are {list(INTERACTIONS)}')
for name, run in INTERACTIONS.items():
    if args.only and name not in args.only:
        continue
    work = run()
    totals = work.totals()
    result[name] = {'totals': totals, 'biggest': {kind: work.biggest(kind) for kind in totals}}
print(json.dumps(result, ensure_ascii=False), flush=True)
shutil.rmtree(root, ignore_errors=True)
os._exit(0)     # the window is not torn down: the process ends here
