# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#112: the server connection file (`whispernib-connection.json`, src/whisperwriter/connection_file.py,
docs/server-connection-file.md) and the skill script that writes it
(server/skill/whisper-server-setup/scripts/write-connection.sh).

What is pinned: a valid file parses to the URL and the sign-in flag; a wrong format, a version the
reader does not know, a bad or credential-bearing URL and plain http to a public host are refused
with a kind each; ANY key named like a credential (key, token, secret, password, any case, any
depth) refuses the whole file; unknown keys are ignored; http to this machine or a LAN host is
accepted with a warning. The script's output is read back by the same `parse` (the one schema
check), in every POSIX shell this host has, and the script refuses what would put a secret in.

Run: ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_connection_file
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_server_setup_skill import SKILL, posix_shells  # noqa: E402
from whisperwriter import connection_file  # noqa: E402
from whisperwriter.connection_file import ConnectionFileError, parse  # noqa: E402

SCRIPT = os.path.join(SKILL, 'scripts', 'write-connection.sh')


def good(**changes):
    data = {'format': 'whispernib-connection', 'version': 1,
            'server_url': 'https://whisper.example.com/v1', 'sign_in': True,
            'models': ['Systran/faster-whisper-tiny'], 'created': '2026-12-14T10:00:00Z'}
    data.update(changes)
    return json.dumps(data)


def refused(test, text):
    with test.assertRaises(ConnectionFileError) as raised:
        parse(text)
    return raised.exception


class ValidFiles(unittest.TestCase):
    def test_a_full_file_gives_the_url_the_sign_in_flag_and_the_models(self):
        connection = parse(good())
        self.assertEqual(connection.server_url, 'https://whisper.example.com/v1')
        self.assertIs(connection.sign_in, True)
        self.assertEqual(connection.models, ('Systran/faster-whisper-tiny',))
        self.assertEqual(connection.created, '2026-12-14T10:00:00Z')
        self.assertEqual(connection.warnings, ())

    def test_models_and_created_are_optional(self):
        data = json.loads(good())
        del data['models'], data['created']
        connection = parse(json.dumps(data))
        self.assertEqual((connection.models, connection.created), ((), ''))

    def test_sign_in_false_is_kept_false(self):
        self.assertIs(parse(good(sign_in=False)).sign_in, False)

    def test_unknown_keys_are_ignored(self):
        connection = parse(good(note='made by the skill', extra={'a': [1, 2]}, flavour='x'))
        self.assertEqual(connection.server_url, 'https://whisper.example.com/v1')

    def test_bytes_with_a_byte_order_mark_are_read(self):
        self.assertTrue(parse(('﻿' + good()).encode('utf-8')).sign_in)

    def test_the_url_is_stripped(self):
        self.assertEqual(parse(good(server_url='  https://h.example.com/v1 ')).server_url,
                         'https://h.example.com/v1')


class RefusedFiles(unittest.TestCase):
    def test_not_json_not_an_object_not_utf8_and_too_big(self):
        for text in ('{nope', '[1, 2]', '"text"', ''):
            self.assertEqual(refused(self, text).kind, connection_file.UNREADABLE, text)
        self.assertEqual(refused(self, b'\xff\xfe\x00{').kind, connection_file.UNREADABLE)
        big = good(models=['m' * 100] * 1000)
        self.assertEqual(refused(self, big.encode('utf-8')).kind, connection_file.UNREADABLE)

    def test_a_json_file_of_another_kind(self):
        self.assertEqual(refused(self, json.dumps({'server_url': 'https://h/v1'})).kind,
                         connection_file.NOT_OURS)
        self.assertEqual(refused(self, good(format='something-else')).kind, connection_file.NOT_OURS)

    def test_a_version_this_reader_does_not_know(self):
        for version in (2, 0, '1', 1.5, True, None):
            error = refused(self, good(version=version))
            self.assertEqual(error.kind, connection_file.VERSION_MISMATCH, version)
        self.assertEqual(refused(self, good(version=2)).detail, '2')

    def test_a_missing_version_is_a_version_error_too(self):
        data = json.loads(good())
        del data['version']
        self.assertEqual(refused(self, json.dumps(data)).kind, connection_file.VERSION_MISMATCH)

    def test_the_needed_fields(self):
        for name in ('server_url', 'sign_in'):
            data = json.loads(good())
            del data[name]
            error = refused(self, json.dumps(data))
            self.assertEqual((error.kind, error.detail), (connection_file.BAD_FIELD, name))
        self.assertEqual(refused(self, good(sign_in='yes')).detail, 'sign_in')
        self.assertEqual(refused(self, good(models='gpt')).detail, 'models')
        self.assertEqual(refused(self, good(models=['ok', 3])).detail, 'models')
        self.assertEqual(refused(self, good(created='yesterday')).detail, 'created')

    def test_bad_addresses(self):
        for url in ('ftp://h/v1', 'whisper.example.com/v1', 'https://', 'https://h /v1',
                    'https://h:99999/v1', 'file:///etc/passwd', 'javascript:alert(1)'):
            self.assertEqual(refused(self, good(server_url=url)).kind, connection_file.BAD_URL, url)
        self.assertEqual(refused(self, good(server_url='')).kind, connection_file.BAD_FIELD)
        self.assertEqual(refused(self, good(server_url=5)).kind, connection_file.BAD_FIELD)

    def test_an_address_with_a_user_name_or_password_is_refused(self):
        for url in ('https://alice:pw@whisper.example.com/v1', 'https://alice@whisper.example.com/v1'):
            self.assertEqual(refused(self, good(server_url=url)).kind, connection_file.URL_CREDENTIALS)

    def test_plain_http_to_a_public_host_is_refused(self):
        for url in ('http://whisper.example.com/v1', 'http://8.8.8.8/v1', 'http://[2606:4700::1111]/v1'):
            error = refused(self, good(server_url=url))
            self.assertEqual(error.kind, connection_file.INSECURE, url)
        self.assertEqual(refused(self, good(server_url='http://whisper.example.com/v1')).detail,
                         'whisper.example.com')


