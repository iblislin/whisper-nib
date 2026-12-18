#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment, stage (b): ONNX Runtime's own optimisations applied to an export.py folder.

  optimize.py fuse --src DIR --out DIR     onnxruntime.transformers optimizer, model_type "bart"
                                           (what ORT's Whisper tooling uses): LayerNorm / SkipLayerNorm,
                                           Gelu / BiasGelu and attention fusions where it finds them
  optimize.py int8 --src DIR --out DIR     dynamic int8 quantisation of the MatMul weights
                                           (onnxruntime.quantization.quantize_dynamic), for the CPU EP

Prints, per graph, the fused-operator counts or the operator types before and after, so what the
tool actually did is on record (a fusion that does not match the exported pattern silently does
nothing).
"""
import argparse
import collections
import json
import os
import shutil


def op_counts(path):
    import onnx
    m = onnx.load(path, load_external_data=False)
    return collections.Counter(n.op_type for n in m.graph.node)


def copy_aux(src, out):
    os.makedirs(out, exist_ok=True)
    for name in ('meta.json', 'tokenizer.json', 'mel_filters.npy'):
        shutil.copy2(os.path.join(src, name), out)
    with open(os.path.join(src, 'meta.json'), encoding='utf-8') as f:
        return json.load(f)


def fuse(src, out):
    from onnxruntime.transformers.optimizer import optimize_model
    meta = copy_aux(src, out)
    for name in meta['files']:
        path = os.path.join(src, name + '.onnx')
        if name in ('front', 'cross'):      # convolutions / two MatMuls: nothing to fuse
            for f in os.listdir(src):
                if f.startswith(name + '.onnx'):
                    shutil.copy2(os.path.join(src, f), out)
            continue
        try:
            m = optimize_model(path, model_type='bart', num_heads=meta['heads'], hidden_size=1280, opt_level=0,
                               use_gpu=meta['dtype'] == 'float16', only_onnxruntime=False)
        except RuntimeError as e:       # measured: the decoder fails with "Graph is not a DAG"
            print(name, 'NOT fused (optimizer failed, the unfused graph is kept):', str(e)[:120])
            for f in os.listdir(src):
                if f.startswith(name + '.onnx'):
                    shutil.copy2(os.path.join(src, f), out)
            continue
        stats = {k: v for k, v in m.get_fused_operator_statistics().items() if v}
        print(name, 'fused:', stats)
        m.save_model_to_file(os.path.join(out, name + '.onnx'), use_external_data_format=True,
                             all_tensors_to_one_file=True)


def int8(src, out):
    from onnxruntime.quantization import QuantType, quantize_dynamic
    meta = copy_aux(src, out)
    if meta['dtype'] != 'float32':
        raise SystemExit('int8: start from a float32 folder')
    for name in meta['files']:
        path, dst = os.path.join(src, name + '.onnx'), os.path.join(out, name + '.onnx')
        before = op_counts(path)
        quantize_dynamic(path, dst, weight_type=QuantType.QInt8, op_types_to_quantize=['MatMul'],
                         use_external_data_format=True)
        after = op_counts(dst)
        print(name, 'MatMul', before['MatMul'], '->', after['MatMul'], '| MatMulInteger', after['MatMulInteger'],
              '| DynamicQuantizeLinear', after['DynamicQuantizeLinear'])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('what', choices=('fuse', 'int8'))
    ap.add_argument('--src', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    (fuse if a.what == 'fuse' else int8)(a.src, a.out)


if __name__ == '__main__':
    main()
