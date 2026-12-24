# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#247: every place that opens a recording goes through `whisperwriter.audio_clip`, or is in the
lists below with the reason. The scan reads the source (AST) of src/, tools/ and the Python
programs in bin/; a new reader, and an entry nothing needs any more, both fail here.

READS     files that decode a sound file (or its header) by themselves
NAMES     files that recognise a recording by a name ending in '.wav', so a FLAC is not seen there

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_clip_readers
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THE_READER = 'src/whisperwriter/audio_clip.py'

# module -> the calls that read a sound file. `wave.open` counts unless its mode is a literal 'w…'.
READ_CALLS = {
    'soundfile': {'read', 'info', 'SoundFile', 'blocks'},
    'wave': {'open'},
    'librosa': {'load'},
    'torchaudio': {'load', 'info'},
    'scipy.io.wavfile': {'read'},
    'av': {'open'},
    'faster_whisper': {'decode_audio'},
    'faster_whisper.audio': {'decode_audio'},
}

TRAINING = ('runs on the training computer, from a folder without the app package; reads WAV and FLAC '
            'with soundfile')
PUBLIC = 'reads a public corpus, never a recording'
STREAMING = 'a finished streaming experiment on public or 16 kHz test clips; not part of the app'

READS = {
    'src/whisperwriter/transcripts/session_audio.py':
        'decodes the FLAC that it has just written, in blocks, to compare every sample with the WAV '
        'before the WAV is removed',
    'tools/decontam_check.py': 'its first step runs on the training computer with the standard library '
                               'only; it asks audio_clip for a clip that is not 16 kHz',
    'tools/gpu-train/build_train_mix_r4.py': TRAINING + '; resamples other rates with librosa',
    'tools/gpu-train/build_train_mix_r31.py': TRAINING + '; resamples other rates with librosa',
    'tools/gpu-train/pcm16.py': TRAINING + '; the 16-bit samples of a file at its own rate, float files '
                                          'scaled, for build_train_mix_r6.py, package_dataset.py and '
                                          'fetch_ntuml_subset.py',
    'tools/gpu-train/build_joined_rows.py': TRAINING + '; resamples other rates with librosa',
    'tools/gpu-train/splice_rows.py': TRAINING + '; resamples other rates with librosa',
    'tools/gpu-train/train_lora_r32.py': TRAINING + '; mixes channels and resamples with librosa',
    'tools/gpu-train/noise_mix.py': TRAINING + '; only the noise pool, which is 16 kHz by design',
    'tools/gpu-train/cv_extra.py': PUBLIC,
    'tools/gpu-train/skill/whisper-personal-training/scripts/check_data.py':
        'standard library only, run by an agent before anything is installed; it reads the two headers '
        'itself, and test_kept_recordings.py compares them with libsndfile',
    'tools/nonspeech_set.py': PUBLIC + ': its own resampling is part of the published set\'s hashes '
                                       '(the recordings go through audio_clip)',
    'tools/r7_noise_pool.py': PUBLIC + ', with the resampling of tools/nonspeech_set.py',
    'tools/server-spike/gpu/prepare_clips.py': PUBLIC + ' (Common Voice); standard library only, and it '
                                                        'refuses anything but 16 kHz mono 16-bit',
    'tools/server_bench.py': 'standard library only, so it runs on any computer; it sends the files as '
                             'they are and needs their length',
    'tools/streaming-c/chunk_whisper.py': STREAMING,
    'tools/streaming-c/onnx/ortstream.py': STREAMING,
    'tools/streaming-c/onnx/whispercpp_server.py': STREAMING,
    'tools/streaming-c/r6bc_eval.py': STREAMING,
    'tools/streaming-d/eval_ctc.py': STREAMING,
    'tools/streaming-d/train_ctc.py': STREAMING,
    'tools/streaming-d/wcpp_server.py': STREAMING,
    'tools/streaming-d/wcpp_stream_ref.py': STREAMING,
}

NAMES = {
    'src/whisperwriter/transcription.py': 'the pruning: every WAV as before, and a FLAC only when its '
                                          'whole name is one of ours',
    'src/whisperwriter/evalset/ui.py': 'its own temporary files, which it writes as WAV',
    'tools/nonspeech_set.py': PUBLIC,
    'tools/r7_noise_pool.py': PUBLIC,
    'tools/server_bench.py': 'its --clips folder is documented as WAV files, made for the measurement',
}


