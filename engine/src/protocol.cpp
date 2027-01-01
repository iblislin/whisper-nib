// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
#include "protocol.h"

#include "engine.h"
#include "utf8.h"
#include "whisper.h"

#include "json.hpp"

#include <climits>
#include <cstdint>
#include <cmath>
#include <set>
#include <vector>

namespace engine {

using json = nlohmann::ordered_json;

std::uint32_t read_u32(const unsigned char * p) {
    return (std::uint32_t) p[0] | ((std::uint32_t) p[1] << 8) | ((std::uint32_t) p[2] << 16) | ((std::uint32_t) p[3] << 24);
}

void write_u32(unsigned char * p, std::uint32_t v) {
    p[0] = (unsigned char) v;
    p[1] = (unsigned char) (v >> 8);
    p[2] = (unsigned char) (v >> 16);
    p[3] = (unsigned char) (v >> 24);
}

void keep_last_bytes(std::string & text, const char * name, std::atomic<bool> & said) {
    if (text.size() <= MAX_PROMPT_BYTES) {
        return;
    }
    text = keep_last(text, MAX_PROMPT_BYTES);
    if (!said.exchange(true)) {
        log_line("warning: a %s is longer than %zu bytes: its last %zu bytes are used", name, MAX_PROMPT_BYTES,
                 MAX_PROMPT_BYTES);
    }
}

namespace {

// whisper_lang_id() takes a short or a full name; the same set, made once from the library's tables
bool known_language(const std::string & name) {
    static const std::set<std::string> names = [] {
        std::set<std::string> out;
        for (int id = 0; id <= whisper_lang_max_id(); ++id) {
            if (const char * s = whisper_lang_str(id)) {
                out.insert(s);
            }
            if (const char * s = whisper_lang_str_full(id)) {
                out.insert(s);
            }
        }
        return out;
    }();
    return names.count(name) != 0;
}

// the checks of one field; each returns false with `err` filled
struct fields {
    const json & j;
    refusal & err;
    std::set<std::string> seen;

    bool fail(const std::string & name, const std::string & why) {
        err = {name, why};
        return false;
    }

    const json * get(const char * name) {
        seen.insert(name);
        auto it = j.find(name);
        return it == j.end() ? nullptr : &*it;
    }

    bool whole(const char * name, int & value, long long lowest, long long highest) {
        const json * v = get(name);
        if (v == nullptr) {
            return true;
        }
        if (!v->is_number_integer()) {
            return fail(name, "is not a whole number");
        }
        if (v->is_number_unsigned() ? v->get<unsigned long long>() > (unsigned long long) highest
                                    : v->get<long long>() < lowest || v->get<long long>() > highest) {
            return fail(name, "is out of range");
        }
        value = (int) v->get<long long>();
        return true;
    }

    // a number, read as a double and then made a float as the library takes it
    bool real(const char * name, float & value, double lowest, double highest) {
        const json * v = get(name);
        if (v == nullptr) {
            return true;
        }
        if (!v->is_number()) {
            return fail(name, "is not a number");
        }
        const double x = v->get<double>();
        if (!(x >= lowest && x <= highest)) {   // also NaN and the infinities
            return fail(name, "is out of range");
        }
        value = (float) x;
        return true;
    }

    bool flag(const char * name, bool & value) {
        const json * v = get(name);
        if (v == nullptr) {
            return true;
        }
        if (!v->is_boolean()) {
            return fail(name, "is not true or false");
        }
        value = v->get<bool>();
        return true;
    }

    bool text(const char * name, std::string & value) {
        const json * v = get(name);
        if (v == nullptr) {
            return true;
        }
        if (!v->is_string()) {
            return fail(name, "is not a string");
        }
        value = v->get<std::string>();
        if (value.find('\0') != std::string::npos) {
            return fail(name, "holds a zero character");     // the library would end the text there
        }
        return true;
    }

