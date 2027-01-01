// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The steps, locks and answers follow whisper-server's examples/server/stream-routes.h of our patch series
// (packaging/whisper.cpp/patches 0015, 0046; MIT like the tree they apply to): the same feeds give the same text after
// every step. What differs, and why, is in README.md ("Preview").
#include "preview.h"

#include "engine.h"

#include "whisper.h"
#include "whisper-stream.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <random>
#include <thread>

namespace engine {

namespace {

// the beam that the start's recognition makes room for (whisper-server's INFERENCE_BEAMS): the program's
const int INFERENCE_BEAMS = 5;

json off_state() {
    return {{"status", "off"}, {"api", WHISPER_STREAM_API_VERSION},
            {"error", "the engine was started without --stream-adapter"}};
}

json refused(const char * code, const std::string & why) {
    return {{"status", "error"}, {"code", code}, {"error", why}};
}

json failed(int rc) {
    json a = refused("failed", whisper_stream_status_str(rc));
    a["stream_code"] = rc;          // enum whisper_stream_status; the take is over
    return a;
}

// whisper_full makes its self-attention cache larger at the first request with a beam. It is done before the stream
// takes memory, so that a failure shows at the start and not in the first dictation (whisper-server's start_inference).
bool start_inference(whisper_context * ctx, const std::function<bool()> & stopping) {
    preview::log_step("allocating", "inference");
    const std::vector<float> silence(WHISPER_SAMPLE_RATE, 0.0f);
    whisper_full_params wp = whisper_full_default_params(WHISPER_SAMPLING_BEAM_SEARCH);
    wp.print_progress        = false;
    wp.print_timestamps      = false;
    wp.beam_search.beam_size = INFERENCE_BEAMS;
    wp.greedy.best_of        = INFERENCE_BEAMS;
    wp.temperature_inc       = 0.0f;
    // the engine may be told to end meanwhile: whisper_full asks between its graphs
    wp.abort_callback = [](void * data) { return (*static_cast<const std::function<bool()> *>(data))(); };
    wp.abort_callback_user_data = const_cast<std::function<bool()> *>(&stopping);
    int rc = -1;
    try {
        rc = whisper_full(ctx, wp, silence.data(), (int) silence.size());
    } catch (...) {
    }
    if (rc != 0 && stopping()) {
        return true;                // ended, not failed: main.cpp sees the stop and exits 0
    }
    if (rc != 0) {
        preview::log_failed(WHISPER_STREAM_ERR_MEMORY, "inference", "whisper_full failed");
        return false;
    }
    preview::log_step("allocated", "inference");
    return true;
}

}  // namespace

preview::preview() : state(off_state()) {}

preview::~preview() {
    stop();
}

void preview::log_step(const char * what, const char * step) {
    fprintf(stderr, "whispernib-stream: %s %s\n", what, step);
    fflush(stderr);
}

void preview::log_failed(int code, const char * step, const char * text) {
    fprintf(stderr, "whispernib-stream: failed %d %s: %s\n", code, step, text);
    fflush(stderr);
}

void preview::set_info(const json & value) {
    std::lock_guard<std::mutex> lock(info_mutex);
    state = value;
}

json preview::info() {
    std::lock_guard<std::mutex> lock(info_mutex);
    return state;
}

void preview::cancel_up_to(std::int64_t t) {
    std::int64_t seen = cancelled.load();
    while (seen < t && !cancelled.compare_exchange_weak(seen, t)) {
    }
}

bool preview::start(whisper_context * ctx, const preview_options & o, const std::function<bool()> & stopping) {
    options = o;
    if (!enabled()) {
        return true;
    }
    if (!start_inference(ctx, stopping)) {
        return false;
    }
    if (stopping()) {
        return true;
    }
    starting = &stopping;           // the stream's abort callback (warmup) asks it too
    struct starting_guard {
        const std::function<bool()> *& slot;
        ~starting_guard() { slot = nullptr; }
    } clear{starting};
    std::lock_guard<std::mutex> lock(stream_mutex);
    const char * step = "adapter";
    int rc = WHISPER_STREAM_OK;
    try {
        rc = allocate(ctx, step, stopping);
    } catch (const std::bad_alloc &) {
        rc = WHISPER_STREAM_ERR_MEMORY;
    } catch (...) {
        rc = WHISPER_STREAM_ERR_COMPUTE;
    }
    if (rc != WHISPER_STREAM_OK && stopping()) {
        release();                  // the engine ends: no failure line (whisper-server dies at once there)
        return true;
    }
    if (rc != WHISPER_STREAM_OK) {
        release();
        const char * text = whisper_stream_status_str(rc);
        log_failed(rc, step, text);
        set_info({{"status", "failed"}, {"api", WHISPER_STREAM_API_VERSION}, {"code", rc}, {"step", step}, {"error", text}});
        return true;
    }
    set_info({
        {"status",         "ready"},
        {"api",            WHISPER_STREAM_API_VERSION},
        {"adapter",        true},
        {"ftype",          whisper_model_ftype(ctx)},
        {"language",       options.language},
        {"sample_rate",    WHISPER_SAMPLE_RATE},
        {"format",         "s16le"},
        {"max_feed_bytes", MAX_FEED_SAMPLES * sizeof(std::int16_t)},
    });
    fprintf(stderr, "whispernib-stream: ready\n");
    fflush(stderr);
    return true;
}

int preview::allocate(whisper_context * ctx, const char *& step, const std::function<bool()> & stopping) {
    int rc = WHISPER_STREAM_OK;
    // between the steps: the engine may have been told to end (a step of a large model takes seconds)
    const auto next = [&](const char * name) {
#ifdef WHISPERNIB_ENGINE_TESTING
        // a build for the tests: a pause before each step, in which a test sends SIGTERM (case api)
        if (const char * pause = std::getenv("WHISPERNIB_ENGINE_TEST_START_PAUSE_MS")) {
            log_line("test: a pause before the step %s", name);
            std::this_thread::sleep_for(std::chrono::milliseconds(std::atoi(pause)));
        }
#endif
        step = name;
        return !stopping();
    };

    if (!next("adapter")) {
        return WHISPER_STREAM_ERR_ABORTED;
    }
    log_step("allocating", step);
    adapter = whisper_stream_adapter_load(ctx, options.adapter.c_str(), &rc);
    if (!adapter) {
        return rc;
    }
    log_step("allocated", step);

    if (!next("stream")) {
        return WHISPER_STREAM_ERR_ABORTED;
    }
    log_step("allocating", step);
    whisper_stream_params sp = whisper_stream_default_params();
    sp.n_threads           = options.threads;
    sp.decode              = 1;
    sp.language            = options.language.c_str();
    sp.abort_callback      = abort_step;
    sp.abort_callback_data = this;
#ifdef WHISPERNIB_ENGINE_TESTING
    if (std::getenv("WHISPERNIB_ENGINE_TEST_DUMP_PARAMS")) {      // the suite's params case: the stream's own members
        log_line("params stream n_threads=%d decode=%d cut_after=%.9g decode_pad=%d decode_empty=%d auto_cut=%d",
                 sp.n_threads, sp.decode, sp.cut_after, sp.decode_pad, sp.decode_empty, sp.auto_cut);
    }
#endif
    stream = whisper_stream_init(ctx, sp, &rc);
    if (!stream) {
        return rc;
    }
    log_step("allocated", step);

    if (!next("buffers")) {
        return WHISPER_STREAM_ERR_ABORTED;
    }
    log_step("allocating", step);
    rc = whisper_stream_set_adapter(stream, adapter);
    if (rc != WHISPER_STREAM_OK) {
        // ERR_COMPUTE here: the memory did not even suffice to make the smaller buffer again
        return rc == WHISPER_STREAM_ERR_COMPUTE ? WHISPER_STREAM_ERR_MEMORY : rc;
    }
    log_step("allocated", step);

    // the first step is slow on some drivers (shader compilation): it is done on silence
    if (!next("warmup")) {
        return WHISPER_STREAM_ERR_ABORTED;
    }
    log_step("allocating", step);
    const std::vector<float> silence(5 * WHISPER_SAMPLE_RATE, 0.0f);
    rc = whisper_stream_feed(stream, silence.data(), (int) silence.size());
    for (int event = WHISPER_STREAM_EVENT_BLOCK; rc == WHISPER_STREAM_OK && event != WHISPER_STREAM_EVENT_NONE;) {
        rc = whisper_stream_step(stream, &event);
    }
    if (rc == WHISPER_STREAM_OK) {
        rc = whisper_stream_reset(stream);
    }
    if (rc != WHISPER_STREAM_OK) {
        return rc;
    }
    log_step("allocated", step);
    return WHISPER_STREAM_OK;
}

void preview::release() {
    whisper_stream_free(stream);
    whisper_stream_adapter_free(adapter);
    stream  = nullptr;
    adapter = nullptr;
    take    = 0;
}

void preview::stop() {
    if (!enabled()) {
        return;
    }
    cancel_up_to(take.load());
    std::lock_guard<std::mutex> lock(stream_mutex);
    if (stream == nullptr && adapter == nullptr) {
        return;
    }
    set_info({{"status", "loading"}, {"api", WHISPER_STREAM_API_VERSION}, {"error", "the engine is ending"}});
    release();
}

// How many takes there were, then 40 random bits from the system (patch 0046): a later take has a higher number,
// which the cancelling needs, and another program on this computer cannot guess the number of ours.
std::int64_t preview::next_take() {
    std::random_device random;      // may throw
    const std::uint64_t bits = ((std::uint64_t) random() << 32 | random()) & ((1ull << 40) - 1);
    return (std::int64_t) ((std::uint64_t) ++n_takes << 40 | bits);
}

json preview::begin(bool need_take) {
    cancel_up_to(take.load());      // a feed that still runs stops at its next decoder pass
    std::lock_guard<std::mutex> lock(stream_mutex);
    if (!stream) {
        json a = refused("no_stream", info().value("error", "there is no preview"));
        a["stream"] = info();
        return a;
    }
    if (need_take && take == 0) {
        return refused("no_take", "no take was begun");
    }
    cancel_up_to(take.load());      // another begin may have come first
    const int rc = whisper_stream_reset(stream);
    if (rc != WHISPER_STREAM_OK) {
        return failed(rc);
    }
    try {
        take = next_take();
    } catch (const std::exception &) {      // the system gives no random bits: no preview
        return failed(WHISPER_STREAM_ERR_COMPUTE);
    }
    return {{"status", "ok"}, {"take", take.load()}};
}

json preview::cancel(std::int64_t wanted) {
    const json now = info();
    if (now.value("status", "") != "ready") {
        json a = refused("no_stream", now.value("error", "there is no preview"));
        a["stream"] = now;
        return a;
    }
    const bool current = wanted == take.load();     // a take before this one has ended already
    if (current) {
        cancel_up_to(wanted);
    }
    return {{"status", "ok"}, {"cancelled", current}};
}

// asked before every decoder pass, on the thread that runs the feed
bool preview::abort_step(void * data) {
    const auto * self = static_cast<const preview *>(data);
    return self->is_cancelled(self->take.load()) || (self->feeding && (*self->feeding)()) ||
           (self->starting && (*self->starting)());
}

json preview::feed(std::int64_t wanted, const std::vector<float> & pcm, const std::function<bool()> & gone,
                   bool & aborted) {
    aborted = false;
    std::lock_guard<std::mutex> lock(stream_mutex);
    if (!stream) {
        json a = refused("no_stream", info().value("error", "there is no preview"));
        a["stream"] = info();
        return a;
    }
    const std::int64_t current = take.load();
    if (current == 0) {
        return refused("no_take", "no take was begun");
    }
    if (wanted != current) {
        return refused("stale_take", "this is not the current take");
    }

    struct feeding_guard {          // also when something below throws
        const std::function<bool()> *& slot;
        feeding_guard(const std::function<bool()> *& where, const std::function<bool()> * g) : slot(where) { slot = g; }
        ~feeding_guard() { slot = nullptr; }
    } guard(feeding, &gone);

    json steps = json::array();
    int rc = WHISPER_STREAM_OK;
    compute.run([&] { take_steps(pcm, current, steps, rc); });
#ifdef WHISPERNIB_ENGINE_TESTING
    // a build for the tests: a pause after the last step, in which a test cancels the take (case api)
    if (const char * pause = std::getenv("WHISPERNIB_ENGINE_TEST_AFTER_STEPS_MS")) {
        if (!steps.empty()) {
            log_line("test: a pause after the steps");
            std::this_thread::sleep_for(std::chrono::milliseconds(std::atoi(pause)));
        }
    }
#endif
    if (rc == WHISPER_STREAM_OK && is_cancelled(current)) {
        rc = WHISPER_STREAM_ERR_ABORTED;    // during the last step: its text is not wanted any more
    }
    if (rc != WHISPER_STREAM_OK) {
        cancel_up_to(current);      // the take is over in every case; begin or reset starts the next
        if (rc == WHISPER_STREAM_ERR_ABORTED) {
            aborted = gone();       // the caller left or the engine ends: main.cpp says which, or nothing
            return refused("cancelled", "the take was cancelled");
        }
        log_line("preview: a step failed %d: %s", rc, whisper_stream_status_str(rc));
        return failed(rc);
    }
    whisper_stream_text t;
    whisper_stream_get_text(stream, &t);    // cannot fail: the stream decodes
    return {
        {"status",      "ok"},
        {"take",        current},
        {"committed",   t.committed},
        {"provisional", t.provisional},
        {"steps",       steps},
    };
}

// on `compute`, while feed holds stream_mutex
void preview::take_steps(const std::vector<float> & pcm, std::int64_t current, json & steps, int & rc) {
    if (!is_cancelled(current)) {
        rc = whisper_stream_feed(stream, pcm.data(), (int) pcm.size());
    }
    while (rc == WHISPER_STREAM_OK) {
        if (abort_step(this)) {
            rc = WHISPER_STREAM_ERR_ABORTED;
            break;
        }
        int event = WHISPER_STREAM_EVENT_NONE;
        rc = whisper_stream_step(stream, &event);
        if (rc != WHISPER_STREAM_OK || event == WHISPER_STREAM_EVENT_NONE) {
            break;
        }
        whisper_stream_text t;
        rc = whisper_stream_get_text(stream, &t);
        if (rc != WHISPER_STREAM_OK) {
            break;
        }
        steps.push_back({
            {"event",      event == WHISPER_STREAM_EVENT_CUT ? "cut" : "block"},
            {"piece",      t.piece},
            {"step",       t.step},
            {"block_ms",   t.block_ms + t.ahead_ms},
            {"decoder_ms", t.decode_ms},
            {"passes",     t.n_passes},
        });
    }
}

}  // namespace engine
