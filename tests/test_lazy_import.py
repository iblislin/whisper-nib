# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
faster-whisper / CTranslate2 are optional: the MSI build ships without them.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_lazy_import

Each case runs in a fresh interpreter in which `import faster_whisper` and
`import ctranslate2` fail (sys.modules entries set to None), which is what the frozen
Windows bundle looks like; the live Linux venv does have both, so an in-process test
could not tell a lazy import from an eager one.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import textwrap
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PRELUDE = textwrap.dedent(f"""
    import sys
    sys.modules['faster_whisper'] = None
    sys.modules['ctranslate2'] = None
    sys.path.insert(0, {os.path.join(REPO, 'src')!r})
    from unittest import mock
    import yaml
    from whisperwriter.utils import ConfigManager
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    cm.config['misc']['print_to_terminal'] = False
    ConfigManager._instance = cm
    mo = cm.config['model_options']
    # rc.5 item 22: the model must exist (no model: no engine); any existing file will do
    mo['whispercpp'].update(server_path='/opt/whisper-server',
                            model_path={os.path.join(REPO, 'LICENSE')!r})
""")


def run(body):
    return subprocess.run([sys.executable, '-c', PRELUDE + textwrap.dedent(body)],
                          capture_output=True, text=True, timeout=120,
                          env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})


class LazyImport(unittest.TestCase):
    def test_control_faster_whisper_really_is_blocked(self):
        r = run("""
            try:
                import faster_whisper
            except ImportError:
                print('BLOCKED')
        """)
        self.assertIn('BLOCKED', r.stdout, r.stderr)

    def test_transcription_imports_without_faster_whisper(self):
        r = run("""
            from whisperwriter import transcription
            print('IMPORTED', 'faster_whisper' in dir(transcription))
        """)
        self.assertIn('IMPORTED False', r.stdout, r.stderr)

    def test_whispercpp_backend_needs_no_faster_whisper(self):
        r = run("""
            from whisperwriter import transcription, whispercpp_backend
            mo['local']['backend'] = 'whispercpp'
            with mock.patch.object(whispercpp_backend, 'WhisperCppBackend') as b:
                transcription.create_local_model()
            print('STARTED', b.call_count)
        """)
        self.assertIn('STARTED 1', r.stdout, r.stderr)

    def test_ctranslate2_backend_reports_the_missing_package(self):
        r = run("""
            from whisperwriter import transcription
            mo['local']['backend'] = 'ctranslate2'
            try:
                transcription.create_local_model()
            except ImportError as e:
                print('IMPORTERROR')
        """)
        self.assertIn('IMPORTERROR', r.stdout, r.stderr)


if __name__ == '__main__':
    unittest.main()
