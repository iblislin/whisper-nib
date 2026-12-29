# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What comes from outside is taken as what it is: the answer of a server, a file from somebody else, a program on the
same port. Each part has its control.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_from_outside
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import json
import struct
import tempfile
import time
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

import test_config_transfer  # noqa: E402
import test_plain_server_key  # noqa: E402
from whispernib import bopomofo_export, bopomofo_taught, config_models, config_transfer, connection_file  # noqa: E402
from whispernib import input_simulation, own_server  # noqa: E402
from whispernib import transcription as tr  # noqa: E402
from whispernib.ui import settings_widgets  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv[:1])
RULES = ('post_processing', 'replacements')


class TheTextOfAServer(test_plain_server_key.Case):
    """API mode: a line end of the server is no line end of the person's."""

    def answer(self, text, raw_text=None, rules=()):
        response = types.SimpleNamespace(text=text)
        if raw_text is not None:
            response.raw_text = raw_text
        client = mock.MagicMock()
        client.audio.transcriptions.create.return_value = response
        ConfigManager = tr.ConfigManager
        ConfigManager._instance.config['model_options']['api']['base_url'] = test_plain_server_key.OPENAI
        ConfigManager._instance.config['post_processing']['replacements'] = list(rules)
        capabilities = {'post_processing'} if raw_text is not None else set()
        with mock.patch.object(tr, 'OpenAI', return_value=client), \
                mock.patch.object(tr.credentials, 'effective_key', return_value=('key', 'store')), \
                mock.patch.object(tr, '_extension_fields', return_value={} if raw_text is not None else None), \
                mock.patch.object(tr.server_details, 'details', return_value=None), \
                mock.patch.object(tr, '_not_taken', return_value=frozenset()), \
                mock.patch.object(tr, '_server_context', return_value=''), \
                mock.patch.object(tr, '_timed_api_request', return_value=response), \
                mock.patch.object(tr.server_version, 'capabilities', return_value=capabilities):
            return tr.transcribe_api(test_plain_server_key.AUDIO)

    def test_a_line_end_becomes_a_space_or_nothing_in_chinese(self):
        for text, wanted in ((' first segment\n second one', ' first segment second one'),
                             ('first\r\nsecond', 'first second'), ('今天很好\n我們出門', '今天很好我們出門'),
                             ('今天很好。\n我們出門', '今天很好。我們出門'), ('用 Qt\n寫程式', '用 Qt 寫程式'),
                             ('one\n\n\ntwo', 'one two'), ('a\u2028b\u2029c\x85d', 'a b c d'), ('end\n', 'end')):
            with self.subTest(text):
                self.assertEqual(self.answer(text), wanted)

    def test_control_characters_go(self):
        self.assertEqual(self.answer('a\x1b[201~b\x03c\x00d\te'), 'a[201~bcd e')

    def test_control_a_text_without_any_stays_as_it_is(self):
        for text in (' two  spaces ', '今天 很好', 'a\u3000b', '👩‍💻 ok'):
            self.assertEqual(self.answer(text), text)

    def test_what_the_server_post_processed(self):
        result = self.answer('one\ntwo\x1b', raw_text=' one\n two')
        self.assertIsInstance(result, tr.ServerProcessedText)
        self.assertEqual((str(result), result.raw_text), ('one two', ' one two'))

    def test_a_line_break_of_the_persons_own_rule_stays(self):
        """The rule is applied here then: a line break of the server is not taken for one of the rule."""
        rules = ['greeting=>Hello\nyou']
        result = self.answer('greeting\nrm', raw_text='anything', rules=rules)
        self.assertNotIsInstance(result, tr.ServerProcessedText, 'the server was not asked to apply them')
        self.assertEqual(tr.post_process_content(result), 'Hello\nyou rm')


class ARuleWithALineBreak(test_config_transfer.Case):
    BAD = ('好=>好\necho', 'a=>b\rc', 'a=>\x1b[201~', 'a\nb=>c', 'a=>b\u2028c', 'a=>b\tc')

    def test_the_settings_page_takes_no_new_one(self):
        for item in self.BAD:
            with self.subTest(item):
                wrong, right = item.split('=>')
                self.assertTrue(settings_widgets.validate_replacement((wrong, right, False)))
        self.assertIsNone(settings_widgets.validate_replacement(('a', 'b c', False)), 'control')

    def test_one_that_is_stored_stops_no_start_and_goes_on(self):
        self.assertIsNone(config_models.field_error(RULES, list(self.BAD)))
        self.assertEqual(tr.apply_replacements('好', ['好=>好\n嗎']), '好\n嗎')

    def test_an_import_leaves_it_out_and_takes_the_others(self):
        prepared = config_transfer.read_import(self.write('a.yaml', {
            'schema_version': config_models.SCHEMA_VERSION,
            'post_processing': {'replacements': ['one=>1', *self.BAD, 'two=>2']}}))
        self.assertEqual(prepared.values['post_processing']['replacements'], ['one=>1', 'two=>2'])


