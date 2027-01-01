#!/bin/bash
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
#
# Build the fork of whisper.cpp with sanitizers and run its server test and API tests (#269), and whispernib-engine
# (engine/, #465) on it with tests/engine_suite.py (docs/whispercpp-backend.md). CI does it when one of them changes
# (.github/workflows/native-sanitizers.yml):
#
#   tools/native-sanitizers.sh asan|tsan [--control] [--work DIR] [--source DIR] [--jobs N] [--python PYTHON]
#
#   asan          AddressSanitizer, LeakSanitizer and UndefinedBehaviorSanitizer
#   tsan          ThreadSanitizer
#   --control     build a fork with one fault put back, and succeed only when the sanitizer reports it:
#                 asan without patch 0014 (a use after free of stock v1.9.6) and with q8_0 tiles that write one
#                 column too far, tsan with a `begin` route that takes no lock (a data race). And engines with one
#                 fault each: asan reads a piece of sound into one sample less (a heap buffer overflow), tsan puts work
#                 into the compute queue without its lock, and lets the preview's begin take no lock (data races)
#   --work DIR    the source, the build, the model and the logs. Default: a new temporary folder
#   --source DIR  a whisper.cpp clone that has the pinned commit, instead of a download from GitHub. Not changed
#   --jobs N      parallel compiler processes. Default: all cores
#   --python P    a Python with the program's packages (docs/dev-setup.md). Default: python3
#
# Needs git, cmake, ninja and gcc with its sanitizer libraries. CPU only, no GPU, no real model: tiny_model.py
# makes one from the vocabulary in the checkout. Exit 0: no report and every check passed. A report is in the
# output, the server's logs are in DIR/logs.
#
# OpenMP is off. The release builds have it, but its library is not instrumented: ThreadSanitizer does not see its
# barriers and reported 51 races in ggml's own kernels at the first request. With ggml's thread pool there is none,
# so there is no list of suppressions. What this does not cover: Vulkan, the quantised models, OpenMP, Windows.
# Of the quantised kinds only the products of q8_0 weights are computed (q8_tiles.cpp, #366): the tiny model has none.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
usage() { sed -n '9,22p' "${BASH_SOURCE[0]}" >&2; exit 2; }
kind="${1:-}"; [ $# -eq 0 ] || shift
control='' work='' source='' jobs="$(nproc)" python=python3
while [ $# -gt 0 ]; do
    case "$1" in
        --control) control=1; shift ;;
        --work|--source|--jobs|--python) [ $# -ge 2 ] || usage; printf -v "${1#--}" '%s' "$2"; shift 2 ;;
        *) usage ;;
    esac
done
case "$kind" in
    asan) flags='-fsanitize=address,undefined' ;;
    tsan) flags='-fsanitize=thread' ;;
    *) usage ;;
esac
work="${work:-$(mktemp -d)}"; mkdir -p "$work"; work="$(cd "$work" && pwd)"
export DOWNLOADS="$work"        # common.sh asks for it; nothing is downloaded into it
# shellcheck source=packaging/linux/common.sh
source "$REPO/packaging/linux/common.sh"        # pins.env, apply_wcpp_patches, step, die

# allocator_may_return_null, verify_asan_link_order: the test lets allocations fail with a library of its own, which
# is loaded before the sanitizer's. halt_on_error: the API test programs fail at a report of UBSan too; the server
# goes on, and its test reads the logs.
export ASAN_OPTIONS='detect_leaks=1:allocator_may_return_null=1:detect_stack_use_after_return=1:verify_asan_link_order=0'
export TSAN_OPTIONS='second_deadlock_stack=1:history_size=4' UBSAN_OPTIONS='print_stacktrace=1'

step "does the sanitizer report planted faults"
cat > "$work/planted.cpp" <<'CPP'
#include <climits>
#include <cstdlib>
#include <cstring>
#include <thread>
static int counter = 0;
static void add() { for (int i = 0; i < 1000; ++i) counter++; }
int main(int, char ** argv) {
    if (!strcmp(argv[1], "leak"))     { char * volatile p = (char *) malloc(1234); p[0] = 1; p = nullptr; }
    if (!strcmp(argv[1], "overflow")) { volatile int x = INT_MAX; x = x + 1; }
    if (!strcmp(argv[1], "freed"))    { char * volatile p = (char *) malloc(16); free(p); p[0] = 1; }
    if (!strcmp(argv[1], "race"))     { std::thread a(add), b(add); a.join(); b.join(); }
    return 0;
}
CPP
g++ -g1 -O1 $flags "$work/planted.cpp" -o "$work/planted"
planted() {     # planted FAULT TEXT: the program has the fault and the output names it
    local out
    out="$(UBSAN_OPTIONS=halt_on_error=1 "$work/planted" "$1" 2>&1)" && die "the planted fault '$1' ended with 0: $out"
    grep -q "$2" <<< "$out" || die "the planted fault '$1' was not reported: $out"
}
"$work/planted" none || die 'the program without a fault failed'
case "$kind" in
    asan) planted leak 'LeakSanitizer'; planted overflow 'signed integer overflow'; planted freed 'heap-use-after-free' ;;
    tsan) planted race 'data race' ;;
