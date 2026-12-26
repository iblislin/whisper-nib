# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#444: a text that sends somebody to a page of the program names a page that the window has, as the
window shows it, in English and in zh-TW.

Read: every source text and translation of translations/whisperwriter_zh_TW.ts, every string of
src/whisperwriter/ that is not a docstring (a text may be untranslated), and the account service's
strings and catalogue, which send people into the program too. A way to a setting is written
"Settings › <page>" (「設定 › <頁>」), with the arrow of the guides.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_page_names
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest
import xml.etree.ElementTree as ElementTree

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import app_window, settings_window, status_page  # noqa: E402

PACKAGE = os.path.join(REPO, 'src', 'whisperwriter')
ACCOUNTS = os.path.join(REPO, 'server', 'accounts')
TS = os.path.join(REPO, 'translations', 'whisperwriter_zh_TW.ts')

# "Settings > X", and the same in Chinese. Not "<Settings>" of a Task Scheduler file.
EN_WAY = re.compile(r'(?<![<\w/])Settings\s*(>|›|→|»|->)\s*(.{0,40})', re.S)
ZH_WAY = re.compile(r'設定\s*(>|›|→|»|->)\s*(.{0,20})', re.S)
# "the X page", "the X tab" and 'the page "X"'
EN_PAGE = re.compile(r'\b[Tt]he ([\w-]+(?: (?:options|processing))?) (?:page|tab)\b')
EN_QUOTED_PAGE = re.compile(r'\b(?:page|tab) ["“]([^"”]+)["”]')
ZH_PAGE = re.compile(r'「([^「」]+)」(?:分頁|頁)')
# what may stand behind a title: 「模型下載」 is not the page 「模型」, "Model download" not "Model"
AFTER_A_TITLE = r'(?=$|\s*[」』（(）)›。，、；：:,.;\\\n]| and | is | or |")'
# words before "page" that are no name of a page of the program
NOT_PAGES = {'same', 'web', 'releases', 'sign-in'}


def python_strings(folder, label=''):
    """(where, text) of every string constant under `folder` that is not a docstring."""
    for root, _dirs, files in os.walk(folder):
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = os.path.join(root, name)
            with open(path, encoding='utf-8') as f:
                tree = ast.parse(f.read())
            docstrings = {id(node.value) for node in ast.walk(tree)
                          if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and id(node) not in docstrings):
                    yield f'{label}{os.path.relpath(path, REPO)}:{node.lineno}', node.value


def ts_messages():
    """(context, source, translation) of every message of the zh-TW catalogue."""
    for context in ElementTree.parse(TS).getroot().iter('context'):
        for message in context.iter('message'):
            translation = message.find('translation')
            yield (context.findtext('name'), message.findtext('source') or '',
                   ''.join(translation.itertext()) if translation is not None else '')


def po_texts():
    """(where, text) of every msgid and msgstr of the account service's catalogue."""
    path = os.path.join(ACCOUNTS, 'locale', 'zh_TW', 'LC_MESSAGES', 'accounts.po')
    text = None
    with open(path, encoding='utf-8') as f:
        for number, line in enumerate(f, 1):
            start = re.match(r'(msgid|msgstr)\S* "(.*)"$', line)
            if start:
                if text:
                    yield f'accounts.po:{first}', text
                text, first = start.group(2), number
            elif text is not None and line.startswith('"'):
                text += line.rstrip('\n')[1:-1]
            elif text is not None:
                yield f'accounts.po:{first}', text
                text = None
    if text:
        yield f'accounts.po:{first}', text


class PageNames(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        messages = list(ts_messages())
        cls.texts = [(f'ts source ({c})', source) for c, source, _ in messages]
        cls.texts += [(f'ts zh-TW ({c})', translation) for c, _, translation in messages]
        cls.texts += list(python_strings(PACKAGE))
        cls.texts += list(python_strings(ACCOUNTS, 'accounts '))
        cls.texts += list(po_texts())
        chinese = {(c, source): translation for c, source, translation in messages}
        # no translator is installed: the window's own functions give the English titles
        cls.settings = [settings_window.tab_title(c) for c in config_models.Config.model_fields]
        pages = [('status_page', status_page.TITLE)] + [
            ('app_window', title) for title in (
                app_window.CORRECTION_TAB, app_window.DICTIONARY_TAB, app_window.TRANSCRIPTS_TAB,
                app_window.DIAGNOSTICS_TAB, app_window.ABOUT_TAB)]
        cls.pages = [title for _, title in pages] + cls.settings
        cls.zh_settings = [chinese['config:tabs', title] for title in cls.settings]
        cls.zh_pages = [chinese[key] for key in pages] + cls.zh_settings

    def ways(self, pattern, titles):
        found, wrong = 0, []
        for where, text in self.texts:
            for arrow, rest in pattern.findall(text):
                found += 1
                # a title, then anything that does not go on with it as a Latin word would
                if arrow != '›' or not any(re.match(re.escape(t) + AFTER_A_TITLE, rest) for t in titles):
                    wrong.append(f'{where}: {arrow} {rest!r}')
        return found, wrong

    def names(self, patterns, titles):
        found, wrong = 0, []
        for where, text in self.texts:
            if 'accounts' in where:     # the account service names the pages of its own web site
                continue
            for pattern in patterns:
                for name in pattern.findall(text):
                    if name in NOT_PAGES:
                        continue
                    found += 1
                    if name.lower() not in (t.lower() for t in titles):
                        wrong.append(f'{where}: {name!r}')
        return found, wrong

    def check(self, result):
        found, wrong = result
        self.assertGreater(found, 3, 'control: the pattern finds the texts that name a page')
        self.assertEqual(wrong, [], '\n' + '\n'.join(wrong))

    def test_the_way_to_a_setting_in_english(self):
        self.check(self.ways(EN_WAY, self.settings))

    def test_the_way_to_a_setting_in_chinese(self):
        self.check(self.ways(ZH_WAY, self.zh_settings))

    def test_a_page_by_its_name_in_english(self):
        self.check(self.names((EN_PAGE, EN_QUOTED_PAGE), self.pages))

    def test_a_page_by_its_name_in_chinese(self):
        self.check(self.names((ZH_PAGE,), self.zh_pages))

    def test_the_correction_window_has_one_name(self):
        self.assertEqual([where for where, text in self.texts if '「更正」' in text], [])


if __name__ == '__main__':
    unittest.main()
