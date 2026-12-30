# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
No untranslated user-visible text in src/ (rc.4 wave F).

Two static scans of the source, each with an allow-list whose entries carry their reason and
fail when no longer needed (so the list cannot go stale):

- B1 setters: a string literal (or f-string, or a module constant bound to a plain literal)
  passed straight to a Qt text setter, a widget constructor that takes its text, a tray
  notification or a ui.widgets Modal / Message, without going through translate() /
  QT_TRANSLATE_NOOP();
- B2 Han literals: any string literal holding a Han character outside a translate() /
  QT_TRANSLATE_NOOP() call, a docstring, or a config model's Field(title=, description=)
  (those are marked for lupdate through src/whispernib/i18n_config_strings.py). The zh-TW wording lives in
  translations/whispernib_zh_TW.ts now, so a Han literal left in the code is almost always
  a string that was missed.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_i18n_coverage
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)

from whispernib import word_sources  # noqa: E402
from whispernib.config_upgrade import SHIPPED_INITIAL_PROMPTS  # noqa: E402

# the application package (#18): what is walked and what paths are relative to
PACKAGE = os.path.join(SRC, 'whispernib')

# Whole files left out of both scans.
SKIPPED_FILES = {
    # A Linux-only labelling tool for the user's own zh-TW evaluation set, started from
    # bin/whisper-evalset; it is not part of the app's windows and not in the MSI.
    'evalset/ui.py': 'the zh-TW eval-set labelling tool (bin/whisper-evalset), not the app',
    # Generated: QT_TRANSLATE_NOOP marks for the config models' titles and descriptions.
    'i18n_config_strings.py': 'generated lupdate marks (tools/update_translations.py)',
    # The playful Transcribing phrases (#70): one list per language, data and not translations.
    'ui/status_phrases.py': 'per-language phrase lists, picked by the interface language',
    # The numerals step (#5): the numerals, measure words and set words its rules look for.
    'numerals.py': 'the Chinese words the numerals_to_digits rules match, data not UI text',
    # The conversion for Taiwan (#303): the characters and words its rules look for.
    'taiwan_script.py': 'the characters the conversion for Taiwan matches, data not UI text',
}

# Calls whose text arguments reach the user.
SETTERS = {
    'setText', 'setToolTip', 'setWindowTitle', 'setPlaceholderText', 'setStatusTip',
    'setWhatsThis', 'setTabText', 'addTab', 'insertTab', 'showMessage', 'notify',
    'setHeaderLabels', 'add_action', 'set_header', 'setMessage', 'show_notice', 'show_error',
    'set_error', 'set_add_error', 'setLabelText', 'set_enabled_with_reason', 'setTitle',
}
CONSTRUCTORS = {
    'QLabel', 'QPushButton', 'Button', 'QAction', 'QToolButton', 'QCheckBox', 'QGroupBox', 'QRadioButton',
    'Modal', 'Message', 'Column', 'Toggle', '_label',
}
# Calls whose later positional arguments are not text: _label(text, role), add_action(text, role).
FIRST_ARG_ONLY = {'_label', 'add_action', 'Button'}
CLASSMETHODS = {('Modal', 'confirm'), ('Modal', 'message')}
TEXT_KEYWORDS = {'text', 'title', 'yes', 'no', 'ok', 'placeholder', 'header', 'label',
                 'add_label', 'add_tooltip', 'duplicate_message', 'browse_text', 'clear_text',
                 'caption'}
TRANSLATORS = {'translate', 'QT_TRANSLATE_NOOP', 'tr', 'QT_TR_NOOP'}

# (file, literal) -> reason: user-visible literals that are deliberately not translated.
ALLOWED_LITERALS = {
    ('main.py', 'WhisperNib'): 'the program name, a tray notification title',
    ('key_health.py', 'WhisperNib'): 'the program name, the title of the tray notices (#48 A6)',
    ('ui/app_window.py', 'WhisperNib'): 'the program name as the window title',
    ('ui/correction_popup.py', 'WhisperNib correction'):
        'window title matched verbatim by a window-manager rule (awesome rc.lua)',
    ('ui/settings_window.py', '逐字稿範例 Transcript sample 123'):
        'the font specimen beside 逐字稿框字型 (#93): one line in both interface languages, not a sentence',
}

