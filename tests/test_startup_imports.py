# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#36: start-up does not import what only a later step needs.

`import whisperwriter.main` took about 1.6 s on 2026-12-10; the openai package alone was 0.6 s
(only API mode uses it) and sounddevice about 0.4 s (only a recording opens the microphone).
Both are now imported on first use. Each check runs in a fresh interpreter, so `sys.modules`
starts clean and nothing another test imported can hide a regression.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_startup_imports
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Modules that must not be in sys.modules after `import whisperwriter.main`.
LAZY = ('openai', 'sounddevice')


def run_python(code):
    env = dict(os.environ, QT_QPA_PLATFORM='offscreen',
               PYTHONPATH=os.path.join(REPO, 'src'))
    return subprocess.run([sys.executable, '-c', code], env=env, cwd=REPO,
                          capture_output=True, text=True, timeout=120)


class StartupImportsTest(unittest.TestCase):

    def test_importing_main_does_not_import_openai_or_sounddevice(self):
        code = ('import sys; import whisperwriter.main; '
                f'print(",".join(m for m in {LAZY!r} if m in sys.modules))')
        done = run_python(code)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), '', 'imported at start-up: ' + done.stdout)

    def test_the_control_main_imports_numpy(self):
        # the check above must be able to see an import at all: numpy is imported at start-up
        done = run_python('import sys; import whisperwriter.main; print("numpy" in sys.modules)')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), 'True')

    def test_the_microphone_name_imports_sounddevice_on_first_use(self):
        code = ('import sys; from whisperwriter import result_thread as rt; '
                'before = "sounddevice" in sys.modules; rt.sd.query_devices; '
                'print(before, "sounddevice" in sys.modules)')
        done = run_python(code)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), 'False True')

    def test_the_api_client_imports_openai_on_first_use(self):
        code = ('import sys; from whisperwriter import transcription as tr; '
                'before = "openai" in sys.modules; '
                'client = tr.OpenAI(api_key="x", base_url="http://127.0.0.1:9/v1"); '
                'import openai; '
                'print(before, isinstance(client, openai.OpenAI), '
                'tr._authentication_error() is openai.AuthenticationError)')
        done = run_python(code)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), 'False True True')


if __name__ == '__main__':
    unittest.main()