esac

step "whisper.cpp $WHISPER_CPP_TAG with the patch series"
src="$work/whisper.cpp"
if [ ! -d "$src/.git" ]; then
    git -c advice.detachedHead=false -c core.autocrlf=false clone --quiet --depth 1 --branch "$WHISPER_CPP_TAG" \
        "${source:-https://github.com/ggml-org/whisper.cpp}" "$src"
fi
apply_wcpp_patches "$src"
server_test=()
if [ -n "$control" ] && [ "$kind" = asan ]; then
    step 'control: patch 0014 is taken out'
    git -C "$src" apply -R "$REPO"/packaging/whisper.cpp/patches/0014-*.patch
    step 'control: the q8_0 tiles write one column too far'
    sed -i 's/(char \*)dst->data + ir0\*nb1,/(char *)dst->data + (ir0 + 1)*nb1,/' "$src/ggml/src/ggml-cpu/ggml-cpu.c"
    [ "$(git -C "$src" diff --numstat -- ggml | cut -f1,2)" = $'1\t1' ] || die 'the call of the tiles was not found'
    server_test=(--only kv_growth)
    wanted='AddressSanitizer: heap-use-after-free'
elif [ -n "$control" ]; then
    step 'control: begin takes no lock'
    sed -i '/void begin(/,/lock_guard/s/std::lock_guard<std::mutex> lock(stream_mutex);/;/' "$src/examples/server/stream-routes.h"
    [ "$(git -C "$src" diff --numstat | cut -f1,2)" = $'1\t1' ] || die 'the lock of begin was not found'
    wanted='ThreadSanitizer: data race'
fi

step "build ($flags, $jobs jobs)"
cmake -S "$src" -B "$work/build" -G Ninja -DCMAKE_BUILD_TYPE=None \
    -DCMAKE_C_FLAGS="-O1 -g1 -fno-omit-frame-pointer $flags" -DCMAKE_CXX_FLAGS="-O1 -g1 -fno-omit-frame-pointer $flags" \
    -DBUILD_SHARED_LIBS=OFF -DGGML_OPENMP=OFF \
    -DGGML_NATIVE=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON -DGGML_LLAMAFILE=ON \
    -DWHISPER_BUILD_TESTS=OFF -DWHISPER_SDL2=OFF > "$work/cmake.log" || { tail -n 30 "$work/cmake.log" >&2; exit 1; }
start=$SECONDS
ninja -C "$work/build" -j "$jobs" whisper-server whisper-stream-encode whisper-stream-decode > "$work/build.log" \
    || { tail -n 60 "$work/build.log" >&2; exit 1; }
echo "built in $((SECONDS - start)) s"

# The engine, built on the same libraries. The faults of --control go into copies of engine/, never the checkout:
# one engine for each, with the cases that must see it and the file its report must name.
engine_build() {    # engine_build SOURCE BUILD
    cmake -S "$1" -B "$2" -G Ninja -DCMAKE_BUILD_TYPE=None -DCMAKE_CXX_FLAGS="-O1 -g1 -fno-omit-frame-pointer $flags" \
        -DWHISPERNIB_ENGINE_TESTING=ON -DWHISPER_CPP_SOURCE="$src" -DWHISPER_CPP_BUILD="$work/build" > "$2.cmake.log" \
        || { tail -n 30 "$2.cmake.log" >&2; exit 1; }
    ninja -C "$2" > "$2.build.log" || { tail -n 60 "$2.build.log" >&2; exit 1; }
}
engine_fault() {    # engine_fault NAME FILE SED: a copy of engine/ with the one change of SED in src/FILE
    local copy="$work/engine-src-$1"
    rm -rf "$copy"; cp -r "$REPO/engine" "$copy"
    sed -i "$3" "$copy/src/$2"
    [ "$(diff -r "$REPO/engine" "$copy" | grep -c '^[<>]')" = 2 ] || die "the engine's fault '$1' was not put in"
    engine_build "$copy" "$work/engine-build-$1"
}
step 'whispernib-engine'
engine_faults=()    # NAME|FILE|CASES of the control's engines
if [ -z "$control" ]; then
    engine_build "$REPO/engine" "$work/engine-build"
    engine_bin="$work/engine-build"
