// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The parameters of whisper_full and the answer follow whisper.cpp's examples/server/server.cpp with our patches
// (MIT, Copyright (c) 2023-2026 The ggml authors): the same request gives the same text. The table of every
// parameter, whisper-server's value and ours, is in README.md ("Parameters of whisper_full").
#include "recognizer.h"

#include "char-probs.h"
#include "engine.h"
#include "utf8.h"

#include "ggml-backend.h"
#include "whisper.h"

#include <cfloat>
#include <cstdio>
#include <system_error>

namespace engine {

compute_queue::compute_queue() : thread([this] { loop(); }) {}

compute_queue::~compute_queue() {
    {
        std::lock_guard<std::mutex> lock(mutex);
        ending = true;
    }
    wake.notify_all();
    thread.join();
}

void compute_queue::run(const std::function<void()> & work) {
    std::packaged_task<void()> task(work);
    std::future<void> done = task.get_future();
    {
        std::lock_guard<std::mutex> lock(mutex);
        tasks.push_back(std::move(task));
    }
    wake.notify_one();
    done.get();
}

void compute_queue::loop() {
    for (;;) {
        std::packaged_task<void()> task;
        {
            std::unique_lock<std::mutex> lock(mutex);
            wake.wait(lock, [this] { return ending || !tasks.empty(); });
            if (tasks.empty()) {
                return;
            }
            task = std::move(tasks.front());
            tasks.pop_front();
        }
        std::thread worker;
        try {
            worker = std::thread(std::ref(task));
        } catch (const std::system_error &) {
            task();     // no more threads: here, then (patch 0031's rule: slower, not dead)
        }
        if (worker.joinable()) {
            worker.join();
        }
    }
}

recognizer::~recognizer() {
    unload();
}

bool recognizer::load(const model_options & o) {
    options = o;
    whisper_context_params cparams = whisper_context_default_params();
    cparams.use_gpu    = o.use_gpu;
    cparams.gpu_device = o.gpu_device;
    cparams.flash_attn = o.flash_attn;
    ctx = whisper_init_from_file_with_params(o.model.c_str(), cparams);
    return ctx != nullptr;
}

void recognizer::unload() {
    if (ctx != nullptr) {
        whisper_free(ctx);
        ctx = nullptr;
    }
}

void recognizer::print_timings() {
    if (ctx != nullptr) {
        whisper_print_timings(ctx);
    }
}

namespace {

// The device whisper_backend_init_gpu takes for these options: the gpu_device-th one of the kind GPU or IGPU.
// (The library does not say which it took; its log does, in the line "whisper_backend_init_gpu: using ...".)
json device_of(const model_options & o) {
    json d = {{"use_gpu", o.use_gpu}, {"gpu_device", o.gpu_device}, {"flash_attn", o.flash_attn}, {"name", "CPU"}};
    if (!o.use_gpu) {
        return d;
    }
    int n = 0;
    for (size_t i = 0; i < ggml_backend_dev_count(); ++i) {
        ggml_backend_dev_t dev = ggml_backend_dev_get(i);
        const auto type = ggml_backend_dev_type(dev);
        if (type == GGML_BACKEND_DEVICE_TYPE_GPU || type == GGML_BACKEND_DEVICE_TYPE_IGPU) {
            if (n++ == o.gpu_device) {
                d["name"] = ggml_backend_dev_name(dev);
                d["description"] = ggml_backend_dev_description(dev);
                break;
            }
        }
    }
    return d;
}

struct progress_data {
    int prev = 0;
};

// the line of whisper-server's -pp (whisper_print_progress_callback), which the program reads for its bar; no text
void print_progress(whisper_context *, whisper_state *, int progress, void * user_data) {
    const int step = 5;
    int & prev = static_cast<progress_data *>(user_data)->prev;
    if (progress >= prev + step) {
        prev += step;
        fprintf(stderr, "whisper_print_progress_callback: progress = %3d%%\n", progress);
    }
}

}  // namespace

json recognizer::info() const {
    return {
        {"status", "ok"},
        {"engine", "whispernib-engine"},
        {"engine_version", ENGINE_VERSION},
        {"protocol", PROTOCOL_VERSION},
        {"model", {
            {"type", whisper_model_type_readable(ctx)},
            {"multilingual", whisper_is_multilingual(ctx) != 0},
            {"n_vocab", whisper_model_n_vocab(ctx)},
            {"ftype", whisper_model_ftype(ctx)},
        }},
        {"vad_model", !options.vad_model.empty()},
        {"device", device_of(options)},
        // the optional fields of a request that whisper.cpp's own server has not (the rule of patch 0030): a
        // client asks before it relies on one
        {"features", {"start_prompt", "char_probs"}},
        {"parallel", 1},
        {"testing", TESTING_BUILD},     // a build for the tests, which reads the test switches
    };
}

json recognizer::char_probs_answer(std::string & text) const {
    // char-probs.h, whisper-server's rule (patch 0047): the segments' texts, each with a line break, as the text
    // format sends them; one number for each code point, the lowest probability of the tokens that hold bytes of
    // it; null (NaN) where no token does
    char_probs::builder builder;
    const whisper_token eot = whisper_token_eot(ctx);
    for (int i = 0; i < whisper_full_n_segments(ctx); ++i) {
        std::vector<char_probs::token> tokens;
        for (int j = 0; j < whisper_full_n_tokens(ctx, i); ++j) {
            const whisper_token_data data = whisper_full_get_token_data(ctx, i, j);
            if (data.id < eot) {        // what whisper_full leaves out of the text
                tokens.push_back({whisper_full_get_token_text(ctx, i, j), data.p});
            }
        }
        builder.add_segment(whisper_full_get_segment_text(ctx, i), tokens);
        builder.add_unknown("\n");
    }
    std::vector<float> probs;
    builder.finish(text, probs);
    return probs;       // json.hpp writes NaN as null
}

json recognizer::transcribe(const request & r, const std::vector<float> & pcm, const std::function<bool()> & gone,
                            bool & aborted) {
    aborted = false;
    std::string language = r.language;
    if (!whisper_is_multilingual(ctx) && language != "en") {
        // as whisper-server: an English-only model transcribes English
        language = "en";
        log_line("warning: the model is not multilingual: the language is en");
    }
    log_line("transcribe: %zu samples (%.1f s), %s, language %s, %d threads", pcm.size(),
             (double) pcm.size() / SAMPLE_RATE, r.segments ? "segments" : "text", language.c_str(), options.threads);

    whisper_full_params w = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    w.strategy         = r.beam_size > 1 ? WHISPER_SAMPLING_BEAM_SEARCH : WHISPER_SAMPLING_GREEDY;
    w.n_threads        = options.threads;
    w.n_max_text_ctx   = r.max_context >= 0 ? r.max_context : w.n_max_text_ctx;
    w.offset_ms        = 0;
    w.duration_ms      = 0;
    w.translate        = false;
    w.no_context       = true;
    w.no_timestamps    = false;
    w.print_special    = false;
    w.print_progress   = true;        // whisper-server with -pp, as the program starts it
    w.print_realtime   = false;
    w.print_timestamps = true;
    // whisper-server turns them on for verbose_json, a max_len or split_on_word; only the segments ask for them, and
    // then the library cuts a segment at 60 characters (max_len below)
    w.token_timestamps = r.segments;
    w.thold_pt         = 0.01f;       // whisper-server's word_thold
    w.max_len          = 60;          // whisper-server: max_len 0, the default, becomes 60
    w.split_on_word    = false;
    w.audio_ctx        = 0;
    w.debug_mode       = false;
    w.tdrz_enable      = false;
    w.initial_prompt   = r.prompt.c_str();
    // what the program sends with a prompt, and without one: false keeps the text of the window before
    w.carry_initial_prompt = !r.prompt.empty();
    w.start_prompt     = r.start_prompt.c_str();
    w.language         = language.c_str();
    w.detect_language  = false;
    w.suppress_nst     = r.suppress_nst;
    w.temperature      = r.temperature;
    w.temperature_inc  = r.temperature_inc;
    w.entropy_thold    = 2.40f;
    w.logprob_thold    = -1.00f;
    w.no_speech_thold  = 0.6f;
    w.greedy.best_of        = r.best_of;
    w.beam_search.beam_size = r.beam_size;
    w.vad              = r.vad;
    w.vad_model_path   = options.vad_model.c_str();
    w.vad_params.threshold               = r.vad_threshold;
    w.vad_params.min_speech_duration_ms  = r.vad_min_speech_duration_ms;
    w.vad_params.min_silence_duration_ms = r.vad_min_silence_duration_ms;
    w.vad_params.max_speech_duration_s   = FLT_MAX;
    w.vad_params.speech_pad_ms           = r.vad_speech_pad_ms;
    w.vad_params.samples_overlap         = 0.1f;

    progress_data progress;
    w.progress_callback           = print_progress;
    w.progress_callback_user_data = &progress;
    w.abort_callback = [](void * data) { return (*static_cast<const std::function<bool()> *>(data))(); };
    w.abort_callback_user_data = const_cast<std::function<bool()> *>(&gone);

    if (gone()) {               // it left while it waited for its turn
        aborted = true;
        return {};
    }
    if (whisper_full(ctx, w, pcm.data(), (int) pcm.size()) != 0) {
        if (gone()) {
            aborted = true;
            return {};
        }
        log_line("error: the recognition failed");
        return {{"status", "error"}, {"code", "failed"}, {"error", "failed to process audio"}};
    }

    const int n_segments = whisper_full_n_segments(ctx);
    json answer = {{"status", "ok"}};
    // With char_probs both formats carry "text" and "char_probs" as whisper-server's json and verbose_json do
    // (patch 0047): the text of the text format, and its numbers.
    if (r.char_probs) {
        std::string text;
        answer["char_probs"] = char_probs_answer(text);
        answer["text"] = text;
    }
    if (!r.segments) {
        if (!r.char_probs) {
            // whisper-server's text answer: each segment's text and a line break. The program decodes it with
            // "replace" as a whole, so a character split between two segments becomes U+FFFD there; here too.
            std::string text;
            for (int i = 0; i < n_segments; ++i) {
                text += whisper_full_get_segment_text(ctx, i);
                text += '\n';
            }
            answer["text"] = valid_utf8(text);
        }
        return answer;
    }
    // whisper-server's verbose_json, the parts the program reads: start and end in seconds, written as
    // centiseconds * 0.01, and the text
    json rows = json::array();
    for (int i = 0; i < n_segments; ++i) {
        rows.push_back({
            {"start", whisper_full_get_segment_t0(ctx, i) * 0.01},
            {"end", whisper_full_get_segment_t1(ctx, i) * 0.01},
            {"text", valid_utf8(whisper_full_get_segment_text(ctx, i))},
        });
    }
    answer["segments"] = std::move(rows);
    return answer;
}

}  // namespace engine
