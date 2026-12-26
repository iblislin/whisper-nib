#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#293: whole sets through list_weight.py, one arm beside the other. Three steps, for they need two images:

    python3 list_weight_round.py cut JOB.json                  the program's image, processor: where the engine hears speech
    python3 list_weight_round.py decode JOB.json --arms plain,bias1 [--files F,..] [--shard 0/4] [--limit N] [--device cuda]
    python3 list_weight_round.py finish JOB.json --arms ..     the program's image: the texts as the program would write them

JOB.json: {"model": folder of transformers, "vad": Silero model, "libwhisper": libwhisper.so, "words": a file of words,
"sets": {name: {"refs", "id": [fields], "sound_field"}}, "outputs": [{"file", "set", "list": null | {"field"} | {"tokens": N}}]}.
A reference row may have `start` and `end` (samples): the part of its sound that counts. Everything is written beside the job:
cut/SET.json, parts/ARM/FILE.K-N.jsonl (it goes on after a stop) and texts/ARM/FILE.jsonl with FILE.jsonl.meta.json, which
score_round.py reads with the arms as its models. Texts are private: mode 600, and only counts are printed.
"""
import argparse
import ctypes
import glob
import hashlib
import json
import os
import sys
import time
import types
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', '..', 'src')
sys.path[:0] = [HERE, SRC, os.path.join(HERE, '..')]
RATE, OVERLAP, SILENCE = 16000, 1600, 1600       # samples: 0.1 s of the next silence stay, 0.1 s of nothing between two parts


def read_rows(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 22):
            digest.update(block)
    return digest.hexdigest()


class Job:
    def __init__(self, path):
        with open(path, encoding='utf-8') as f:
            self.job = json.load(f)
        self.folder = os.path.dirname(os.path.abspath(path))
        self.outputs = {o['file']: o for o in self.job['outputs']}
        if len(self.outputs) != len(self.job['outputs']) or any(set(o) != {'file', 'set', 'list'} for o in self.job['outputs']):
            raise ValueError('an output needs `file`, `set` and `list`, and a file of its own')

    def at(self, path):
        return os.path.join(self.folder, path)

    def rows(self, name):
        return read_rows(self.at(self.job['sets'][name]['refs']))

    def key(self, name, row):
        return [row[f] for f in self.job['sets'][name]['id']]

    def sound(self, name, row):
        """The int16 samples as the program sends them: the part that counts, lifted to -1 dBFS."""
        with wave.open(self.at(row[self.job['sets'][name].get('sound_field', 'audio')]), 'rb') as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
                raise ValueError('a sound is not 16 kHz mono 16-bit')
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        return peak_normalise(x[row.get('start', 0):row.get('end', len(x))])


def peak_normalise(x):
    try:
        from whisperwriter import audio_gain
    except ImportError:                          # the training image has not the packages of the settings; one number is needed of them
        sys.modules['whisperwriter.config_models'] = types.SimpleNamespace(SAMPLE_RATE=RATE)
        from whisperwriter import audio_gain
    return audio_gain.peak_normalise(x)


def ranges(speech, n):
    """[from, to] in samples of the parts that whisper_vad() keeps, from its segments in hundredths of a second."""
    out = []
    for i, (a, b) in enumerate(speech):
        a, b = (min(int(x / 100 * RATE + 0.5), n - 1) for x in (a, b))
        if i < len(speech) - 1:
            b = min(b + OVERLAP, n - 1)
        if b > a:
            out.append([a, b])
    return out


def kept(x, parts):
    """The sound that is decoded: the parts with 0.1 s of nothing between them."""
    out = []
    for a, b in parts:
        out += [np.zeros(SILENCE, x.dtype)] * bool(out) + [x[a:b]]
    return np.concatenate(out) if out else x[:0]


class Vad:
    """The voice detection of the engine's own library, with the program's settings."""

    class Context(ctypes.Structure):
        _fields_ = [('n_threads', ctypes.c_int), ('use_gpu', ctypes.c_bool), ('gpu_device', ctypes.c_int)]

    class Settings(ctypes.Structure):
        _fields_ = [('threshold', ctypes.c_float), ('min_speech_duration_ms', ctypes.c_int), ('min_silence_duration_ms', ctypes.c_int),
                    ('max_speech_duration_s', ctypes.c_float), ('speech_pad_ms', ctypes.c_int), ('samples_overlap', ctypes.c_float)]

    def __init__(self, library, model):
        from whisperwriter import whispercpp_backend
        lib = self.lib = ctypes.CDLL(library)
        lib.whisper_vad_init_from_file_with_params.restype = ctypes.c_void_p
        lib.whisper_vad_init_from_file_with_params.argtypes = [ctypes.c_char_p, self.Context]
        lib.whisper_vad_default_params.restype = self.Settings
        lib.whisper_vad_segments_from_samples.restype = ctypes.c_void_p
        lib.whisper_vad_segments_from_samples.argtypes = [ctypes.c_void_p, self.Settings, ctypes.POINTER(ctypes.c_float), ctypes.c_int]
        lib.whisper_vad_segments_n_segments.argtypes = lib.whisper_vad_free_segments.argtypes = [ctypes.c_void_p]
        for name in ('t0', 't1'):
            f = getattr(lib, f'whisper_vad_segments_get_segment_{name}')
            f.restype, f.argtypes = ctypes.c_float, [ctypes.c_void_p, ctypes.c_int]
        self.quiet = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)(lambda *_: None)       # kept: the library calls it later
        lib.whisper_log_set(self.quiet, None)
        self.context = lib.whisper_vad_init_from_file_with_params(model.encode(), self.Context(1, False, 0))
        if not self.context:
            raise OSError('the voice detection could not be loaded')
        self.settings = lib.whisper_vad_default_params()
        for name, value in whispercpp_backend.VAD_FIELDS:
            field = name.removeprefix('vad_')
            setattr(self.settings, field, type(getattr(self.settings, field))(float(value)))

    def speech(self, x):
        samples = (x.astype(np.float32) / 32768).copy()
        got = self.lib.whisper_vad_segments_from_samples(self.context, self.settings, samples.ctypes.data_as(ctypes.POINTER(ctypes.c_float)), len(samples))
        if not got:
            raise OSError('the voice detection failed')
        at = [(self.lib.whisper_vad_segments_get_segment_t0(got, i), self.lib.whisper_vad_segments_get_segment_t1(got, i))
              for i in range(self.lib.whisper_vad_segments_n_segments(got))]
        self.lib.whisper_vad_free_segments(got)
        return ranges(at, len(x))


def cut(job, _args):
    vad = Vad(job.at(job.job['libwhisper']), job.at(job.job['vad']))
    os.makedirs(job.at('cut'), exist_ok=True)
    for name in dict.fromkeys(o['set'] for o in job.outputs.values()):
        path = job.at(f'cut/{name}.json')
        if os.path.exists(path):
            print(f'cut {name}: there already', flush=True)
            continue
        out, whole, silent = [], 0, 0
        for r in job.rows(name):
            x = job.sound(name, r)
            parts = vad.speech(x)
            out.append([job.key(name, r), parts])
            whole, silent = whole + (parts == [[0, len(x) - 1]]), silent + (not parts)
        with open(path + '.new', 'w', encoding='utf-8') as f:
            json.dump(out, f)
        os.replace(path + '.new', path)
        print(f'cut {name}: {len(out)} sounds, {whole} whole, {silent} without speech', flush=True)


def fit(tokenize, words, limit):
    """The first words that have at most `limit` tokens together, as decode_round.py takes them."""
    words = list(words)
    while words and len(tokenize(', '.join(words))) > limit:
        words.pop()
    return words


def about(job, spec, arm):
    """What the texts depend on, without the programs."""
    s = job.job['sets'][spec['set']]
    return {'output': {k: v for k, v in spec.items() if k != 'file'}, 'arm': arm, 'refs_sha256': sha256(job.at(s['refs'])),
            'cut_sha256': sha256(job.at(f'cut/{spec["set"]}.json')), 'model_sha256': sha256(os.path.join(job.at(job.job['model']), 'model.safetensors')),
            'program_sha256': sha256(os.path.join(HERE, 'list_weight.py'))}


def decode(job, args):
    from list_weight import Arm, Listener, Prompt
    k, n = map(int, args.shard.split('/'))
    ear = Listener.load(job.at(job.job['model']), args.device)
    tokenize = lambda text: ear.tokenizer(text, add_special_tokens=False).input_ids       # noqa: E731
    fixed = []
    if job.job.get('words'):
        with open(job.at(job.job['words']), encoding='utf-8') as f:
            fixed = [x.strip() for x in f if x.strip()]
    arms = {a: Arm.of(a) for a in args.arms.split(',')}
    for file in args.files.split(',') if args.files else job.outputs:
        spec = job.outputs[file]
        name, how = spec['set'], spec['list'] or {}
        rows = job.rows(name)
        with open(job.at(f'cut/{name}.json'), encoding='utf-8') as f:
            parts = json.load(f)
        if [p[0] for p in parts] != [job.key(name, r) for r in rows]:
            raise ValueError(f'{name}: the cut is of other sounds')
        words = fit(tokenize, fixed, how['tokens']) if 'tokens' in how else None
        mine = list(zip(rows, parts))[:args.limit or None][k::n]
        out, done = {}, {}
        for a in arms:
            path = job.at(f'parts/{a}/{file}.{k}-{n}.jsonl')
            os.makedirs(os.path.dirname(path), exist_ok=True)
            there = read_rows(path) if os.path.exists(path) else []
            head = about(job, spec, a)
            if there and there[0] != head:
                raise ValueError(f'{a} {file}: the unfinished file was made in another way; move it away')
            if [d['key'] for d in there[1:]] != [p[0] for _, p in mine[:len(there) - 1 if there else 0]]:
                raise ValueError(f'{a} {file}: the unfinished file has other rows')
            done[a], out[a] = max(0, len(there) - 1), open(path, 'a', encoding='utf-8')
            if not there:
                print(json.dumps(head, ensure_ascii=False), file=out[a], flush=True)
        began, asked = time.monotonic(), 0
        for i, (r, (key, where)) in enumerate(mine):
            todo = [a for a in arms if done[a] <= i]
            if not todo:
                continue
            x = kept(job.sound(name, r), where).astype(np.float32) / 32768
            heard = ear.hear(x) if len(x) else None
            listed = tokenize(', '.join(words if words is not None else r[how['field']])) if how else []
            for a in todo:
                got = ear.write(heard, Prompt(tuple(listed)), arms[a]) if heard else {'parts': [], 'windows': 0, 'fallback': 0}
                print(json.dumps({'key': key, 'raw': ''.join(ear.tokenizer.decode(p) for p in got['parts']), 'tokens': len(listed), **got}, ensure_ascii=False), file=out[a], flush=True)
                asked += 1
        for f in out.values():
            f.close()
        print(f'{file} {args.shard}: {len(mine)} clips, {asked} requests, {(time.monotonic() - began) / max(asked, 1):.2f} s each', flush=True)
    print(f'DECODED {args.shard}', flush=True)


def finish(job, args):
    """Joins the parts, and writes the texts after the program's own content steps."""
    import make_windows_default_config as shipped
    from whisperwriter import transcription
    from whisperwriter.utils import ConfigManager
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = shipped.deep_merge(cm.load_default_config(), shipped.build_config())
    ConfigManager._instance = cm
    known = {}                                   # the steps are slow, and the arms mostly write the same

    def cleaned(raw):
        if raw not in known:
            text = transcription.post_process_content(raw)
            known[raw] = '' if transcription.is_only_punctuation(text) else text
        return known[raw]
    bad = 0
    for arm in args.arms.split(','):
        for file in args.files.split(',') if args.files else job.outputs:
            spec, files = job.outputs[file], sorted(glob.glob(job.at(f'parts/{arm}/{file}.*-*.jsonl')))
            if not files:
                print(f'NOT THERE: {arm} {file}')
                bad += bool(args.files)
                continue
            read = [read_rows(p) for p in files]
            got = {json.dumps(d['key']): d for part in read for d in part[1:]}
            keys = [json.dumps(job.key(spec['set'], r)) for r in job.rows(spec['set'])]
            if any(part[0] != read[0][0] for part in read) or sum(len(p) - 1 for p in read) != len(got) or (set(got) != set(keys) and not args.limit):
                print(f'NOT WHOLE: {arm} {file}, {len(got)} of {len(keys)} clips')
                bad += 1
                continue
            out = job.at(f'texts/{arm}/{file}.jsonl')
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, 'w', encoding='utf-8') as f:
                for r, key in zip(job.rows(spec['set']), keys):
                    if key in got:
                        d = got[key]
                        text = cleaned(d['raw'])
                        fields = dict(zip(job.job['sets'][spec['set']]['id'], d['key']))
                        f.write(json.dumps({**fields, 'raw': d['raw'], 'text': text, 'tokens': d['tokens'], 'ids': d['parts'], 'windows': d['windows'], 'fallback': d['fallback']}, ensure_ascii=False) + '\n')
            with open(out + '.meta.json', 'w', encoding='utf-8') as f:
                json.dump({**read[0][0], 'clips': len(got)}, f, indent=1, ensure_ascii=False)
            print(f'{arm} {file}: {len(got)} clips, the engine would have tried again in {sum(d["fallback"] > 0 for d in got.values())}, more than one window in {sum(d["windows"] > 1 for d in got.values())}', flush=True)
    return bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('step', choices=('cut', 'decode', 'finish'))
    ap.add_argument('job')
    ap.add_argument('--arms', default='plain')
    ap.add_argument('--files', help='some of the outputs, with commas')
    ap.add_argument('--shard', default='0/1')
    ap.add_argument('--limit', type=int, default=0, help='the first N clips of each set, for a trial')
    ap.add_argument('--device', default='cuda')
    args = ap.parse_args(argv)
    os.umask(0o077)
    return {'cut': cut, 'decode': decode, 'finish': finish}[args.step](Job(args.job), args)


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
