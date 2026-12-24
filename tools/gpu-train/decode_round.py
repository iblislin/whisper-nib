#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The texts of a training round for score_round.py (#288, #293): every set, every model, one job file for both programs.

    python3 decode_round.py JOB.json --engine server|greedy [--models r8.1,r8] [--limit N]

launch_decode.sh runs both engines under the lock of the GPU; each needs an image of its own. The part of the job that is
read here (README.md, "Decoding a round"):

  "decode": {"server": "/w/bin/whisper-server", "vad": "/w/ggml-silero-v6.2.0.bin", "words": "terms.txt",
             "models": {"r8": {"ggml": "r8-q8_0.bin", "hf": "models/r8/merged-hf"}},
             "outputs": [{"file": "names-list", "set": "names", "engine": "server", "list": {"field": "listed"}}]}

Engine "server" is the program itself: its default settings, its transcribe_local, a real whisper-server. "greedy" is
the program's greedy decoder in PyTorch, as in short_window_eval.py. What an output may ask of the server:

  list      {"field": F}: the words in that field of the row; {"tokens": N}: the first of `words` that fit in N tokens
  before    {"field": F}: that text before; {"own": N, "within": G}: the last N characters that this model wrote in this
            output for the rows before it with the same G
  window    [margin, least] seconds: the encoder window is the clip and the margin, at least so long; else 30 s
  segments  true: with the times, as for a transcript           gain  false: without the program's lift to -1 dBFS

