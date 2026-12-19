#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: weight-only int8 / int4 variants of an export.py folder for the GPU
execution providers (WebGPU, CUDA), as MatMulNBits.

  quantize.py --src DIR --out DIR --bits 8|4 [--block 32] [--method k_quant|rtn] [--symmetric]

Every MatMul whose weight is a constant 2-D initializer becomes com.microsoft::MatMulNBits (the
activations stay fp16; only the weights are stored in 8 or 4 bits, one scale and zero point per
block of --block input rows). The defaults copy ONNX Runtime's own Whisper exporter
(onnxruntime/transformers/models/whisper/convert_to_onnx.py: k_quant, block 32, asymmetric,
MatMul only, the bit width set per node). MatMuls of two activations (attention) and the
convolutions of front.onnx are not touched.

Which of these the EPs run was measured with one-MatMul graphs (ONNX Runtime 1.32.0,
onnxruntime-ep-webgpu 0.6.0, onnxruntime-gpu 1.32.0): MatMulNBits with bits 4 and 8, blocks 16 to
128, symmetric or not, runs on the WebGPU and the CUDA EP; dynamic int8 (quantize_dynamic:
DynamicQuantizeLinear + MatMulInteger) runs those two operators on the CPU EP under both, so it is
not offered here (optimize.py int8 makes it, for the CPU EP).

Prints, per graph, the MatMul count before and after and the file size, so what was quantised
is on record.
"""
import argparse
import collections
import json
import os
import shutil


def op_counts(model):
    return collections.Counter(n.op_type for n in model.graph.node)


def folder_bytes(folder, name):
    return sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder) if f.startswith(name + '.onnx'))


def config(model, bits, method):
    """The k_quant / RTN configuration with every constant-weight MatMul at `bits`, as
    convert_to_onnx.make_quant_algo_config does for its int8 precision (its default is 4 bits)."""
    from onnxruntime.quantization.matmul_nbits_quantizer import KQuantWeightOnlyQuantConfig, RTNWeightOnlyQuantConfig
    names = {n.name: {'bits': bits} for n in model.graph.node if n.op_type == 'MatMul'}
    if '' in names:
        raise SystemExit('a MatMul node without a name: the per-node bit width cannot be set')
    if method == 'k_quant':
        return KQuantWeightOnlyQuantConfig(customized_weight_config=names)
    return RTNWeightOnlyQuantConfig(customized_weight_config=names)


def quantize_graph(src, dst, bits, block, method, symmetric):
    import onnx
    from onnxruntime.quantization.matmul_nbits_quantizer import MatMulNBitsQuantizer, QuantFormat
    model = onnx.load(src)
    before = op_counts(model)
    q = MatMulNBitsQuantizer(model, bits=bits, block_size=block, is_symmetric=symmetric,
                             quant_format=QuantFormat.QOperator, op_types_to_quantize=('MatMul',),
                             algo_config=config(model, bits, method))
    q.process()
    out = q.model.model
    after = op_counts(out)
    widths = collections.Counter(a.i for n in out.graph.node if n.op_type == 'MatMulNBits'
                                 for a in n.attribute if a.name == 'bits')
    if set(widths) - {bits}:
        raise SystemExit(f'{src}: MatMulNBits with other bit widths {dict(widths)}')
    onnx.save_model(out, dst, save_as_external_data=True, all_tensors_to_one_file=True,
                    location=os.path.basename(dst) + '.data', size_threshold=1024)
    return before, after


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', required=True, help='an export.py folder (float16 for the GPU EPs)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--bits', type=int, choices=(4, 8), required=True)
    ap.add_argument('--block', type=int, default=32)
    ap.add_argument('--method', choices=('k_quant', 'rtn'), default='k_quant')
    ap.add_argument('--symmetric', action='store_true')
    a = ap.parse_args()
    # onnx.save_model APPENDS to an existing external-data file: writing into an old folder mixes
    # the new weights with the old ones (it happened once, into another tool's int8 folder)
    if os.path.exists(a.out) and os.listdir(a.out):
        raise SystemExit(f'{a.out} is not empty; give a new folder')
    os.makedirs(a.out, exist_ok=True)
    for name in ('tokenizer.json', 'mel_filters.npy'):
        shutil.copy2(os.path.join(a.src, name), a.out)
    with open(os.path.join(a.src, 'meta.json'), encoding='utf-8') as f:
        meta = json.load(f)
    meta['weights'] = {'bits': a.bits, 'block': a.block, 'method': a.method, 'symmetric': a.symmetric}
    with open(os.path.join(a.out, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f)
    for name in meta['files']:
        src, dst = os.path.join(a.src, name + '.onnx'), os.path.join(a.out, name + '.onnx')
        before, after = quantize_graph(src, dst, a.bits, a.block, a.method, a.symmetric)
        print(f"{name}: MatMul {before['MatMul']} -> {after['MatMul']}, MatMulNBits {after['MatMulNBits']}; "
              f"{folder_bytes(a.src, name) / 2 ** 20:.0f} -> {folder_bytes(a.out, name) / 2 ** 20:.0f} MiB", flush=True)


if __name__ == '__main__':
    main()