class Secrets(unittest.TestCase):
    """The deliberate break of #112: make `parse` accept a `token` key and these fail."""

    def test_a_token_key_refuses_the_whole_file(self):
        error = refused(self, good(token='abc'))
        self.assertEqual((error.kind, error.detail), (connection_file.SECRET, 'token'))

    def test_every_credential_word_in_any_case_and_inside_a_longer_name(self):
        for name in ('key', 'api_key', 'API_KEY', 'ApiKey', 'access_token', 'Token', 'secret',
                     'client_secret', 'password', 'Password', 'db_password_hash', 'keys'):
            error = refused(self, good(**{name: 'x'}))
            self.assertEqual((error.kind, error.detail), (connection_file.SECRET, name), name)

    def test_a_credential_key_nested_anywhere_is_found(self):
        for extra in ({'auth': {'bearer_token': 'x'}}, {'servers': [{'name': 'a', 'password': 'x'}]},
                      {'a': {'b': {'c': [{'secret': 1}]}}}):
            self.assertEqual(refused(self, good(**extra)).kind, connection_file.SECRET, extra)

    def test_the_value_of_a_secret_key_is_never_in_the_message(self):
        error = refused(self, good(api_key='sk-this-must-not-appear'))
        self.assertNotIn('sk-this-must-not-appear', str(error))
        self.assertNotIn('sk-this-must-not-appear', error.detail)

    def test_a_secret_is_refused_before_anything_else_is_judged(self):
        error = refused(self, good(token='x', server_url='nonsense'))
        self.assertEqual(error.kind, connection_file.SECRET)

    def test_the_rule_is_on_key_names_not_on_values(self):
        # a name that merely CONTAINS a credential word is refused too (the rule is a substring one)
        self.assertEqual(connection_file.find_secret_name({'monkey': 1}), 'monkey')
        # control: names of the format itself are clean, and a VALUE with the word in it is fine
        self.assertIsNone(connection_file.find_secret_name(json.loads(good())))
        parse(good(models=['key-model-name', 'token-model']))


class Hosts(unittest.TestCase):
    def test_http_is_accepted_with_a_warning_for_this_machine_and_the_lan(self):
        for url in ('http://localhost:18182/v1', 'http://127.0.0.1:18180/v1', 'http://[::1]:1/v1',
                    'http://192.168.1.20:8000/v1', 'http://10.1.2.3/v1', 'http://172.16.0.5/v1',
                    'http://whisper-box/v1', 'http://box.local/v1', 'http://box.lan:80/v1',
                    'http://169.254.1.1/v1'):
            connection = parse(good(server_url=url))
            self.assertEqual(connection.warnings, ('insecure_http',), url)
            self.assertEqual(connection.server_url, url)

    def test_https_has_no_warning_whatever_the_host(self):
        for url in ('https://localhost/v1', 'https://whisper.example.com/v1', 'https://10.0.0.1/v1'):
            self.assertEqual(parse(good(server_url=url)).warnings, (), url)

    def test_is_local_host(self):
        for host in ('localhost', 'LOCALHOST', 'a.localhost', '192.168.0.1', 'nas', 'x.home.arpa'):
            self.assertTrue(connection_file.is_local_host(host), host)
        for host in ('', None, 'example.com', '8.8.8.8', '2606:4700::1111', '172.32.0.1'):
            self.assertFalse(connection_file.is_local_host(host), host)