Each model has a process of its own, all at the same time. A file appears under its name when it is whole, with FILE.meta.json
beside it: the settings and the SHA-256 of the model. A run that was stopped goes on where it was; a whole file
is left alone; a file that was made with other settings or another model stops the run. Texts are private: mode 600, and
nothing but counts is printed.
"""
import argparse
import glob
import hashlib
import json
import os
import subprocess
import sys
import time
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, '..', '..')
sys.path[:0] = [HERE, os.path.join(REPO, 'src'), os.path.join(REPO, 'tools')]
import private_file  # noqa: E402

RATE, FRAMES_PER_S, FULL = 16000, 50, 1500
KNOWN = {'file', 'set', 'engine', 'list', 'before', 'window', 'segments', 'gain'}


class Wrong(ValueError):
    pass


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        while block := f.read(1 << 22):
            digest.update(block)
    return digest.hexdigest()


def read_wav(path):
    with wave.open(path, 'rb') as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
            raise Wrong('a sound is not 16 kHz mono 16-bit')
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)


def frames(samples, window):
    """The encoder window for a clip, 0 for the full one. It is never shorter than the sound."""
    if not window:
        return 0
    margin, least = window
    n = max(-(-int(samples + margin * RATE) * FRAMES_PER_S // RATE), int(least * FRAMES_PER_S))
    return n if n < FULL else 0


def tail(texts, n):
    """The last n characters of the texts, joined."""
    out = ''
    for t in reversed(texts):
        out = t + (' ' if out and t and out[0].isascii() and out[0].isalnum() and t[-1].isascii() else '') + out
        if len(out) >= n:
            break
    return out[-n:]


class Job:
    def __init__(self, path):
        with open(path, encoding='utf-8') as f:
            self.job = json.load(f)
        self.folder = os.path.dirname(os.path.abspath(path))
        self.decode = self.job['decode']
        names = [o['file'] for o in self.decode['outputs']]
        if len(set(names)) != len(names):
            raise Wrong('two outputs have the same file')
        for o in self.decode['outputs']:
            if set(o) - KNOWN or o.get('engine') not in ('server', 'greedy'):
                raise Wrong(f'{o["file"]}: a field or engine that is not known')
            if o['engine'] == 'greedy' and set(o) - {'file', 'set', 'engine'}:
                raise Wrong(f'{o["file"]}: the greedy engine takes no list, text, window or times')

    def at(self, path):
        return os.path.join(self.folder, path)

    def out(self, model, file):
        return self.at(self.job['texts'].format(model=model, file=file))

    def rows(self, name):
        s = self.job['sets'][name]
        with open(self.at(s['refs']), encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    def sound(self, name, row):
        s = self.job['sets'][name]
        return self.at(os.path.join(s.get('root', ''), row[s.get('sound_field', 'audio')]))


class Server:
    """The program with its default settings and one running whisper-server."""

    def __init__(self, job, model_file):
        import make_windows_default_config as shipped
        from whisperwriter import decode_log, transcription, whispercpp_backend, whispercpp_tokens
        from whisperwriter.utils import ConfigManager
        self.t, self.log, self.tokens = transcription, decode_log, whispercpp_tokens
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = shipped.deep_merge(cm.load_default_config(), shipped.build_config())
        cm.config['misc'].update(print_to_terminal=False, whisper_stream_preview=False)
        self.config, self.options = cm.config, cm.config['model_options']
        self.options['common'].update(language='zh', hotwords=[])
        self.options['whispercpp'].update(server_path=job.at(job.decode['server']), model_path=model_file, vad_model_path=job.at(job.decode['vad']), device='gpu')
        ConfigManager._instance = cm
        self.window = 0
        usual = whispercpp_backend.build_request_fields

        def fields(*args, **kwargs):
            made = usual(*args, **kwargs)
            return made + [('audio_ctx', str(self.window))] if self.window else made
        whispercpp_backend.build_request_fields = fields
        self.backend = whispercpp_backend.WhisperCppBackend(transcription.whispercpp_options(), log=lambda _line: None, log_dir=False)
        if self.backend.vendor == 'cpu':
            raise Wrong('the server computes on the processor')
        self.bpe = self.backend.prompt_bpe
        if self.bpe == bool(job.decode.get('old_tokens')):
            raise Wrong('the server cuts a prompt in another way than the job says (`old_tokens`, patch 0016 of whisper.cpp)')
        self.vocabulary = whispercpp_tokens.vocabulary_for(model_file)

    def fit(self, words, limit):
        words = list(words)
        while words and self.tokens.count_tokens(self.vocabulary, ', '.join(words), self.bpe) > limit:
            words.pop()
        return words

    def ask(self, audio, words, before, spec):
        self.options['common']['hotwords'] = list(words)
        self.config['recording_options']['normalise_audio'] = spec.get('gain', True)
        self.window = frames(len(audio), spec.get('window'))
        self.log.take_note()
        out = {}
        if spec.get('segments'):
            self.t._adopt_whispercpp_options(self.backend, self.options, before or None)
            out['segments'] = [[round(a, 3), round(b, 3), t] for a, b, t in self.backend.transcribe_segments(self.t.levelled(audio), RATE)]
            raw = ''.join(t for *_, t in out['segments'])
        else:
            raw = self.t.transcribe_local(audio, self.backend, context=before or None)
        sent = self.log.take_note()['_context_sent']
        text = self.t.post_process_content(raw)
        if self.t.is_only_punctuation(text):
            text = ''
        prompt = self.backend.opts['hotwords']
        if self.backend.restarts:
            raise Wrong('the server was restarted: this is not one run')
        return {**out, 'raw': raw, 'text': text, 'window': self.window, 'sent': len(sent), 'tokens': self.tokens.count_tokens(self.vocabulary, prompt, self.bpe) if prompt else 0}

    def close(self):
        self.backend.close()


class Greedy:
    def __init__(self, folder):
        import short_window_eval
        self.tool = short_window_eval
        self.m, self.wse = short_window_eval.load(argparse.Namespace(base=folder, device='cuda'))

    def ask(self, audio, _words, _before, _spec):
        got = self.tool.decode_clip(self.m, self.wse, (audio / 32768.0).astype(np.float32), None)
        return {'raw': got['text'], 'text': got['text'], 'loops': got['loops']}

    def close(self):
        pass


def settings(job, spec, model_sha, words):
    """What the texts depend on. Not in it: the programs of this repository; their commit belongs into the record of the round."""
    s = job.job['sets'][spec['set']]
    about = {'output': {k: v for k, v in spec.items() if k != 'file'}, 'set': {k: v for k, v in s.items() if k in ('id', 'root', 'sound_field')},
             'refs_sha256': sha256(job.at(s['refs'])), 'model_sha256': model_sha}
    if spec['engine'] == 'server':
        about.update(server_sha256=sha256(job.at(job.decode['server'])), vad_sha256=sha256(job.at(job.decode['vad'])))
        # a server with shared libraries is mostly what lies beside it
        libs = sorted(glob.glob(os.path.join(os.path.dirname(job.at(job.decode['server'])), 'lib*.so')))
        if any('whisper' in os.path.basename(p) for p in libs):
            about['server_libs_sha256'] = {os.path.basename(p): sha256(p) for p in libs}
        if 'tokens' in spec.get('list', {}):
            about['words_sha256'] = hashlib.sha256('\n'.join(words).encode()).hexdigest()
    return about


def whole_lines(path):
    """The rows of an unfinished file. A last line that was cut by the stop is taken off the file."""
    if not os.path.lexists(path):
        return []
    private_file.append(path).close()          # refuses a link before anything is cut off
    with open(path, 'rb+') as f:
        data = f.read()
        good = data[:data.rfind(b'\n') + 1]
        f.truncate(len(good))
    return [json.loads(line) for line in good.decode('utf-8').splitlines()]


def decode(job, spec, model, engine, about, words, limit):
    final = job.out(model, spec['file'])
    os.makedirs(os.path.dirname(final), exist_ok=True)
    part = f'{final}.part-{hashlib.sha256(json.dumps(about, sort_keys=True).encode()).hexdigest()[:12]}'
    rows, ids = job.rows(spec['set']), job.job['sets'][spec['set']]['id']
    rows = rows[:limit] if limit else rows
    done, listed, before = whole_lines(part), spec.get('list', {}), spec.get('before', {})
    if len(done) > len(rows) or any(d[k] != r[k] for d, r in zip(done, rows) for k in ids):
        raise Wrong(f'{spec["file"]}: the unfinished file has other rows')
    wrote = {}
    for r, d in zip(rows, done):
        if d['text'] and 'own' in before:
            wrote.setdefault(r[before['within']], []).append(d['text'])
    fixed = engine.fit(words, listed['tokens']) if 'tokens' in listed else []
    started = time.monotonic()
    with private_file.append(part) as f:
        for r in rows[len(done):]:
            earlier = tail(wrote.get(r[before['within']], []), before['own']) if 'own' in before else r[before['field']] if before else ''
            at = time.monotonic()
            got = engine.ask(read_wav(job.sound(spec['set'], r)), r[listed['field']] if 'field' in listed else fixed, earlier, spec)
            f.write(json.dumps({**{k: r[k] for k in ids}, **got, 'ms': round(1000 * (time.monotonic() - at))}, ensure_ascii=False) + '\n')
            f.flush()
            if got['text'] and 'own' in before:
                wrote.setdefault(r[before['within']], []).append(got['text'])
    write_meta(final, {**about, 'clips': len(rows), 'words_in_the_list': len(fixed) if 'tokens' in listed else None})
    os.replace(part, final)
    print(f'{model} {spec["file"]}: {len(rows)} clips, {len(done)} from before, {time.monotonic() - started:.0f} s', flush=True)


def write_meta(final, about):
    private_file.write(final + '.meta.json', json.dumps(about, indent=1))


def is_whole(job, spec, model, about, limit):
    """True for a file that this very run would make; any other file under this name is an error."""
    final = job.out(model, spec['file'])
    if not os.path.exists(final):
        return False
    with open(final + '.meta.json', encoding='utf-8') as f:
        there = json.load(f)
    clips = len(job.rows(spec['set']))
    if {k: there.get(k) for k in about} != about or there['clips'] != (min(limit, clips) if limit else clips):
        raise Wrong(f'{model} {spec["file"]}: there is a file that was made in another way; move it away')
    return True


def one_model(job, engine_name, model, limit):
    files = job.decode['models'][model]
    path = job.at(files['ggml' if engine_name == 'server' else 'hf'])
    model_sha = sha256(path if engine_name == 'server' else os.path.join(path, 'model.safetensors'))
    words = []
    if job.decode.get('words'):
        with open(job.at(job.decode['words']), encoding='utf-8') as f:
            words = [x.strip() for x in f if x.strip()]
    specs = [(s, settings(job, s, model_sha, words)) for s in job.decode['outputs'] if s['engine'] == engine_name]
    specs = [(s, about) for s, about in specs if not is_whole(job, s, model, about, limit)]
    if not specs:
        print(f'{model}: everything is there', flush=True)
        return
    engine = Server(job, path) if engine_name == 'server' else Greedy(path)
    try:
        for spec, about in specs:
            decode(job, spec, model, engine, about, words, limit)
    finally:
        engine.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('job')
    ap.add_argument('--engine', choices=('server', 'greedy'), required=True)
    ap.add_argument('--models', help='some of the job\'s models, with commas')
    ap.add_argument('--limit', type=int, default=0, help='only the first N clips of each set, for a trial')
    ap.add_argument('--one', help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    os.umask(0o077)
    job = Job(args.job)
    if args.one:
        one_model(job, args.engine, args.one, args.limit)
        return 0
    models = args.models.split(',') if args.models else list(job.decode['models'])
    running = {m: subprocess.Popen([sys.executable, os.path.abspath(__file__), args.job, '--engine', args.engine, '--one', m, '--limit', str(args.limit)]) for m in models}
    failed = [m for m, p in running.items() if p.wait()]
    if failed:
        print(f'FAILED: {", ".join(failed)}; the same command goes on', file=sys.stderr)
        return 1
    print(f'{args.engine}: every text of {", ".join(models)} is there', flush=True)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Wrong as error:
        sys.exit(f'decode_round: {error}')
