// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// #145: decode many clips with whisper.cpp v1.9.6, each with its own audio_ctx (whisper-cli has one value
// per process). The parameters are the program's defaults (whispercpp_backend.py with the shipped config):
// beam 5, temperature 0 with the usual fallback, suppress_nst, no previous text, language zh, no hotwords,
// Silero VAD at 0.5 with 2,000 ms silence and 400 ms padding.
//
//   wcpp_window_decode MODEL VAD_MODEL|none OUT.jsonl [cpu]     jobs on stdin: "<wav path>\t<audio_ctx>"
//
// audio_ctx 0 = the full window. The output holds transcripts (the caller sets the umask); stderr gets
// counts only. Text is written byte by byte: a character that whisper.cpp splits over two segments can be
// invalid UTF-8, so read the file with errors="replace".
//
//   g++ -O2 -std=c++17 -I whisper.cpp/include -I whisper.cpp/ggml/include wcpp_window_decode.cpp \
//       -o wcpp_window_decode -L whisper.cpp/build/bin -lwhisper -lggml -lggml-base

#include "whisper.h"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

static void quiet(enum ggml_log_level, const char *, void *) {}

// 16 kHz mono 16-bit WAV
static bool read_wav(const std::string & path, std::vector<float> & out) {
    std::ifstream f(path, std::ios::binary);
    std::vector<char> b((std::istreambuf_iterator<char>(f)), {});
    if (b.size() < 44 || memcmp(b.data(), "RIFF", 4) || memcmp(b.data() + 8, "WAVE", 4)) { return false; }
    bool format_ok = false;
    for (size_t p = 12; p + 8 <= b.size();) {
        uint32_t n;
        memcpy(&n, b.data() + p + 4, 4);
        const char * d = b.data() + p + 8;
        if (!memcmp(b.data() + p, "fmt ", 4)) {
            uint16_t channels, bits;
            uint32_t rate;
            memcpy(&channels, d + 2, 2); memcpy(&rate, d + 4, 4); memcpy(&bits, d + 14, 2);
            format_ok = channels == 1 && rate == 16000 && bits == 16;
        } else if (!memcmp(b.data() + p, "data", 4)) {
            n = std::min<size_t>(n, b.size() - p - 8);
            out.resize(n / 2);
            for (size_t i = 0; i < out.size(); i++) {
                int16_t s;
                memcpy(&s, d + 2 * i, 2);
                out[i] = s / 32768.0f;
            }
            return format_ok;
        }
        p += 8 + n + (n & 1);
    }
    return false;
}

static std::string json_escape(const std::string & s) {
    std::string o;
    char buf[8];
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += c; }
        else if (c < 0x20) { snprintf(buf, sizeof(buf), "\\u%04x", c); o += buf; }
        else { o += c; }
    }
    return o;
}

int main(int argc, char ** argv) {
    if (argc < 4) { fprintf(stderr, "usage: see the top of the source\n"); return 2; }
    whisper_log_set(quiet, nullptr);
    whisper_context_params cp = whisper_context_default_params();
    cp.use_gpu = !(argc > 4 && !strcmp(argv[4], "cpu"));
    cp.flash_attn = true;
    whisper_context * ctx = whisper_init_from_file_with_params(argv[1], cp);
    if (!ctx) { fprintf(stderr, "the model does not load\n"); return 1; }
    const bool vad = strcmp(argv[2], "none") != 0;

    std::ofstream out(argv[3], std::ios::trunc);
    std::string line;
    int done = 0;
    while (std::getline(std::cin, line)) {
        const size_t tab = line.rfind('\t');
        std::vector<float> pcm;
        if (tab == std::string::npos || !read_wav(line.substr(0, tab), pcm)) {
            fprintf(stderr, "job %d: not a 16 kHz mono 16-bit wav\n", done);
            return 1;
        }
        whisper_full_params p = whisper_full_default_params(WHISPER_SAMPLING_BEAM_SEARCH);
        p.beam_search.beam_size = 5;
        p.n_threads = 4;
        p.print_progress = p.print_realtime = p.print_timestamps = p.print_special = false;
        p.temperature = 0.0f;
        p.suppress_nst = true;
        p.no_context = true;
        p.n_max_text_ctx = 0;
        p.language = "zh";
        p.audio_ctx = atoi(line.c_str() + tab + 1);
        p.vad = vad;
        p.vad_model_path = vad ? argv[2] : nullptr;
        p.greedy.best_of = 5;
        p.vad_params.threshold = 0.5f;
        p.vad_params.min_speech_duration_ms = 0;
        p.vad_params.min_silence_duration_ms = 2000;
        p.vad_params.speech_pad_ms = 400;

        const int64_t t0 = ggml_time_us();
        if (whisper_full(ctx, p, pcm.data(), (int) pcm.size()) != 0) {
            fprintf(stderr, "job %d: whisper_full failed\n", done);
            return 1;
        }
        const double ms = (ggml_time_us() - t0) / 1000.0;
        std::string text;
        for (int i = 0; i < whisper_full_n_segments(ctx); i++) { text += whisper_full_get_segment_text(ctx, i); }
        out << "{\"wav\": \"" << json_escape(line.substr(0, tab)) << "\", \"ctx\": " << p.audio_ctx
            << ", \"seconds\": " << pcm.size() / 16000.0 << ", \"ms\": " << ms
            << ", \"text\": \"" << json_escape(text) << "\"}\n";
        if (++done % 200 == 0) { fprintf(stderr, "%d jobs\n", done); }
    }
    whisper_free(ctx);
    fprintf(stderr, "finished, %d jobs\n", done);
    return 0;
}