class ScriptOutput(unittest.TestCase):
    """The skill's script and the importer agree: whatever the script writes, `parse` accepts."""

    def run_script(self, shell, *args, out=None):
        with tempfile.TemporaryDirectory() as tmp:
            target = out or os.path.join(tmp, 'c.json')
            result = subprocess.run([*shell, SCRIPT, '--out', target, *args], capture_output=True,
                                    text=True, cwd=tmp, timeout=60)
            text = open(target, encoding='utf-8').read() if os.path.exists(target) else None
            return result, text, sorted(os.listdir(tmp))

    def shells(self):
        found = [('sh', [shutil.which('sh')])] if shutil.which('sh') else []
        found += posix_shells()
        self.assertTrue(found, 'no POSIX shell to run write-connection.sh with')
        return found

    def test_the_output_is_a_connection_file_the_importer_accepts(self):
        cases = [
            (('https://whisper.example.com/v1', 'sign-in'), True, ()),
            (('http://localhost:18182/v1', 'sign-in', 'Systran/faster-whisper-tiny', 'whisper-1'),
             True, ('Systran/faster-whisper-tiny', 'whisper-1')),
            (('http://127.0.0.1:18180/v1', 'no-sign-in'), False, ()),
        ]
        for label, shell in self.shells():
            for args, sign_in, models in cases:
                result, text, files = self.run_script(shell, *args)
                where = f'{label} {args}: {result.stderr}'
                self.assertEqual(result.returncode, 0, where)
                connection = parse(text)                    # the one schema check
                self.assertEqual(connection.server_url, args[0], where)
                self.assertIs(connection.sign_in, sign_in, where)
                self.assertEqual(connection.models, models, where)
                self.assertTrue(connection.created, where)
                self.assertIn('wrote ', result.stdout)
                self.assertEqual(files, ['c.json'], where)          # no .part left behind

    def test_the_output_is_exactly_the_documented_keys(self):
        _, shell = self.shells()[0]
        _, text, _ = self.run_script(shell, 'https://h.example.com/v1', 'sign-in', 'm')
        self.assertEqual(sorted(json.loads(text)),
                         ['created', 'format', 'models', 'server_url', 'sign_in', 'version'])
        self.assertFalse(connection_file.find_secret_name(json.loads(text)))

    def test_the_default_name_in_the_current_directory(self):
        _, shell = self.shells()[0]
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([*shell, SCRIPT, 'https://h.example.com/v1', 'no-sign-in'],
                                    capture_output=True, text=True, cwd=tmp, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(os.listdir(tmp), [connection_file.FILE_NAME])

    def test_the_script_refuses_what_would_put_a_secret_or_a_quote_in_the_file(self):
        _, shell = self.shells()[0]
        bad = [
            ('https://alice:pw@h.example.com/v1', 'sign-in'),
            ('https://h.example.com/v1?token=abc', 'sign-in'),
            ('https://h.example.com/v1#frag', 'sign-in'),
            ('https://h.example.com/"v1', 'sign-in'),
            ('h.example.com/v1', 'sign-in'),
            ('https://h.example.com/v1', 'maybe'),
            ('https://h.example.com/v1', 'sign-in', 'bad"model'),
            ('https://h.example.com/v1', 'sign-in', 'two words'),
            ('https://h.example.com/v1',),
        ]
        for args in bad:
            result, text, files = self.run_script(shell, *args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIsNone(text, args)
            self.assertEqual(files, [], args)

    def test_it_is_posix_sh_and_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        with open(SCRIPT, encoding='utf-8') as f:
            first = f.readline().strip()
        self.assertEqual(first, '#!/bin/sh')


class Documented(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
            return f.read()

    def test_the_skill_tells_the_agent_to_write_it_and_never_to_put_a_secret_in_it(self):
        text = self.read('server', 'skill', 'whisper-server-setup', 'SKILL.md')
        for needed in ('scripts/write-connection.sh', connection_file.FILE_NAME, 'never holds a key',
                       'Import connection'):
            self.assertIn(needed, text)
        for word in connection_file.SECRET_WORDS:
            self.assertIn(word, text)           # the words the app refuses are named to the agent

    def test_the_format_page_names_every_rule_and_the_script(self):
        text = self.read('docs', 'server-connection-file.md')
        for needed in (connection_file.FORMAT, connection_file.FILE_NAME, 'write-connection.sh',
                       'server_url', 'sign_in', 'CLAUDE_CONFIG_DIR', *connection_file.SECRET_WORDS):
            self.assertIn(needed, text)

    def test_the_documented_example_is_a_file_the_importer_accepts(self):
        text = self.read('docs', 'server-connection-file.md')
        start = text.index('```json') + len('```json')
        example = text[start:text.index('```', start)]
        self.assertEqual(parse(example).server_url, 'https://whisper.example.com/v1')

    def test_the_skills_example_is_a_file_the_importer_accepts(self):
        text = self.read('server', 'skill', 'whisper-server-setup', 'SKILL.md')
        start = text.index('```json') + len('```json')
        example = text[start:text.index('```', start)]
        self.assertTrue(parse(example).sign_in)


if __name__ == '__main__':
    unittest.main()