def program_files():
    """The Python files of src/ and tools/ and the Python programs of bin/, relative to REPO."""
    for top in ('src', 'tools', 'bin'):
        for folder, dirs, names in os.walk(os.path.join(REPO, top)):
            dirs[:] = [d for d in dirs if d != '__pycache__']
            for name in names:
                path = os.path.join(folder, name)
                if not name.endswith('.py'):
                    if top != 'bin':
                        continue
                    with open(path, 'rb') as f:
                        if b'python' not in f.readline():
                            continue
                yield os.path.relpath(path, REPO).replace(os.sep, '/')


def is_test(path):
    return os.path.basename(path).startswith('test_') or path.endswith('_test.py')


def aliases(tree):
    """({local name: module}, {local name: (module, function)}) of the audio imports."""
    modules, functions = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.name in READ_CALLS:
                    modules[item.asname or item.name] = item.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for item in node.names:
                local = item.asname or item.name
                if f'{node.module}.{item.name}' in READ_CALLS:
                    modules[local] = f'{node.module}.{item.name}'
                elif item.name in READ_CALLS.get(node.module, ()):
                    functions[local] = (node.module, item.name)
    return modules, functions


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return '.'.join([node.id] + parts[::-1]) if isinstance(node, ast.Name) else ''


def writes(call):
    """`wave.open(path, 'wb')`: not a reader."""
    mode = call.args[1] if len(call.args) > 1 else next(
        (k.value for k in call.keywords if k.arg == 'mode'), None)
    return isinstance(mode, ast.Constant) and str(mode.value).startswith('w')


def reads_sound(source):
    tree = ast.parse(source)
    modules, functions = aliases(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in functions:
            return True
        if isinstance(node.func, ast.Attribute):
            module = modules.get(dotted(node.func.value))
            if module and node.func.attr in READ_CALLS[module] and not (
                    module == 'wave' and writes(node)):
                return True
    return False


def names_wav_only(source):
    """The file asks whether a name ends in '.wav', or lists '*.wav'."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == 'endswith' and node.args \
                and isinstance(node.args[0], ast.Constant) and node.args[0].value == '.wav':
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value.endswith('*.wav') and len(node.value) < 40:
            return True
    return False


def scan(check):
    found = set()
    for path in program_files():
        if is_test(path) or path == THE_READER:
            continue
        with open(os.path.join(REPO, path), encoding='utf-8') as f:
            if check(f.read()):
                found.add(path)
    return found


class EveryReaderIsKnown(unittest.TestCase):
    maxDiff = None

    def test_files_that_decode_sound_themselves(self):
        self.assertEqual(sorted(scan(reads_sound)), sorted(READS),
                         'read a recording with whisperwriter.audio_clip, or add the file with a reason')

    def test_files_that_take_a_wav_name_only(self):
        self.assertEqual(sorted(scan(names_wav_only)), sorted(NAMES),
                         'use whisperwriter.audio_clip.is_clip_name, or add the file with a reason')

    def test_every_entry_has_a_reason(self):
        for table in (READS, NAMES):
            for path, reason in table.items():
                self.assertGreater(len(reason), 20, path)


class TheScanSees(unittest.TestCase):
    """Positive and negative controls: an empty scan must not pass for a clean one."""

    def test_the_reader_itself(self):
        with open(os.path.join(REPO, THE_READER), encoding='utf-8') as f:
            self.assertTrue(reads_sound(f.read()))

    def test_every_way_to_read(self):
        for source in ('import soundfile as sf\nsf.read(p)', 'import soundfile\nsoundfile.info(p)',
                       'from soundfile import SoundFile\nSoundFile(p)', 'import wave\nwave.open(p)',
                       "import wave\nwave.open(p, 'rb')", 'import wave\nwave.open(p, mode=m)',
                       'def f():\n    import librosa\n    librosa.load(p)',
                       'from scipy.io import wavfile\nwavfile.read(p)',
                       'import scipy.io.wavfile\nscipy.io.wavfile.read(p)',
                       'from faster_whisper.audio import decode_audio as d\nd(p)'):
            self.assertTrue(reads_sound(source), source)

    def test_what_is_not_reading(self):
        for source in ("import wave\nwave.open(p, 'wb')", 'import soundfile as sf\nsf.write(p, x, 16000)',
                       'wave = make()\nwave.open(p)', 'import soundfile'):
            self.assertFalse(reads_sound(source), source)

    def test_names(self):
        self.assertTrue(names_wav_only("n.lower().endswith('.wav')"))
        self.assertTrue(names_wav_only("glob.glob(d + '/*.wav')"))
        self.assertFalse(names_wav_only("n.endswith(('.wav', '.flac'))"))


if __name__ == '__main__':
    unittest.main()
