// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The constants of the engine, its exit codes and its log. README.md beside src/ is the protocol.
#pragma once

#include <cstddef>
#include <cstdint>

namespace engine {

constexpr int PROTOCOL_VERSION = 1;
constexpr const char * ENGINE_VERSION = "0.1.0";

// How many connections are served at once. The rest wait in the socket's queue until one ends. Windows (step 5)
// needs a fixed pool of pipe instances made before `ready` (#465 step 0, trial 6), so both transports serve a fixed
// number from the start. 8, whisper-server's smallest pool of caller threads: at the same time a transcript's pieces,
// a dictation, a preview's feed, its cancel and an `info` must all get a place, and the cancel must not wait as the
// fifth caller behind four recognitions (the second reader of step 3 measured 16.7 s with 4). Recognitions still
// compute one after another (compute_queue); a waiting one holds a place and a thread, not memory for a second state.
constexpr int CONNECTIONS = 8;

// A connection that sends nothing for this long while a request is not whole is closed, and so is one whose
// answer is not taken. The program writes a request from memory in one go and reads the answer at once: on this
// computer seconds of silence mean a caller that stands still or that holds a connection on purpose. 10 s leaves
// room for a machine that stalls (swap, a suspended laptop that wakes up). The time of the recognition itself is
// not counted: the limit runs only while the engine waits for the caller.
constexpr int IO_LIMIT_MS = 10000;
// Beside the pause between two bytes, the whole request has a limit, or a caller that sends one byte every few
// seconds would hold a connection for ever: the pause plus the time of its bytes at 16 MiB/s, a rate that a socket
// on this computer passes many times over (24 h of sound, 2.6 GiB, then gets 175 s).
constexpr std::size_t MIN_BYTES_PER_S = 16u << 20;

// While the engine ends, an answer that is being written gets this much more time: the program waits 1.0 s after
// SIGTERM and then kills, and a caller that does not read must not use that second up.
constexpr int WRITE_AFTER_STOP_MS = 100;

// The sound is read in pieces of this size and kept as floats only: memory grows with the bytes that really come,
// never with what a header claims.
constexpr std::size_t SOUND_PIECE_BYTES = 1u << 20;

// The JSON header of a request. Its longest fields are prompt and start_prompt, of which only the last 64 KiB are
// used (MAX_PROMPT_BYTES); written as \u escapes they are at most 6 times as long. So 1 MiB holds every request
// whose prompts are cut, and a longer header is refused before it is read.
constexpr std::size_t MAX_HEADER_BYTES = 1u << 20;

// The sound: 16 kHz mono signed 16 bit little endian. 24 h is the limit of whisper-server (patch 0037): about two
// thirds of the samples that an int counts, and whisper_full takes an int.
constexpr std::size_t SAMPLE_RATE = 16000;
constexpr std::size_t MAX_SAMPLES = (std::size_t) 24 * 3600 * SAMPLE_RATE;

// A preview's feed carries at most 60 s of sound, whisper-server's max_feed_bytes (patch 0015): the program sends
// what came since its last feed, about 2 s, and never more than this (whisper_stream_wcpp.MAX_FEED). A header that
// says more is answered too_large before a byte of sound is read.
constexpr std::size_t MAX_FEED_SAMPLES = 60 * SAMPLE_RATE;

// The preview's language (--stream-language) goes to whisper_lang_id(), which logs an unknown one; a short name or
// the longest full name of the library has 16 bytes. Longer is a wrong command line (exit 2), never a log line of
// 1,024 bytes or more (see MAX_LOGGED_PATH).
constexpr std::size_t MAX_STREAM_LANGUAGE = 32;

// A prompt or start_prompt longer than this keeps its last 64 KiB, cut at the start of a UTF-8 character (patches
// 0037, 0039): the decoder takes at most n_text_ctx/2 of its last tokens, and they are in these bytes.
constexpr std::size_t MAX_PROMPT_BYTES = 64 * 1024;

// A build for the tests reads switches that the shipped one has not (CMake option WHISPERNIB_ENGINE_TESTING).
#ifdef WHISPERNIB_ENGINE_TESTING
constexpr bool TESTING_BUILD = true;
#else
constexpr bool TESTING_BUILD = false;
#endif

// The library's log line (whisper_log_internal, v1.9.6) uses its arguments twice when the line has 1,024 bytes or
// more, and the engine dies. Nothing a caller sends reaches it (the language is looked up in the engine's own list,
// protocol.cpp); the model paths of the command line are held below this length.
constexpr std::size_t MAX_LOGGED_PATH = 900;

// sun_path holds 108 bytes with the closing zero.
constexpr std::size_t MAX_SOCKET_PATH = 107;

// Exit codes. The program tells them apart: 7 makes it draw a new name.
enum exit_code : int {
    EXIT_OK            = 0,   // the end after a signal
    EXIT_SECOND_SIGNAL = 1,   // a second SIGTERM or SIGINT: at once (patch 0045)
    EXIT_USAGE         = 2,   // a wrong command line
    EXIT_MODEL         = 3,   // the model cannot be loaded (as whisper-server)
    EXIT_INFERENCE     = 4,   // with --stream-adapter: the first recognition, which makes room for a beam before the
                              // preview takes memory, failed; the model cannot transcribe (as whisper-server)
    EXIT_FOLDER        = 5,   // the socket's folder is missing, not a folder, not ours or not 0700
    EXIT_PATH          = 6,   // the socket's path is longer than MAX_SOCKET_PATH or not absolute
    EXIT_TAKEN         = 7,   // something is at the socket's path already
    EXIT_LIFELINE      = 8,   // standard input ended: the program is gone
    EXIT_SOCKET        = 9,   // the socket cannot be made for another reason
    EXIT_MEMORY        = 10,  // memory ran out before `ready`
};

// One line on stderr, "whispernib-engine: ...". Never the text or the sound of a request.
void log_line(const char * fmt, ...)
#if defined(__GNUC__)
    __attribute__((format(printf, 1, 2)))
#endif
    ;

}  // namespace engine