elif [ "$kind" = asan ]; then
    step 'control: the engine reads a piece of sound into one sample less'
    engine_fault piece main.cpp 's|piece(SOUND_PIECE_BYTES / sizeof(std::int16_t));|piece(SOUND_PIECE_BYTES / sizeof(std::int16_t) - 1);|'
    engine_faults=('piece|main.cpp|info queue same_text')
    engine_wanted='AddressSanitizer: heap-buffer-overflow'
else
    step 'control: the compute queue takes work without its lock'
    engine_fault queue recognizer.cpp '/void compute_queue::run(/,/tasks.push_back/s/std::lock_guard<std::mutex> lock(mutex);/;/'
    step "control: the preview's begin takes no lock"
    engine_fault begin preview.cpp '/json preview::begin(/,/lock_guard/s/std::lock_guard<std::mutex> lock(stream_mutex);/;/'
    engine_faults=('queue|recognizer.cpp|info queue same_text' 'begin|preview.cpp|api')
    engine_wanted='ThreadSanitizer: data race'
fi
[ -n "$control" ] && engine_bin="$work/engine-build-${engine_faults[0]%%|*}"
# a build for the tests (the suite needs its switch); build-native.sh checks that the shipped one has none
[ "$(strings "$engine_bin/whispernib-engine" | grep -c 'WHISPERNIB_ENGINE_TEST_PEER_UID' || true)" -ge 1 ] \
    || die 'the test build has no test switch'

step 'the products of q8_0 weights'
g++ -std=c++17 -O1 -g1 -fno-omit-frame-pointer $flags -I "$src/ggml/include" "$REPO/tools/whispercpp-q8-tiles/q8_tiles.cpp" \
    -o "$work/q8_tiles" -Wl,--start-group $(find "$work/build" -name 'libggml*.a') -Wl,--end-group -lpthread -ldl
tiles=0; start=$SECONDS
UBSAN_OPTIONS="$UBSAN_OPTIONS:halt_on_error=1" "$work/q8_tiles" --linked > "$work/q8_tiles.log" 2>&1 || tiles=$?
if [ -n "$control" ] && [ "$kind" = asan ]; then
    # the kernel's file in the summary: it is the tiles that ran, not the old way (the name of the kernel's class
    # is not in the report of every compiler)
    grep -q 'SUMMARY: AddressSanitizer: heap-buffer-overflow .*/llamafile/sgemm\.cpp' "$work/q8_tiles.log" \
        || { tail -n 40 "$work/q8_tiles.log"; die 'the control of the tiles was not reported'; }
    echo 'control: the fault in the tiles was reported'
else
    [ "$tiles" = 0 ] || { tail -n 80 "$work/q8_tiles.log"; die "the products of q8_0 weights: exit $tiles"; }
    echo "$(tail -n 1 "$work/q8_tiles.log") after $((SECONDS - start)) s"
fi

step 'the tiny model'
"$python" "$REPO/tools/streaming-d/tiny_model.py" --vocabulary "$src/models/for-tests-ggml-large.bin" --out "$work/model"

step 'the server test'
rm -rf "$work/logs"; status=0; start=$SECONDS
[ "$kind" != asan ] || server_test+=(--alloc-failures)      # (not with tsan: its runtime needs the allocations)
"$python" "$REPO/tools/streaming-d/wcpp_server_test.py" --server "$work/build/bin/whisper-server" --model "$work/model/model.bin" \
    --adapter "$work/model/adapter.gguf" --wrong-adapter "$work/model/wrong.gguf" --clip "$work/model/clip.wav" \
    --vad "$src/models/for-tests-silero-v6.2.0-ggml.bin" \
    --logs "$work/logs" --slow 10 --kv-min 3000000 --alloc-min 200000 "${server_test[@]}" || status=$?
echo "server test: exit $status after $((SECONDS - start)) s"
if [ -z "$control" ]; then      # #383: the program's engine on this server keeps the contract of docs/api
    step 'the contract suite over the local engine'
    "$python" "$REPO/tests/local_engine_bridge.py" --server "$work/build/bin/whisper-server" --model "$work/model/model.bin" \
        --vad "$src/models/for-tests-silero-v6.2.0-ggml.bin" --audio "$work/model/clip.wav" --device cpu \
        --logs "$work/logs" | tee "$work/contract.log" || status=1
    grep -q '^features: start_prompt$' "$work/contract.log" || { echo 'the server does not name start_prompt'; status=1; }
