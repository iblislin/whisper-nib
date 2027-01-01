// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The messages (README.md, "Protocol"): a request is a length, a JSON header and the raw sound; an answer is a
// length and JSON. Every field of a request is checked here, before anything is computed.
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string>

namespace engine {

// A transcribe request. An absent field has the value that whisper-server gives it (examples/server/server.cpp,
// whisper_params), so the same request gives the same text. The program sends all of them.
struct request {
    // the preview's operations (#465 step 3) are whisper-server's /stream/begin, /reset, /feed, /cancel
    enum kind { INFO, TRANSCRIBE, BEGIN, RESET, FEED, CANCEL } op = INFO;

    std::size_t samples = 0;           // the sound after the header: samples of 16 bit (transcribe, feed)
    std::int64_t take = 0;             // feed, cancel: the number that begin or reset gave
    bool segments = false;             // "format": "segments" (start, end, text) or "text" (the default)
    std::string language = "en";
    float temperature     = 0.00f;
    float temperature_inc = 0.20f;
    int   beam_size       = -1;
    int   best_of         = 2;
    bool  suppress_nst    = false;
    int   max_context     = -1;
    std::string prompt;
    std::string start_prompt;
    bool  vad = false;
    float vad_threshold               = 0.5f;
    int   vad_min_speech_duration_ms  = 250;
    int   vad_min_silence_duration_ms = 100;
    int   vad_speech_pad_ms           = 30;
    bool  char_probs = false;
};

// Why a request is refused: the field (empty for the message as a whole), the reason, and the answer's code
// (bad_request, or too_large for a feed of more than MAX_FEED_SAMPLES, as whisper-server's 413).
struct refusal {
    std::string field;
    std::string why;
    std::string code = "bad_request";
};

// Parses and checks the JSON header. false: `err` says why, and nothing may be computed.
bool parse_request(const std::string & header, request & out, refusal & err);

// Cuts a prompt longer than MAX_PROMPT_BYTES to its last bytes, at the start of a UTF-8 character; `said` makes the
// log line come once for each field in the life of the engine (as whisper-server's).
void keep_last_bytes(std::string & text, const char * name, std::atomic<bool> & said);

// 4 bytes, little endian
std::uint32_t read_u32(const unsigned char * p);
void write_u32(unsigned char * p, std::uint32_t v);

}  // namespace engine
