// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The model and what computes with it: one whisper_context, one recognition at a time.
#pragma once

#include "protocol.h"

#include "json.hpp"

#include <condition_variable>
#include <cstdint>
#include <deque>
#include <functional>
#include <future>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

struct whisper_context;

namespace engine {

using json = nlohmann::ordered_json;

// the command line's part that is about the model (the names of whisper-server's options)
struct model_options {
    std::string model;
    std::string vad_model;
    int  threads    = 4;        // whisper-server: min(4, the processors), main.cpp sets it
    bool use_gpu    = true;
    int  gpu_device = 0;
    bool flash_attn = true;
};

// Runs work first come, first served, one at a time (the context has one decoding state), each on a thread that
// ends with it. This is the rule of patch 0032 (compute-pool.h of whisper-server): OpenMP keeps a team of threads
// for every thread that has ever computed and never lets it go, so work on changing threads made the process grow
// by (cores - 1) * (threads - 1) threads until the system gave no more. A thread that ends takes its team with it.
class compute_queue {
public:
    compute_queue();
    ~compute_queue();
    compute_queue(const compute_queue &) = delete;
    compute_queue & operator=(const compute_queue &) = delete;

    // returns when `work` has run; throws what it throws
    void run(const std::function<void()> & work);

private:
    void loop();

    std::mutex mutex;
    std::condition_variable wake;
    std::deque<std::packaged_task<void()>> tasks;
    bool ending = false;
    std::thread thread;
};

class recognizer {
public:
    ~recognizer();

    bool load(const model_options & options);     // false: the model cannot be loaded
    json info() const;

    // One recognition. `gone` is asked while it computes; true gives it up, and then `aborted` is set and the answer
    // is empty. `pcm` is the request's sound as floats.
    json transcribe(const request & r, const std::vector<float> & pcm, const std::function<bool()> & gone,
                    bool & aborted);

    void print_timings();
    void unload();
    bool has_vad() const { return !options.vad_model.empty(); }
    whisper_context * context() const { return ctx; }     // the preview makes its stream on it

private:
    // "char_probs" of the last recognition, and in `text` the text it belongs to (char-probs.h)
    json char_probs_answer(std::string & text) const;

    whisper_context * ctx = nullptr;
    model_options options;
};

}  // namespace engine