fi
reports="$(grep -hE 'SUMMARY: |runtime error: ' "$work"/logs/*.log | sort | uniq -c || true)"
[ -z "$reports" ] || printf 'reports:\n%s\n' "$reports"

# the engine's test (#465): all cases, or for each fault of the control the cases that must see it. Under tsan it
# leaves out the cases that only compare texts and runs a sample of the refused headers (engine_suite.py --sanitizer),
# also for the control; under asan it also lets allocations fail (kv_growth, alloc_failures)
engine_test() {     # engine_test BUILD LOGS [CASES...]
    local build=$1 logs=$2; shift 2
    local more=(--sanitizer "$kind")
    [ "$kind" != asan ] || more+=(--alloc-failures)
    [ $# -eq 0 ] || more+=(--only "$@")
    rm -rf "$logs"
    "$python" "$REPO/tests/engine_suite.py" --engine "$build/whispernib-engine" --model "$work/model/model.bin" \
        --vad "$src/models/for-tests-silero-v6.2.0-ggml.bin" --clip "$work/model/clip.wav" \
        --adapter "$work/model/adapter.gguf" --wrong-adapter "$work/model/wrong.gguf" \
        --server "$work/build/bin/whisper-server" --utf8-test "$build/whispernib-engine-utf8-test" \
        --char-probs-test "$build/whispernib-engine-char-probs-test" --logs "$logs" --slow 10 "${more[@]}"
}
step 'the engine test'
if [ -n "$control" ]; then
    grep -q "$wanted" <<< "$reports" || die "the control has no report of '$wanted'"
    [ "$status" != 0 ] || die 'the server test passed in spite of the report'
    echo 'control: the fault was reported'
    for fault in "${engine_faults[@]}"; do
        IFS='|' read -r name file cases <<< "$fault"
        engine_status=0; start=$SECONDS
        # shellcheck disable=SC2086
        engine_test "$work/engine-build-$name" "$work/logs/engine-$name" $cases || engine_status=$?
        echo "engine test, fault $name: exit $engine_status after $((SECONDS - start)) s"
        engine_reports="$(grep -hE 'SUMMARY: |runtime error: ' "$work/logs/engine-$name"/*.log | sort | uniq -c || true)"
        [ -z "$engine_reports" ] || printf 'engine reports:\n%s\n' "$engine_reports"
        grep -q "$engine_wanted" <<< "$engine_reports" || die "the engine's fault $name has no report of '$engine_wanted'"
        grep -q "$file" <(grep -h -A40 "$engine_wanted" "$work/logs/engine-$name"/*.log) \
            || die "the report of the engine's fault $name does not name $file"
        [ "$engine_status" != 0 ] || die "the engine test passed in spite of the fault $name"
        echo "control: the engine's fault $name was reported"
    done
    exit 0
fi
engine_status=0; start=$SECONDS
engine_test "$work/engine-build" "$work/logs/engine" || engine_status=$?
echo "engine test: exit $engine_status after $((SECONDS - start)) s"
engine_reports="$(grep -hE 'SUMMARY: |runtime error: ' "$work"/logs/engine/*.log | sort | uniq -c || true)"
[ -z "$engine_reports" ] || printf 'engine reports:\n%s\n' "$engine_reports"

[ "$engine_status" = 0 ] || status=1
[ -z "$engine_reports" ] || { status=1; for log in "$work"/logs/engine/*.log; do grep -HE -m1 -A60 '==ERROR: |WARNING: ThreadSanitizer|runtime error: ' "$log" || true; done | head -n 200; }
[ -z "$reports" ] || { status=1; for log in "$work"/logs/*.log; do grep -HE -m1 -A60 '==ERROR: |WARNING: ThreadSanitizer|runtime error: ' "$log" || true; done | head -n 200; }

step 'the API tests'
export UBSAN_OPTIONS="$UBSAN_OPTIONS:halt_on_error=1"
"$work/build/bin/whisper-stream-encode" -m "$work/model/model.bin" --api-test > "$work/logs/encode-api.log" 2>&1 \
    || { status=1; tail -n 80 "$work/logs/encode-api.log"; }
"$work/build/bin/whisper-stream-decode" -m "$work/model/model.bin" --adapter "$work/model/adapter.gguf" --api-test \
    > "$work/logs/decode-api.log" 2>&1 || { status=1; tail -n 80 "$work/logs/decode-api.log"; }
grep -h 'api_test' "$work"/logs/{encode,decode}-api.log || status=1
[ "$status" = 0 ] || die "failed, see above and $work/logs"
echo "$kind: no report"
