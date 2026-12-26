#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# linux.sh old|new LLAMA_COMMIT, on GitHub's Ubuntu (#364): the tests of our patches with a tiny model, and what the Vulkan
# part does at its start: how many shaders and pipelines whisper needs and how long they take. The card is Mesa's
# processor driver (lavapipe): the counts and the time of OUR shader compiler mean something, the driver's own time and
# every other time do not. Another card takes other shaders.
set -euo pipefail
arm="$1" llama="$2"
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
work="$HOME/w"; mkdir -p "$work/dl"
export DOWNLOADS="$work/dl"
# shellcheck source=packaging/linux/common.sh
source "$repo/packaging/linux/common.sh"        # pins.env, fetch, apply_wcpp_patches, step, die

step "the source: $arm"
src="$work/s"
git -c advice.detachedHead=false clone -q --depth 1 --branch "$WHISPER_CPP_TAG" https://github.com/ggml-org/whisper.cpp "$src"
apply_wcpp_patches "$src" > /dev/null
if [ "$arm" = new ]; then
    git init -q "$work/l"
    git -C "$work/l" fetch -q --depth 1 https://github.com/ggml-org/llama.cpp "$llama"
    git -C "$work/l" checkout -q FETCH_HEAD -- ggml
    rm -rf "$src/ggml"; mv "$work/l/ggml" "$src/ggml"
fi

step 'the tests of our patches, on the processor'
cmake -S "$src" -B "$work/tiny" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_AVX2=ON \
    -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_BMI2=ON -DWHISPER_BUILD_TESTS=OFF -DWHISPER_SDL2=OFF > "$work/tiny.log"
ninja -C "$work/tiny" whisper-server whisper-stream-encode whisper-stream-decode > "$work/tiny-build.log" || { tail -40 "$work/tiny-build.log"; exit 1; }
status=0
python3 "$repo/tools/streaming-d/tiny_model.py" --vocabulary "$src/models/for-tests-ggml-large.bin" --out "$work/model"
python3 "$repo/tools/streaming-d/wcpp_server_test.py" --server "$work/tiny/bin/whisper-server" --model "$work/model/model.bin" \
    --adapter "$work/model/adapter.gguf" --wrong-adapter "$work/model/wrong.gguf" --clip "$work/model/clip.wav" \
    --vad "$src/models/for-tests-silero-v6.2.0-ggml.bin" --logs "$work/logs" --slow 4 --kv-min 3000000 --alloc-min 200000 \
    --alloc-failures > "$work/server-test.txt" 2>&1 || status=1
tail -25 "$work/server-test.txt"
echo "SELFTEST $arm server: exit $status"
for program in 'encode' "decode --adapter $work/model/adapter.gguf"; do
    # shellcheck disable=SC2086
    "$work/tiny/bin/whisper-stream-"$program -m "$work/model/model.bin" --api-test > "$work/api.txt" 2>&1 && code=0 || code=$?
    [ "$code" = 0 ] || { status=1; tail -40 "$work/api.txt"; }
    echo "SELFTEST $arm ${program%% *}: exit $code; $(grep api_test "$work/api.txt" | tail -1)"
done

step 'the Vulkan part'
sdk="$work/sdk"; mkdir -p "$sdk"
tar -C "$sdk" --strip-components=1 -xf "$(fetch "$VULKAN_SDK_URL" "$VULKAN_SDK_SHA256")"
export VULKAN_SDK="$sdk/x86_64" PATH="$sdk/x86_64/bin:$PATH"
python3 "$repo/tools/ggml-364/measure.py" "$src"
cmake -S "$src" -B "$work/vk" -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON -DGGML_NATIVE=ON -DGGML_VULKAN=ON \
    -DWHISPER_BUILD_TESTS=OFF -DWHISPER_SDL2=OFF -DCMAKE_PREFIX_PATH="$VULKAN_SDK" > "$work/vk.log"
start=$SECONDS
ninja -C "$work/vk" whisper-server > "$work/vk-build.log" || { grep -n rror "$work/vk-build.log" | head -20; tail -20 "$work/vk-build.log"; exit 1; }
echo "VULKAN $arm built in $((SECONDS - start)) s; library $(stat -L -c %s "$(find "$work/vk" -name 'libggml-vulkan.so*' -type f | head -1)") bytes"

step 'its first request'
curl -sSfL -o "$work/q6_k.bin" https://github.com/iblislin/whisper-nib/releases/download/models-whisper-turbo-zhtw-r8.1/ggml-whisper-turbo-zhtw-r8.1-q6_k.bin
echo "9fc0b1899ef3493bc013baa1d8875cf27cca3dfc884ed50711e7ab9b98baf591  $work/q6_k.bin" | sha256sum -c --quiet
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.json GGML_VK_VISIBLE_DEVICES=0
[ -s "$VK_ICD_FILENAMES" ] || export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json
for opt in 1 0; do      # 0 is what the newer ggml takes on NVIDIA's driver
    log="$work/run-$opt.txt"
    GGML_VK_SPIRV_OPT=$opt "$work/vk/bin/whisper-server" -m "$work/q6_k.bin" --port 8098 > /dev/null 2> "$log" &
    server=$!
    for _ in $(seq 120); do curl -sf http://127.0.0.1:8098/health > /dev/null && break; sleep 1; done
    said="$(timeout 1200 curl -sS -F "file=@$src/samples/jfk.wav" -F response_format=text -F language=en -F beam_size=5 \
        http://127.0.0.1:8098/inference || true)"
    kill "$server"; wait "$server" 2> /dev/null || true
    grep -E 'using Vulkan|no GPU|wn-attention' "$log" || true
    echo "VULKAN $arm opt=$opt heard: $said"
    for what in shader pipeline; do
        awk -v w="wn-$what" -v a="VULKAN $arm opt=$opt" '$1 == w { n++; s += $(NF - 1); if ($(NF - 1) > m) m = $(NF - 1) }
            END { printf "%s: %d %ss, together %.0f ms, the slowest %.0f ms\n", a, n, substr(w, 4), s, m }' "$log"
    done
    grep '^wn-shader' "$log" | sort -t' ' -k5 -nr | head -50 || true
done
exit "$status"
