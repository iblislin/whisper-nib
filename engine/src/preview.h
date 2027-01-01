// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The live preview (#465 step 3): a block-causal stream with an encoder adapter (whisper-stream.h) beside the
// recognitions of the same model. Its rules are whisper-server's stream-routes.h with our patches 0015, 0032 and 0046;
// README.md ("Preview") is the protocol.
//
// Locks, as there:
//   stream_mutex  the stream, its text, the adapter, and `take` when it is written. Held by begin, reset and feed
//                 while they work. transcribe never takes it, so a feed and a recognition run at the same time (the
//                 recognition uses the context's own state, which the stream never touches).
//   info_mutex    the stream's state for `info`; held only to copy it.
//   take, cancelled   atomics, so that cancel and the decoder's abort callback need no lock.
#pragma once

#include "recognizer.h"

#include "json.hpp"

#include <atomic>
#include <cstdint>
#include <functional>
#include <mutex>
#include <string>
#include <vector>

struct whisper_context;
struct whisper_stream;
struct whisper_stream_adapter;

namespace engine {

using json = nlohmann::ordered_json;

struct preview_options {
    std::string adapter;             // --stream-adapter; empty: no preview
    std::string language = "zh";     // --stream-language (whisper-server's default)
    int threads = 4;                 // the encoder's threads: -t, as whisper-server's
};

class preview {
public:
    preview();
    ~preview();
    preview(const preview &) = delete;
    preview & operator=(const preview &) = delete;

    bool enabled() const { return !options.adapter.empty(); }

    // Makes room for a recognition with a beam, then the stream with its adapter, and runs one step on silence. Each
    // step is a line "whispernib-stream: allocating STEP" / "allocated STEP", then "ready" or "failed CODE STEP:
    // TEXT", as whisper-server says them (the program reads them, whispercpp_preview.StartupLog). false only when the
    // context cannot transcribe at all (exit 4); a stream that cannot be made is not an error of the engine: `info`
    // says why, and every preview operation answers no_stream.
    // `stopping` is asked between the steps and by the library's abort callbacks: true ends the start at once,
    // quietly (the engine is ending; main.cpp then exits 0).
    bool start(whisper_context * ctx, const preview_options & o, const std::function<bool()> & stopping);
    // Ends the take and frees the stream; the context may be freed afterwards. No operation may run any more.
    void stop();

    json info();                     // whisper-server's /stream/info answer

    // The operations; each returns its answer. `feed` runs every step that is due on the preview's own compute
    // queue; `gone` is asked before every decoder pass (the caller left, or the engine ends): then the take is over.
    json begin(bool need_take);      // begin (need_take false) and reset
    json cancel(std::int64_t take);  // never waits for a running feed
    json feed(std::int64_t take, const std::vector<float> & pcm, const std::function<bool()> & gone, bool & aborted);

    // the start-up log (whisper-server's words, on stderr, flushed)
    static void log_step(const char * what, const char * step);
    static void log_failed(int code, const char * step, const char * text);

private:
    int allocate(whisper_context * ctx, const char *& step, const std::function<bool()> & stopping);
    void release();                  // with stream_mutex held
    void set_info(const json & value);
    bool is_cancelled(std::int64_t t) const { return t > 0 && cancelled.load() >= t; }
    void cancel_up_to(std::int64_t t);
    std::int64_t next_take();        // with stream_mutex held
    static bool abort_step(void * data);
    void take_steps(const std::vector<float> & pcm, std::int64_t current, json & steps, int & rc);

    preview_options options;

    std::mutex stream_mutex;
    whisper_stream * stream = nullptr;
    whisper_stream_adapter * adapter = nullptr;
    std::int64_t n_takes = 0;                             // takes are never numbered twice
    const std::function<bool()> * feeding = nullptr;      // the `gone` of the feed that runs; under stream_mutex
    const std::function<bool()> * starting = nullptr;     // `stopping` while start() runs, on its thread only

    std::atomic<std::int64_t> take{0};       // the current take; 0: none
    std::atomic<std::int64_t> cancelled{0};  // every take up to this one is cancelled

    std::mutex info_mutex;
    json state;

    // its own: a feed runs beside a recognition and never waits behind it (patch 0032's compute pool of the stream)
    compute_queue compute;
};

}  // namespace engine