# (file, literal) -> reason: Han literals that are data, not interface text.
ALLOWED_HAN = {
    **{('config_upgrade.py', text): 'a prompt text we once shipped, compared with a stored one (#315), data'
       for text in SHIPPED_INITIAL_PROMPTS},
    ('ui/settings_window.py', '逐字稿範例 Transcript sample 123'):
        'the font specimen beside 逐字稿框字型 (#93), the same in both interface languages',
    ('ui/typing_preview.py', '今天的 standup 改到下午三點'):
        'a dictation specimen the typing speed preview types (2026-12-14), not interface text',
    ('ui/typing_preview.py', '請把 PR 的連結貼到群組'):
        'a dictation specimen the typing speed preview types (2026-12-14), not interface text',
    ('ui/typing_preview.py', '這個 bug 明天再修'):
        'a dictation specimen the typing speed preview types (2026-12-14), not interface text',
    ('whisper_languages.py', '中文'): 'endonym: the language list names zh in Chinese',
    ('whisper_languages.py', '日本語'): 'endonym of ja',
    ('whisper_languages.py', '粵語'): 'endonym of yue',
    ('postprocess.py', '㐀-䶿一-鿿豈-﫿'):
        'a regex character class of Han ranges',
    ('selftest.py', '我们用软件通过网络发送这个文件的参数'): 'the OpenCC probe input (Simplified on purpose)',
    ('label_rules.py', '一二兩三四五六七八九十百千萬幾這那每某哪另0123456789'):
        'the characters after which 隻 is a measure word (label repair guard), data not UI text',
    ('word_cutting.py',
     '[一二兩三四五六七八九十百千萬幾這那每][個位名次種條張件台臺輛本隻頭份場段年天日月週歲點分秒元塊頁行篇句首則項組批'
     '層家間座棟把支枝顆粒片杯碗瓶盒箱包袋套雙對副部章節回遍趟倍人字步邊區筆樣]'):
        'a number or pronoun with its measure word, one word for a double click (#242), data',
    ('transcripts/subtitles.py', '[〇零一二兩三四五六七八九十百千萬億點]{2,}'):
        'a number written in Chinese, kept with its unit when a subtitle is cut (#492), data',
    ('transcripts/subtitles.py', '的了嗎呢吧'):
        'particles that no subtitle begins with (#492), data',
    ('label_rules.py', '隻'):'the measure-word spelling the keep-list repair looks for, data not UI text',
    ('early_notice.py', 'WhisperNib 正在啟動'):
        'the second launch\'s notification (#138) runs before Qt exists and cannot load a '
        'translator; tests/test_early_notice.py checks this copy against the .ts',
    ('early_notice.py', '電腦剛開機時可能要一分多鐘，好了會自動打開視窗。'):
        'same: the zh-TW copy of the notification text, checked against the .ts',
    ('word_sources.py', word_sources.ATTRIBUTION):
        'the words that the Open Government Data License asks for (#556), in the head of the data file',
    **{('word_sources.py', name): 'the name of an open data set (#556)' for _, name, _ in word_sources.DATA_SETS},
    ('evalset/metrics.py', '嗯呃欸誒喔哦噢唉啊'):'filler interjections the eval scorer strips (data)',
    ('evalset/metrics.py', '那個'): 'filler hedge word the eval scorer strips in a filler position (data)',
    ('evalset/metrics.py', '這個'): 'filler hedge word the eval scorer strips in a filler position (data)',
    ('evalset/metrics.py', '就是'): 'filler hedge word the eval scorer strips in a filler position (data)',
    ('evalset/metrics.py', '然後'): 'filler hedge word the eval scorer strips in a filler position (data)',
}

HAN = re.compile(r'[㐀-䶿一-鿿豈-﫿]')
WORD = re.compile(r'[A-Za-z㐀-鿿]')


def source_files():
    for root, _dirs, files in os.walk(PACKAGE):
        for name in files:
            if name.endswith('.py'):
                path = os.path.join(root, name)
                rel = os.path.relpath(path, PACKAGE).replace(os.sep, '/')
                if rel not in SKIPPED_FILES:
                    yield rel, path


def call_name(node):
    func = node.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def parse(path):
    with open(path, encoding='utf-8') as f:
        return ast.parse(f.read(), path)


def module_literals(tree):
    """{name: str} of module-level and class-level names bound to a plain string literal."""
    out = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) \
                and isinstance(node.value.value, str):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value.value
    return out