class ASettingsFile(test_config_transfer.Case):
    def file(self, text):
        path = self.path('x.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def test_what_cannot_be_read_is_said(self):
        for text in ('a: 2026-99-99', 'a: !!int "x"', '[' * 5000, 'a: ' + 'x' * config_transfer.MAX_BYTES):
            with self.subTest(text[:20]), self.assertRaises(config_transfer.ImportError_):
                config_transfer.read_import(self.file(text))

    def test_merges_that_double_at_each_level_end_soon(self):
        lines = ['l0: &l0 {a: 1}'] + [f'l{n}: &l{n} {{<<: [*l{n - 1}, *l{n - 1}]}}' for n in range(1, 40)]
        began = time.monotonic()
        with self.assertRaises(config_transfer.ImportError_):
            config_transfer.read_import(self.file('\n'.join(lines)))
        self.assertLess(time.monotonic() - began, 20)

    def test_control_an_ordinary_merge_is_read(self):
        config_transfer.read_import(self.file('base: &b {a: 1}\nmore: {<<: *b, c: 2}\n'))


class AConnectionFile(unittest.TestCase):
    def file(self, url):
        return json.dumps(dict(format=connection_file.FORMAT, version=connection_file.VERSION,
                               server_url=url, sign_in=False))

    def test_a_number_is_no_name_of_the_local_network(self):
        for host in ('134744072', '0x08080808', '0X8080808', '010.8.8.8', 'one\u3002example', 'one\uff0eexample',
                     'one\uff61example', '\uff11\uff13\uff14\uff17\uff14\uff14\uff10\uff17\uff12'):
            with self.subTest(host):
                self.assertFalse(connection_file.is_local_host(host))
        for host in ('nas', 'nas2', '2nas', 'x0x1', '192.168.0.1'):
            self.assertTrue(connection_file.is_local_host(host), host)

    def test_an_address_that_does_not_look_like_what_it_is(self):
        for url in ('https://one.example\\.two.example/v1', 'https://exa\u202emple.com/v1', 'https://a\u200b.example/v1',
                    'https://a.example/\x7f'):
            with self.subTest(url), self.assertRaises(connection_file.ConnectionFileError) as caught:
                connection_file.parse(self.file(url))
            self.assertEqual(caught.exception.kind, connection_file.BAD_URL)
        self.assertEqual(connection_file.parse(self.file('https://a.example/v1')).server_url, 'https://a.example/v1')

    def test_brackets_without_an_end_are_not_readable(self):
        with self.assertRaises(connection_file.ConnectionFileError) as caught:
            connection_file.parse('[' * 60_000)
        self.assertEqual(caught.exception.kind, connection_file.UNREADABLE)


class WhoseEndOfTheConnection(unittest.TestCase):
    def connection(self, local, remote):
        return types.SimpleNamespace(laddr=local, raddr=remote)

    def test_the_addresses_count_and_not_only_the_ports(self):
        ends = ('127.0.0.1', 8000), ('127.0.0.1', 41000)
        self.assertTrue(own_server._is_end(self.connection(*ends), ends))
        self.assertTrue(own_server._is_end(self.connection(
            ('::ffff:127.0.0.1', 8000), ('::ffff:127.0.0.1', 41000)), ends), 'a server that listens on IPv6 as well')
        self.assertFalse(own_server._is_end(self.connection(('127.0.0.1', 8000), ('127.0.0.2', 41000)), ends))
        self.assertFalse(own_server._is_end(self.connection(('127.0.0.2', 8000), ('127.0.0.1', 41000)), ends))
        self.assertFalse(own_server._is_end(self.connection(('127.0.0.1', 8000), ()), ends))


class AWordWithVeryManySounds(unittest.TestCase):
    def test_an_export(self):
        words = {}
        for n in range(bopomofo_export.MAX_SOUNDS):
            bopomofo_export._offer(words, '測試', f'a{n} b1')
        bopomofo_export._offer(words, '測試', 'a0 b1')      # one that is known is no new one
        with self.assertRaises(bopomofo_export.UnknownForm):
            bopomofo_export._offer(words, '測試', 'one more')

    def test_the_file_of_the_input_method(self):
        entry = (struct.pack('<H', 12) + bytes(10))
        many = [('測試', (f'a{n}', 'b1'), '') for n in range(bopomofo_taught.MAX_SOUNDS + 1)]

        def read(entries):
            size = bopomofo_taught.FIRST + 12 * len(entries)
            head = bopomofo_taught.HEAD.pack(bopomofo_taught.MAGIC, 0, bopomofo_taught.VERSION, bopomofo_taught.FIRST,
                                             size, size, len(entries), 0, 0)
            data = head.ljust(bopomofo_taught.FIRST, b'\0') + entry * len(entries)
            with mock.patch.object(bopomofo_taught, '_entry', side_effect=entries):
                return bopomofo_taught.read_words(data)
        self.assertEqual(len(read(many[:-1])[0]['測試']), bopomofo_taught.MAX_SOUNDS, 'control')
        with self.assertRaises(bopomofo_taught.UnknownForm):
            read(many)


class ATextForDotool(unittest.TestCase):
    def test_a_line_break_starts_no_command(self):
        sim = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
        sim.dotool_process = types.SimpleNamespace(stdin=io.StringIO())
        sim._type_with_dotool('first\nkey enter\r\nlast\x00', 0.001)
        self.assertEqual(sim.dotool_process.stdin.getvalue(), 'typedelay 1.0\ntype first key enter last\n')


if __name__ == '__main__':
    unittest.main()
