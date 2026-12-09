# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The WhisperNib transcription gateway (server plan Task 10; #18, #19, #20, #22).

A thin server of our own in front of a decoding upstream (speaches for CUDA, LocalAI for Vulkan;
server/DESIGN.md). It does no decoding: it owns `GET /health` (our version and capabilities), the
API-key check, the mapping of the contract's fields to what each upstream honours
(docs/server-spike-report.md), and the server-side post-processing of #19, which reuses the
app's own src/whisperwriter/postprocess.py. The contract is docs/api/openapi.yaml.

Run (from the repository root, in the venv of server/requirements.txt):

    PYTHONPATH=src:server python -m gateway.app

Configuration is environment only (gateway/config.py, prefix WHISPERNIB_).
"""