def literal_texts(node, constants):
    """The user-text literals an argument expression carries (not through a translator)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value] if WORD.search(node.value) else []
    if isinstance(node, ast.JoinedStr):
        return [''.join(v.value for v in node.values if isinstance(v, ast.Constant))] \
            if any(isinstance(v, ast.Constant) and WORD.search(v.value) for v in node.values) else []
    if isinstance(node, ast.Name) and node.id in constants and WORD.search(constants[node.id]):
        return [constants[node.id]]
    if isinstance(node, ast.BinOp):
        return literal_texts(node.left, constants) + literal_texts(node.right, constants)
    if isinstance(node, ast.IfExp):
        return literal_texts(node.body, constants) + literal_texts(node.orelse, constants)
    return []


def setter_findings():
    """[(file, line, literal)] of untranslated literals handed to a user-visible text sink."""
    found = []
    for rel, path in source_files():
        tree = parse(path)
        constants = module_literals(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = call_name(node)
            owner = node.func.value.id if isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) else None
            if name not in SETTERS and name not in CONSTRUCTORS and (owner, name) not in CLASSMETHODS:
                continue
            positional = node.args[:1] if name in FIRST_ARG_ONLY else node.args
            args = list(positional) + [k.value for k in node.keywords if k.arg in TEXT_KEYWORDS]
            for arg in args:
                for text in literal_texts(arg, constants):
                    found.append((rel, node.lineno, text))
    return found


def translated_spans(tree):
    """Line spans (start, end) of translate()/NOOP calls and of Field(title=, description=)."""
    spans = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = call_name(node)
            if name in TRANSLATORS:
                spans.add((node.lineno, node.end_lineno))
            if name == 'Field':
                for k in node.keywords:
                    if k.arg in ('title', 'description'):
                        spans.add((k.value.lineno, k.value.end_lineno))
    return spans


def docstring_ids(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                out.add(id(body[0].value))
    return out


def han_findings():
    """[(file, line, literal)] of Han string literals outside translators and docstrings."""
    found = []
    for rel, path in source_files():
        tree = parse(path)
        spans = translated_spans(tree)
        docs = docstring_ids(tree)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if id(node) in docs or not HAN.search(node.value):
                continue
            if any(start <= node.lineno and node.end_lineno <= end for start, end in spans):
                continue
            found.append((rel, node.lineno, node.value))
    return found


class B1SetterLiterals(unittest.TestCase):
    def test_control_the_scan_sees_a_known_setter_call(self):
        # control: a translated setter call the scan must reach (so a zero below is real)
        tree = parse(os.path.join(PACKAGE, 'ui', 'settings_window.py'))
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and call_name(n) == 'Button']
        self.assertGreaterEqual(len(calls), 3)

    def test_the_scan_flags_an_untranslated_literal(self):
        tree = ast.parse("w.setText('Hello')\nQLabel(f'n = {n}')\nm.setToolTip(translate('c', 'Ok'))")
        flagged = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and call_name(node) in SETTERS | CONSTRUCTORS:
                for arg in node.args:
                    flagged += literal_texts(arg, {})
        self.assertEqual(flagged, ['Hello', 'n = '])

    def test_no_untranslated_literal_reaches_a_text_setter(self):
        found = setter_findings()
        unexpected = [f for f in found if (f[0], f[2]) not in ALLOWED_LITERALS]
        self.assertEqual(unexpected, [], 'wrap these in translate() / QT_TRANSLATE_NOOP()')

    def test_every_allowed_literal_is_still_used(self):
        used = {(f[0], f[2]) for f in setter_findings()}
        self.assertEqual(set(ALLOWED_LITERALS) - used, set(), 'stale allow-list entries')


class B2HanLiterals(unittest.TestCase):
    def test_control_han_literals_are_found_at_all(self):
        # control: the allow-listed endonyms are found, so an empty result is a real one
        found = {(f[0], f[2]) for f in han_findings()}
        self.assertIn(('whisper_languages.py', '中文'), found)

    def test_no_han_literal_outside_the_translation(self):
        unexpected = [f for f in han_findings() if (f[0], f[2]) not in ALLOWED_HAN]
        self.assertEqual(unexpected, [],
                         'a zh-TW literal in the code: make it an English source text and put '
                         'the Chinese into translations/whispernib_zh_TW.ts')

    def test_every_allowed_han_literal_is_still_used(self):
        used = {(f[0], f[2]) for f in han_findings()}
        self.assertEqual(set(ALLOWED_HAN) - used, set(), 'stale allow-list entries')

    def test_skipped_files_exist(self):
        for rel in SKIPPED_FILES:
            self.assertTrue(os.path.isfile(os.path.join(PACKAGE, rel)), rel)


if __name__ == '__main__':
    unittest.main()