    // every member of the header was asked for
    bool nothing_else() {
        for (auto it = j.begin(); it != j.end(); ++it) {
            if (seen.count(it.key()) == 0) {
                return fail(it.key(), "is not a field of this operation");
            }
        }
        return true;
    }
};

}  // namespace

bool parse_request(const std::string & header, request & out, refusal & err) {
    // a key twice in one object is refused: which of the two would count is a guess
    bool twice = false;
    std::string twice_key;
    std::vector<std::set<std::string>> keys;
    const json::parser_callback_t watch = [&](int depth, json::parse_event_t event, json & parsed) {
        if (event == json::parse_event_t::object_start) {
            keys.resize(depth + 1);
            keys[depth].clear();
        } else if (event == json::parse_event_t::key && depth >= 1 && (size_t) depth <= keys.size()) {
            const std::string k = parsed.get<std::string>();
            if (!keys[depth - 1].insert(k).second) {
                twice = true;
                twice_key = k;
            }
        }
        return true;
    };
    const json j = json::parse(header, watch, /* allow_exceptions */ false);
    if (j.is_discarded()) {
        err = {"", "the header is not JSON (or not UTF-8)"};
        return false;
    }
    if (!j.is_object()) {
        err = {"", "the header is not a JSON object"};
        return false;
    }
    if (twice) {
        err = {twice_key, "is there twice"};
        return false;
    }

    fields f{j, err, {}};
    std::string op;
    if (!f.text("op", op)) {
        return false;
    }
    if (op == "info") {
        out.op = request::INFO;
        return f.nothing_else();
    }
    if (op == "begin" || op == "reset") {
        out.op = op == "begin" ? request::BEGIN : request::RESET;
        return f.nothing_else();
    }
    if (op == "feed" || op == "cancel") {
        out.op = op == "feed" ? request::FEED : request::CANCEL;
        // a take's number (patch 0046): whisper-server's ?take=N has 1 to 18 digits and is not 0; here a JSON whole
        // number from 1 to the largest int64, which every number that begin gives is below
        const json * take = f.get("take");
        if (take == nullptr) {
            return f.fail("take", "is missing");
        }
        // json.hpp reads a number without a sign as unsigned, 0 too
        if (!take->is_number_integer() ||
            (take->is_number_unsigned() ? (take->get<unsigned long long>() < 1 ||
                                           take->get<unsigned long long>() > (unsigned long long) INT64_MAX)
                                        : take->get<long long>() < 1)) {
            return f.fail("take", "is not a take number");
        }
        out.take = (std::int64_t) take->get<long long>();
        if (out.op == request::CANCEL) {
            return f.nothing_else();
        }
        const json * samples = f.get("samples");
        if (samples == nullptr) {
            return f.fail("samples", "is missing");
        }
        if (!samples->is_number_integer() || (!samples->is_number_unsigned() && samples->get<long long>() < 0)) {
            return f.fail("samples", "is not a whole number of 0 or more");
        }
        // 0: only the text (as whisper-server's empty body); more than 60 s: too_large, as its 413
        if (samples->get<unsigned long long>() > MAX_FEED_SAMPLES) {
            f.fail("samples", "is more than 60 s of sound");
            err.code = "too_large";
            return false;
        }
        out.samples = (std::size_t) samples->get<unsigned long long>();
        return f.nothing_else();
    }
    if (op != "transcribe") {
        return f.fail("op", op.empty() ? "is missing" : "names no operation of this engine");
    }
    out.op = request::TRANSCRIBE;

    const json * samples = f.get("samples");
    if (samples == nullptr) {
        return f.fail("samples", "is missing");
    }
    if (!samples->is_number_integer()) {
        return f.fail("samples", "is not a whole number");
    }
    if (samples->is_number_unsigned() ? (samples->get<unsigned long long>() > MAX_SAMPLES ||
                                         samples->get<unsigned long long>() < 1)
                                      : (samples->get<long long>() < 1 ||
                                         (unsigned long long) samples->get<long long>() > MAX_SAMPLES)) {
        return f.fail("samples", "is out of range");
    }
    out.samples = (std::size_t) samples->get<unsigned long long>();

    std::string format = "text";
    if (!f.text("format", format)) {
        return false;
    }
    if (format != "text" && format != "segments") {
        return f.fail("format", "is neither text nor segments");
    }
    out.segments = format == "segments";

    if (!f.text("language", out.language)) {
        return false;
    }
    // Looked up in a list of the library's own names, never by whisper_lang_id(): that logs an unknown name, and the
    // library's log line of 1,024 bytes or more ends the engine (whisper_log_internal of v1.9.6)
    if (out.language != "auto" && !known_language(out.language)) {
        return f.fail("language", "is no language that the library knows");
    }

    // the ranges of whisper-server (patch 0036)
    if (!f.real("temperature", out.temperature, 0, 1) ||
        !f.real("temperature_inc", out.temperature_inc, 0, 1)) {
        return false;
    }
    if (out.temperature_inc > 0 && out.temperature_inc < 0.01f) {
        return f.fail("temperature_inc", "is out of range");        // it steps up to 1.0
    }
    if (!f.whole("beam_size", out.beam_size, -1, 8) ||             // WHISPER_MAX_DECODERS
        !f.whole("best_of", out.best_of, -1, 8) ||
        !f.flag("suppress_nst", out.suppress_nst) ||
        !f.whole("max_context", out.max_context, -1, INT_MAX) ||
        !f.text("prompt", out.prompt) ||
        !f.text("start_prompt", out.start_prompt) ||
        !f.flag("vad", out.vad) ||
        !f.real("vad_threshold", out.vad_threshold, 0, 1) ||
        !f.whole("vad_min_speech_duration_ms", out.vad_min_speech_duration_ms, 0, 60000) ||
        !f.whole("vad_min_silence_duration_ms", out.vad_min_silence_duration_ms, 0, 60000) ||
        !f.whole("vad_speech_pad_ms", out.vad_speech_pad_ms, 0, 60000) ||
        !f.flag("char_probs", out.char_probs)) {
        return false;
    }
    if (!f.nothing_else()) {
        return false;
    }
    static std::atomic<bool> said_prompt{false}, said_start{false};
    keep_last_bytes(out.prompt, "prompt", said_prompt);
    keep_last_bytes(out.start_prompt, "start_prompt", said_start);
    return true;
}

}  // namespace engine
