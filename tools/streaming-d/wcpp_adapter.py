# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The streaming LoRA adapter for the whisper.cpp fork (#189): adapter.pt -> GGUF.

r6-blockcausal1 is r6 plus a LoRA adapter on the encoder (rank 32, alpha 64, on q/k/v/out/fc1/fc2 of every
layer; tools/streaming-c/r6bc_eval.py --export-adapter writes it). The fork's whisper-stream.h (API 3) loads
it with whisper_stream_adapter_load and applies it in the stream's encoder only, so one r6 ggml model serves
both the offline pass (adapter off: exactly r6) and the block-causal preview (adapter on).

The file is GGUF v3 (written here without the gguf package). Keys the fork's loader reads:
  general.architecture "whisper", general.type "adapter", adapter.type "lora", adapter.lora.alpha (f32),
  whisper.adapter.format_version (u32, 1), whisper.adapter.target "encoder",
  whisper.adapter.block_frames / lookahead_frames (u32, 100 / 100),
  whisper.adapter.base.fingerprints (string array): the fingerprint of every ggml file it may be loaded on.
Kept for people and provenance, not read by the loader: general.name, general.license, whisper.adapter.base.name,
whisper.adapter.base.sha256 (the base files' sha256, same order as the fingerprints), whisper.adapter.source_sha256.
Tensors: encoder.blocks.<i>.<attn.query|attn.key|attn.value|attn.out|mlp.0|mlp.2>.weight.lora_a [n_in, rank] and
.lora_b [rank, n_out] (ggml order), f16 as trained.

Fingerprint of a ggml model: FNV-1a 64 over the stored bytes of encoder.blocks.0.attn.query.weight, then of the
last layer's, as "fnv1a64:<16 hex>". A LoRA-merged fine-tune such as r6 keeps the base model's layer norms and
biases, so only the weights tell it from stock large-v3-turbo; the stored bytes differ per quantisation, hence one
fingerprint per file it may be loaded on (f16, q8_0, q6_k).

  convert --adapter adapter.pt --base ggml-f16.bin [--base ggml-q8_0.bin] --out adapter.gguf
          [--name NAME] [--base-name NAME] [--license ID]
  fingerprint model.bin [...]
  info adapter.gguf
  add-base adapter.gguf --base ggml-q6_k.bin [...] --out new.gguf    (another file of the same model; the
                                                                     tensors are copied, not converted)
"""
import argparse
import hashlib
import json
import os
import struct
import sys

import numpy as np

FORMAT_VERSION = 1
GGML_MAGIC = 0x67676d6c
GGUF_MAGIC = b'GGUF'
GGUF_VERSION = 3
ALIGN = 32

# GGUF value types
T_UINT32, T_INT32, T_FLOAT32, T_BOOL, T_STRING, T_ARRAY, T_UINT64 = 4, 5, 6, 7, 8, 9, 10
GGML_F32, GGML_F16 = 0, 1

# PEFT module name (r6bc_eval.LORA_CONFIG target_modules) -> whisper.cpp tensor name part
TARGETS = {
    'self_attn.q_proj': 'attn.query',
    'self_attn.k_proj': 'attn.key',
    'self_attn.v_proj': 'attn.value',
    'self_attn.out_proj': 'attn.out',
    'fc1': 'mlp.0',
    'fc2': 'mlp.2',
}
BLOCK_FRAMES = 100
LOOKAHEAD_FRAMES = 100
FNV_OFFSET = 0xcbf29ce484222325
FNV_PRIME = 0x100000001b3
MASK64 = (1 << 64) - 1


def fnv1a64(data, h=FNV_OFFSET):
    for b in data:
        h = ((h ^ b) * FNV_PRIME) & MASK64
    return h


def tensor_bytes(ttype, ne):
    n = int(np.prod(ne))
    if ttype == 0:
        return 4 * n
    if ttype == 1:
        return 2 * n
    if ttype == 8:  # q8_0: 32 values in 34 bytes
        return n // 32 * 34
    if ttype == 14:  # q6_k: 256 values in 210 bytes (block_q6_K)
        return n // 256 * 210
    raise ValueError(f'ggml tensor type {ttype} not supported here')


def read_ggml(path, want):
    """hparams and the stored bytes of the tensors named in want, from a legacy whisper.cpp ggml file."""
    out = {}
    with open(path, 'rb') as f:
        magic, = struct.unpack('<I', f.read(4))
        if magic != GGML_MAGIC:
            raise ValueError(f'{path}: not a whisper.cpp ggml file')
        keys = ('n_vocab', 'n_audio_ctx', 'n_audio_state', 'n_audio_head', 'n_audio_layer', 'n_text_ctx',
                'n_text_state', 'n_text_head', 'n_text_layer', 'n_mels', 'ftype')
        hp = dict(zip(keys, struct.unpack('<11i', f.read(44))))
        n_mel, n_fft = struct.unpack('<2i', f.read(8))
        f.seek(4 * n_mel * n_fft, 1)
        n_vocab, = struct.unpack('<i', f.read(4))
        for _ in range(n_vocab):
            n, = struct.unpack('<i', f.read(4))
            f.seek(n, 1)
        want = set(want)
        while want:
            head = f.read(12)
            if len(head) < 12:
                break
            n_dims, n_name, ttype = struct.unpack('<3i', head)
            ne = struct.unpack(f'<{n_dims}i', f.read(4 * n_dims))
            name = f.read(n_name).decode()
            size = tensor_bytes(ttype, ne)
            if name in want:
                out[name] = (ttype, ne, f.read(size))
                want.discard(name)
            else:
                f.seek(size, 1)
    if want:
        raise ValueError(f'{path}: missing tensors {sorted(want)}')
    return hp, out


def fingerprint(path):
    hp, _ = read_ggml(path, [])
    names = ['encoder.blocks.0.attn.query.weight', f'encoder.blocks.{hp["n_audio_layer"] - 1}.attn.query.weight']
    hp, t = read_ggml(path, names)
    h = FNV_OFFSET
    for name in names:
        h = fnv1a64(t[name][2], h)
    return hp, f'fnv1a64:{h:016x}'


def sha256_file(path):
    d = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            d.update(chunk)
    return d.hexdigest()


def adapter_tensors(lora, n_layer):
    """PEFT state dict (layers.<i>.<module>.lora_A/B.default.weight) -> {ggml name: fp16 array}, checked complete."""
    out = {}
    seen = set()
    for k, v in lora.items():
        parts = k.split('.')
        if parts[0] != 'layers' or len(parts) < 6 or parts[-1] != 'weight' or parts[-2] != 'default':
            raise ValueError(f'unexpected key {k}')
        il = int(parts[1])
        module = '.'.join(parts[2:-3])
        ab = parts[-3]
        if module not in TARGETS or ab not in ('lora_A', 'lora_B') or not 0 <= il < n_layer:
            raise ValueError(f'unexpected key {k}')
        name = f'encoder.blocks.{il}.{TARGETS[module]}.weight.lora_{ab[-1].lower()}'
        out[name] = np.ascontiguousarray(np.asarray(v, dtype=np.float16))
        seen.add((il, module, ab))
    missing = [(il, m, ab) for il in range(n_layer) for m in TARGETS for ab in ('lora_A', 'lora_B')
               if (il, m, ab) not in seen]
    if missing:
        raise ValueError(f'adapter misses {len(missing)} tensors, e.g. {missing[0]}')
    return out


def check_shapes(tensors, hp):
    n_state = hp['n_audio_state']
    n_mlp = 4 * n_state
    io = {'attn.query': (n_state, n_state), 'attn.key': (n_state, n_state), 'attn.value': (n_state, n_state),
          'attn.out': (n_state, n_state), 'mlp.0': (n_state, n_mlp), 'mlp.2': (n_mlp, n_state)}
    rank = None
    for name, v in tensors.items():
        part = name.split('.', 3)[3].rsplit('.weight.', 1)[0]
        n_in, n_out = io[part]
        r = v.shape[0] if name.endswith('lora_a') else v.shape[1]
        rank = r if rank is None else rank
        want = (rank, n_in) if name.endswith('lora_a') else (n_out, rank)
        if v.ndim != 2 or v.shape != want:
            raise ValueError(f'{name}: shape {v.shape}, the model needs {want}')
    return rank


def _str(s):
    b = s.encode('utf-8')
    return struct.pack('<Q', len(b)) + b


def _kv(key, vtype, value):
    out = _str(key) + struct.pack('<I', vtype)
    if vtype == T_STRING:
        return out + _str(value)
    if vtype == T_UINT32:
        return out + struct.pack('<I', value)
    if vtype == T_FLOAT32:
        return out + struct.pack('<f', value)
    if vtype == T_ARRAY:
        etype, items = value
        assert etype == T_STRING
        return out + struct.pack('<IQ', etype, len(items)) + b''.join(_str(x) for x in items)
    raise ValueError(vtype)


def write_gguf(path, kvs, tensors):
    """kvs: [(key, type, value)]; tensors: {name: 2-D fp16/fp32 array in PyTorch order (rows, cols)}."""
    names = sorted(tensors, key=_tensor_order)
    head = GGUF_MAGIC + struct.pack('<IQQ', GGUF_VERSION, len(names), len(kvs))
    head += b''.join(_kv(*kv) for kv in kvs)
    offset = 0
    infos = []
    blobs = []
    for name in names:
        v = tensors[name]
        ttype = GGML_F16 if v.dtype == np.float16 else GGML_F32
        ne = list(reversed(v.shape))  # ggml: ne[0] is the innermost (last PyTorch) dimension
        infos.append(_str(name) + struct.pack('<I', len(ne)) + struct.pack(f'<{len(ne)}Q', *ne) +
                     struct.pack('<IQ', ttype, offset))
        data = v.astype('<f2' if ttype == GGML_F16 else '<f4').tobytes()
        pad = (-len(data)) % ALIGN
        blobs.append(data + b'\0' * pad)
        offset += len(data) + pad
    head += b''.join(infos)
    head += b'\0' * ((-len(head)) % ALIGN)
    tmp = path + '.part'
    with open(tmp, 'wb') as f:
        f.write(head)
        for b in blobs:
            f.write(b)
    os.replace(tmp, path)


def _tensor_order(name):
    parts = name.split('.')
    part = '.'.join(parts[3:-2])
    return int(parts[2]), list(TARGETS.values()).index(part), parts[-1]


def read_gguf(path):
    """(metadata dict, {name: (ggml type, ne, array, file offset of its data)}) of a GGUF file with the
    types write_gguf uses."""
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != GGUF_MAGIC:
        raise ValueError(f'{path}: not GGUF')
    version, n_t, n_kv = struct.unpack_from('<IQQ', data, 4)
    pos = 24

    def s():
        nonlocal pos
        n, = struct.unpack_from('<Q', data, pos)
        pos += 8 + n
        return data[pos - n:pos].decode('utf-8')

    def val(t):
        nonlocal pos
        if t == T_STRING:
            return s()
        fmt = {T_UINT32: '<I', T_INT32: '<i', T_FLOAT32: '<f', T_BOOL: '<?', T_UINT64: '<Q'}[t]
        v, = struct.unpack_from(fmt, data, pos)
        pos += struct.calcsize(fmt)
        return v

    meta = {'gguf.version': version}
    for _ in range(n_kv):
        k = s()
        t, = struct.unpack_from('<I', data, pos)
        pos += 4
        if t == T_ARRAY:
            et, n = struct.unpack_from('<IQ', data, pos)
            pos += 12
            meta[k] = [val(et) for _ in range(n)]
        else:
            meta[k] = val(t)
    infos = []
    for _ in range(n_t):
        name = s()
        nd, = struct.unpack_from('<I', data, pos)
        pos += 4
        ne = struct.unpack_from(f'<{nd}Q', data, pos)
        pos += 8 * nd
        tt, off = struct.unpack_from('<IQ', data, pos)
        pos += 12
        infos.append((name, tt, ne, off))
    base = pos + (-pos) % ALIGN
    tensors = {}
    for name, tt, ne, off in infos:
        dt = np.dtype('<f2') if tt == GGML_F16 else np.dtype('<f4')
        n = int(np.prod(ne))
        arr = np.frombuffer(data, dtype=dt, count=n, offset=base + off).reshape(tuple(reversed(ne)))
        tensors[name] = (tt, ne, arr, base + off)
    return meta, tensors


def convert(lora, config, bases, out, name='', base_name='', license_id='other', source_sha256=''):
    """lora: PEFT state dict (arrays or tensors); config: its LoRA config (r, lora_alpha, target_modules);
    bases: ggml files of the base model (every one gets a fingerprint). Returns the metadata written."""
    if not bases:
        raise ValueError('at least one --base ggml file')
    prints, sums, hps = [], [], []
    for b in bases:
        hp, fp = fingerprint(b)
        prints.append(fp)
        sums.append(sha256_file(b))
        hps.append({k: v for k, v in hp.items() if k != 'ftype'})
    if any(h != hps[0] for h in hps):
        raise ValueError('the --base files are not the same model layout')
    hp = hps[0]
    tensors = adapter_tensors(lora, hp['n_audio_layer'])
    rank = check_shapes(tensors, hp)
    if config.get('r') not in (None, rank):
        raise ValueError(f'config rank {config.get("r")} but tensors of rank {rank}')
    if set(config.get('target_modules', [])) - {'q_proj', 'k_proj', 'v_proj', 'out_proj', 'fc1', 'fc2'}:
        raise ValueError(f'target modules {config.get("target_modules")} not supported')
    alpha = float(config['lora_alpha'])
    kvs = [
        ('general.architecture', T_STRING, 'whisper'),
        ('general.type', T_STRING, 'adapter'),
        ('general.name', T_STRING, name or 'whisper encoder LoRA'),
        ('general.license', T_STRING, license_id),
        ('adapter.type', T_STRING, 'lora'),
        ('adapter.lora.alpha', T_FLOAT32, alpha),
        ('whisper.adapter.format_version', T_UINT32, FORMAT_VERSION),
        ('whisper.adapter.target', T_STRING, 'encoder'),
        ('whisper.adapter.block_frames', T_UINT32, BLOCK_FRAMES),
        ('whisper.adapter.lookahead_frames', T_UINT32, LOOKAHEAD_FRAMES),
        ('whisper.adapter.base.name', T_STRING, base_name),
        ('whisper.adapter.base.fingerprints', T_ARRAY, (T_STRING, prints)),
        ('whisper.adapter.base.sha256', T_ARRAY, (T_STRING, sums)),
        ('whisper.adapter.source_sha256', T_STRING, source_sha256),
    ]
    write_gguf(out, kvs, tensors)
    return {k: (v[1] if t == T_ARRAY else v) for k, t, v in kvs} | {'rank': rank, 'tensors': len(tensors)}


def add_base(adapter, bases, out):
    """A copy of a finished adapter that also lists the ggml files in bases (one fingerprint and sha256 each,
    after the ones it has). Every other key and every tensor stays as it is. Returns the metadata written."""
    if os.path.exists(out):
        raise ValueError(f'{out}: exists; the copy is a new file')
    meta, tensors = read_gguf(adapter)
    if meta.pop('gguf.version') != GGUF_VERSION or meta.get('general.type') != 'adapter':
        raise ValueError(f'{adapter}: not an adapter of this format')
    prints = list(meta['whisper.adapter.base.fingerprints'])
    sums = list(meta['whisper.adapter.base.sha256'])
    n_layer = 1 + max(int(n.split('.')[2]) for n in tensors)
    for b in bases:
        hp, fp = fingerprint(b)
        if fp in prints:
            raise ValueError(f'{b}: the adapter lists {fp} already')
        check_shapes({n: t[2] for n, t in tensors.items()}, hp)
        if hp['n_audio_layer'] != n_layer:
            raise ValueError(f'{b}: {hp["n_audio_layer"]} encoder layers, the adapter has {n_layer}: another layout')
        prints.append(fp)
        sums.append(sha256_file(b))
    meta['whisper.adapter.base.fingerprints'] = prints
    meta['whisper.adapter.base.sha256'] = sums
    types = {str: T_STRING, int: T_UINT32, float: T_FLOAT32, list: T_ARRAY}  # all that convert writes
    kvs = [(k, types[type(v)], (T_STRING, v) if isinstance(v, list) else v) for k, v in meta.items()]
    write_gguf(out, kvs, {n: t[2] for n, t in tensors.items()})
    return meta


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('convert')
    c.add_argument('--adapter', required=True)
    c.add_argument('--base', action='append', required=True)
    c.add_argument('--out', required=True)
    c.add_argument('--name', default='whisper-turbo-zhtw-r6-blockcausal1')
    c.add_argument('--base-name', default='whisper-turbo-zhtw-r6')
    c.add_argument('--license', default='other')
    b = sub.add_parser('add-base')
    b.add_argument('adapter')
    b.add_argument('--base', action='append', required=True)
    b.add_argument('--out', required=True)
    f = sub.add_parser('fingerprint')
    f.add_argument('model', nargs='+')
    i = sub.add_parser('info')
    i.add_argument('gguf')
    a = ap.parse_args(argv)
    if a.cmd == 'fingerprint':
        for m in a.model:
            print(f'{fingerprint(m)[1]}  {m}')
        return 0
    if a.cmd == 'add-base':
        print(json.dumps(add_base(a.adapter, a.base, a.out), ensure_ascii=False, indent=1))
        return 0
    if a.cmd == 'info':
        meta, tensors = read_gguf(a.gguf)
        n = sum(t[2].size for t in tensors.values())
        print(json.dumps(meta | {'tensors': len(tensors), 'parameters': n}, ensure_ascii=False, indent=1))
        return 0
    import torch  # only the conversion reads the PyTorch file
    blob = torch.load(a.adapter, map_location='cpu', weights_only=True)
    lora = {k: v.float().numpy() for k, v in blob['lora'].items()}
    meta = convert(lora, blob['config'], a.base, a.out, a.name, a.base_name, a.license, sha256_file(a.adapter))
    print(json.dumps(meta | {'bytes': os.path.getsize(a.out)}, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
