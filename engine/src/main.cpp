// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// whispernib-engine: WhisperNib's own recognition server around the whisper.cpp library (#465). It answers on a
// Unix socket that only this user can reach, and it lives as long as its standard input is open. README.md is the
// protocol; `whispernib-engine --help` the command line.
#include "engine.h"
#include "preview.h"
#include "protocol.h"
#include "recognizer.h"
#include "transport.h"

#include "ggml-backend.h"
#include "whisper.h"

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <csignal>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <new>
#include <string>
#include <thread>
#include <vector>

#include <fcntl.h>
#include <unistd.h>

namespace engine {

void log_line(const char * fmt, ...) {
    char line[1024];
    va_list args;
    va_start(args, fmt);
    vsnprintf(line, sizeof(line), fmt, args);
    va_end(args);
    fprintf(stderr, "whispernib-engine: %s\n", line);
}

namespace {

// A signal comes in the middle of anything, on any thread: the handler takes no lock and no memory, and prints
// nothing (patch 0045). The first SIGTERM, SIGINT or SIGHUP writes one byte to a pipe, and a thread of its own ends
// the engine in order; a signal that comes before that thread runs is not lost. The second one, and SIGQUIT, end the
// engine at once and remove the socket file.
std::atomic_flag terminating = ATOMIC_FLAG_INIT;
int signal_pipe[2] = {-1, -1};

extern "C" void on_signal(int signal) {
    if (signal == SIGQUIT || terminating.test_and_set()) {
        // SIGQUIT and a second SIGTERM, SIGINT or SIGHUP: at once, the socket file with it (async-signal-safe)
        unlink_socket_now();
        std::_Exit(EXIT_SECOND_SIGNAL);
    }
    const int saved = errno;
    const char c = (char) signal;
    (void) !write(signal_pipe[1], &c, 1);
    errno = saved;
}

struct command_line {
    model_options model;
    preview_options stream;
    std::string socket;
    int io_limit_ms = IO_LIMIT_MS;
};

void usage(FILE * out, const char * name) {
    fprintf(out,
        "usage: %s --socket PATH -m MODEL [options]\n"
        "\n"
        "  --socket PATH          the Unix socket to make, at most %zu bytes, in a folder of this user with mode 0700\n"
        "  -m, --model FILE       the ggml model\n"
        "  -vm, --vad-model FILE  the voice detection model (Silero), needed by a request with \"vad\": true\n"
        "  -t, --threads N        threads of a recognition (default: 4, or fewer processors)\n"
        "  -ng, --no-gpu          compute on the processor\n"
        "  -dev, --device N       the N-th graphics device (default 0; also WHISPER_ARG_DEVICE)\n"
        "  -fa, --flash-attn      flash attention (the default)\n"
        "  -nfa, --no-flash-attn  no flash attention\n"
        "  --stream-adapter FILE  the preview's encoder adapter (GGUF): turns the preview on (begin, reset, feed, cancel)\n"
        "  --stream-language L    the preview's language (default zh)\n"
        "  --io-limit-ms N        the longest pause of a caller in the middle of a request (default %d)\n"
        "\n"
        "Standard input must stay open: its end ends the engine at once. `ready` on standard error says that the\n"
        "socket answers. Exit codes: 0 after a signal, 1 a second signal, 2 usage, 3 model, 4 the model cannot\n"
        "transcribe (with --stream-adapter), 5 folder, 6 path,\n"
        "7 the path is taken, 8 standard input ended, 9 the socket, 10 memory.\n",
        name, MAX_SOCKET_PATH, IO_LIMIT_MS);
}

bool whole(const char * text, int lowest, int highest, int & out) {
    char * end = nullptr;
    errno = 0;
    const long v = strtol(text, &end, 10);
    if (errno != 0 || end == text || *end != '\0' || v < lowest || v > highest) {
        return false;
    }
    out = (int) v;
    return true;
}

// false: usage printed, exit with EXIT_USAGE
bool parse_args(int argc, char ** argv, command_line & c) {
    c.model.threads = (int) std::min(4u, std::max(1u, std::thread::hardware_concurrency()));
    if (const char * env = std::getenv("WHISPER_ARG_DEVICE")) {       // as whisper-server
        if (!whole(env, 0, 1000, c.model.gpu_device)) {
            fprintf(stderr, "error: WHISPER_ARG_DEVICE is not a device number\n");
            return false;
        }
    }
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto value = [&](const char * what) -> const char * {
            if (i + 1 >= argc) {
                fprintf(stderr, "error: %s needs %s\n", a.c_str(), what);
                return nullptr;
            }
            return argv[++i];
        };
        const char * v = nullptr;
        if (a == "-h" || a == "--help") {
            usage(stdout, argv[0]);
            std::exit(EXIT_OK);
        } else if (a == "--version") {
            printf("whispernib-engine %s protocol %d%s\n", ENGINE_VERSION, PROTOCOL_VERSION,
                   TESTING_BUILD ? " (a build for the tests: it reads the test switches)" : "");
            std::exit(EXIT_OK);
        } else if (a == "--socket") {
            if (!(v = value("a path"))) return false;
            c.socket = v;
        } else if (a == "-m" || a == "--model") {
            if (!(v = value("a file"))) return false;
            c.model.model = v;
        } else if (a == "-vm" || a == "--vad-model") {
            if (!(v = value("a file"))) return false;
            c.model.vad_model = v;
        } else if (a == "-t" || a == "--threads") {
            if (!(v = value("a number")) || !whole(v, 1, 1024, c.model.threads)) {
                fprintf(stderr, "error: %s takes a number from 1 to 1024\n", a.c_str());
                return false;
            }
        } else if (a == "-ng" || a == "--no-gpu") {
            c.model.use_gpu = false;
        } else if (a == "-dev" || a == "--device") {
            if (!(v = value("a number")) || !whole(v, 0, 1000, c.model.gpu_device)) {
                fprintf(stderr, "error: %s takes a device number\n", a.c_str());
                return false;
            }
        } else if (a == "-fa" || a == "--flash-attn") {
            c.model.flash_attn = true;
        } else if (a == "-nfa" || a == "--no-flash-attn") {
            c.model.flash_attn = false;
        } else if (a == "--stream-adapter") {
            if (!(v = value("a file"))) return false;
            c.stream.adapter = v;
        } else if (a == "--stream-language") {
            if (!(v = value("a language"))) return false;
            c.stream.language = v;
        } else if (a == "--io-limit-ms") {
            if (!(v = value("a number")) || !whole(v, 1, 3600000, c.io_limit_ms)) {
                fprintf(stderr, "error: --io-limit-ms takes a number from 1 to 3600000\n");
                return false;
            }
        } else {
            fprintf(stderr, "error: unknown option %s\n", a.c_str());
            return false;
        }
    }
    if (c.socket.empty() || c.model.model.empty()) {
        fprintf(stderr, "error: --socket and --model are needed\n");
        return false;
    }
    // the library logs these paths, and whisper_log_internal of v1.9.6 reads its arguments a second time for a line
    // of 1,024 bytes or more: a longer path would end the engine at its start
    for (const std::string * path : {&c.model.model, &c.model.vad_model, &c.stream.adapter}) {
        if (path->size() > MAX_LOGGED_PATH) {
            fprintf(stderr, "error: a model's path has more than %zu bytes\n", MAX_LOGGED_PATH);
            return false;
        }
    }
    // the library looks it up with whisper_lang_id(), which logs an unknown one
    if (c.stream.language.size() > MAX_STREAM_LANGUAGE) {
        fprintf(stderr, "error: --stream-language has more than %zu bytes\n", MAX_STREAM_LANGUAGE);
        return false;
    }
    c.stream.threads = c.model.threads;         // as whisper-server: the stream's encoder has -t threads
    return true;
}

// the engine's state that the threads share
struct engine_state {
    stop_signal stop;
    recognizer model;
    compute_queue compute;
    preview stream;             // its own compute queue: a feed never waits behind a recognition
    int io_limit_ms = IO_LIMIT_MS;
};
engine_state * the_engine = nullptr;

// Sends one answer; a caller that is gone or does not read is left alone.
void answer(connection & c, const json & body, int limit_ms) {
    const std::string text = body.dump(-1, ' ', false, json::error_handler_t::replace);
    std::vector<unsigned char> frame(4 + text.size());
    write_u32(frame.data(), (std::uint32_t) text.size());
    memcpy(frame.data() + 4, text.data(), text.size());
    const auto deadline = clock::now() + std::chrono::milliseconds(limit_ms) +
                          std::chrono::milliseconds(1000 * frame.size() / MIN_BYTES_PER_S);
    const io_result r = c.write_all(frame.data(), frame.size(), deadline);
    if (r != io_result::ok) {
        log_line("the answer was not taken: %s", io_result_name(r));
    }
}

json error_answer(const char * code, const std::string & why) {
    return {{"status", "error"}, {"code", code}, {"error", why}};
}

// A read that did not finish: why, in the log, and to the caller when it may still listen.
void read_failed(connection & c, io_result r, const char * part, int limit_ms) {
    if (r == io_result::closed && std::strcmp(part, "length") == 0) {
        return;          // it came and went without a word: nothing to say
    }
    log_line("a request ended in its %s: %s", part, io_result_name(r));
    if (r == io_result::timed_out) {
        answer(c, error_answer("timeout", std::string("nothing came for too long in the ") + part), 100);
    } else if (r == io_result::stopped) {
        answer(c, error_answer("stopping", "the engine is ending"), 100);
    }
    (void) limit_ms;
}

// One connection: one request, one answer.
void serve_request(engine_state & e, connection & c) {
    const auto start = clock::now();
    const auto limit = std::chrono::milliseconds(e.io_limit_ms);
    unsigned char length[4];
    io_result r = c.read_exact(length, 4, start + limit);
    if (r != io_result::ok) {
        return read_failed(c, r, "length", e.io_limit_ms);
    }
    const std::uint32_t n = read_u32(length);
    if (n < 2 || n > MAX_HEADER_BYTES) {
        log_line("refused: the header is %u bytes long", (unsigned) n);
        return answer(c, error_answer("bad_request", "the header's length is out of range (2 to " +
                                                     std::to_string(MAX_HEADER_BYTES) + " bytes)"), e.io_limit_ms);
    }
    std::string header(n, '\0');
    r = c.read_exact(&header[0], n, clock::now() + limit + std::chrono::milliseconds(1000ull * n / MIN_BYTES_PER_S));
    if (r != io_result::ok) {
        return read_failed(c, r, "header", e.io_limit_ms);
    }
    request q;
    refusal why;
    if (!parse_request(header, q, why)) {
        // a field's name is the caller's text: at most its first 64 bytes go into the log and the answer
        const std::string field = why.field.substr(0, 64);
        log_line("refused: %s%s%s", field.c_str(), field.empty() ? "" : " ", why.why.c_str());
        json body = error_answer(why.code.c_str(), field.empty() ? why.why : field + " " + why.why);
        if (!field.empty()) {
            body["field"] = field;
        }
        return answer(c, body, e.io_limit_ms);
    }
    if (q.op != request::TRANSCRIBE && q.op != request::FEED) {
        // no sound follows
        if (c.more_waiting()) {
            log_line("refused: more bytes than the header says");
            return answer(c, error_answer("bad_request", "more bytes came than the header says"), e.io_limit_ms);
        }
        switch (q.op) {
            case request::BEGIN:  return answer(c, e.stream.begin(false), e.io_limit_ms);
            case request::RESET:  return answer(c, e.stream.begin(true), e.io_limit_ms);
            case request::CANCEL: return answer(c, e.stream.cancel(q.take), e.io_limit_ms);
            default: {
                json body = e.model.info();
                body["stream"] = e.stream.info();
                return answer(c, body, e.io_limit_ms);
            }
        }
    }
    if (q.op == request::TRANSCRIBE && q.vad && !e.model.has_vad()) {
        log_line("refused: vad without a voice detection model");
        json body = error_answer("bad_request", "vad needs the engine to be started with a voice detection model");
        body["field"] = "vad";
        return answer(c, body, e.io_limit_ms);
    }
    // The sound, read in pieces and kept as floats only (as whisper-server reads a 16 bit WAV: miniaudio's s16 to
    // f32 is x * 2^-15, exact; its preview divides by 32768, the same). Memory follows the bytes that really come,
    // never what the header claims. A feed's sound is read whole before the preview is asked, as whisper-server reads
    // a body: a caller that leaves while it sends feeds nothing.
    std::vector<float> pcm;
    std::vector<std::int16_t> piece(SOUND_PIECE_BYTES / sizeof(std::int16_t));
    const std::size_t bytes = q.samples * sizeof(std::int16_t);
    const auto sound_deadline = clock::now() + limit + std::chrono::milliseconds(1000ull * bytes / MIN_BYTES_PER_S);
    for (std::size_t done = 0; done < q.samples;) {
        const std::size_t n = std::min<std::size_t>(SOUND_PIECE_BYTES / sizeof(std::int16_t), q.samples - done);
        r = c.read_exact(piece.data(), n * sizeof(std::int16_t), sound_deadline);
        if (r != io_result::ok) {
            return read_failed(c, r, "sound", e.io_limit_ms);
        }
#ifdef WHISPERNIB_ENGINE_TESTING
        // a build for the tests: memory "runs out" beyond this many samples, as a full machine would
        if (const char * most = std::getenv("WHISPERNIB_ENGINE_TEST_FAIL_ALLOC_SAMPLES")) {
            if (done + n > std::strtoull(most, nullptr, 10)) {
                throw std::bad_alloc();
            }
        }
#endif
        pcm.resize(done + n);
        for (std::size_t i = 0; i < n; ++i) {
            pcm[done + i] = (float) piece[i] * 0.000030517578125f;
        }
        done += n;
    }
    if (c.more_waiting()) {
        log_line("refused: more bytes than the header says");
        return answer(c, error_answer("bad_request", "more bytes came than the header says"), e.io_limit_ms);
    }
#ifdef WHISPERNIB_ENGINE_TESTING
    if (std::getenv("WHISPERNIB_ENGINE_TEST_DUMP_PARAMS") && !pcm.empty()) {
        log_line("params sample0=%.9g", (double) pcm[0]);     // the scale of the sound, for the suite's params case
    }
#endif

    json result;
    bool aborted = false;
    const std::function<bool()> gone = [&] { return e.stop.is_set() || c.gone(); };
    if (q.op == request::FEED) {
        result = e.stream.feed(q.take, pcm, gone, aborted);
    } else {
        e.compute.run([&] { result = e.model.transcribe(q, pcm, gone, aborted); });
    }
    if (aborted) {
        const bool feed = q.op == request::FEED;
        if (e.stop.is_set()) {
            log_line("%s was given up: the engine is ending", feed ? "a feed" : "a recognition");
            return answer(c, error_answer("stopping", "the engine is ending"), 100);
        }
        log_line("the caller left: %s", feed ? "its feed was given up, the take is over" : "its recognition was given up");
        return;
    }
    answer(c, result, e.io_limit_ms);
}

// serve_request, where running out of memory anywhere, also in the recognition, is an answer and not the end
void serve(engine_state & e, connection & c) {
    const char * why = nullptr;
    try {
        serve_request(e, c);
        return;
    } catch (const std::bad_alloc &) {
        why = "memory ran out";
    } catch (const std::exception & x) {
        log_line("error: %s", x.what());
        why = "an error in the engine";
    }
    log_line("error: a request failed: %s", why);
    try {
        answer(c, error_answer("failed", why), e.io_limit_ms);
    } catch (const std::exception &) {
        // not even the answer fits: the connection is closed without one
    }
}

}  // namespace

}  // namespace engine

int main(int argc, char ** argv) {
    using namespace engine;
    std::signal(SIGPIPE, SIG_IGN);

    command_line cl;
    if (!parse_args(argc, argv, cl)) {
        usage(stderr, argv[0]);
        return EXIT_USAGE;
    }

    // the signals first: one that comes while the model loads is not lost
    if (pipe2(signal_pipe, O_CLOEXEC) != 0) {
        log_line("error: no pipe for the signals: %s", strerror(errno));
        return EXIT_SOCKET;
    }
    struct sigaction action{};
    action.sa_handler = on_signal;
    sigemptyset(&action.sa_mask);
    for (int signal : {SIGINT, SIGTERM, SIGHUP, SIGQUIT}) {
        sigaction(signal, &action, nullptr);
    }

    // never freed: the life-line's thread may read it up to the last moment
    the_engine = new engine_state;
    engine_state & e = *the_engine;
    e.io_limit_ms = cl.io_limit_ms;

    std::thread signal_waiter([&e] {
        char signal = 0;
        while (read(signal_pipe[0], &signal, 1) < 0 && errno == EINTR) {}
        if (signal != 0) {
            log_line("signal %d: ending", (int) signal);
            e.stop.set();
        }
    });

    // The life-line: standard input is a pipe from the program. Its end (the program is gone, whatever way) ends
    // the engine at once, also in the middle of a recognition: nobody is left to take an answer.
    std::thread([&e] {
        char buf[256];
        for (;;) {
            const ssize_t n = read(STDIN_FILENO, buf, sizeof(buf));
            if (n > 0 || (n < 0 && errno == EINTR)) {
                continue;
            }
            log_line("standard input ended: ending at once");
            unlink_socket_now();       // a fixed buffer: nothing that main's end frees
            std::_Exit(EXIT_LIFELINE);
        }
    }).detach();

    std::string why;
    int rc = check_socket_path(cl.socket, why);
    if (rc != EXIT_OK) {
        log_line("error: %s", why.c_str());
        std::_Exit(rc);
    }

    ggml_backend_load_all();
    if (cl.stream.adapter.size()) {
        preview::log_step("allocating", "model");       // whisper-server's start-up lines, which the program reads
    }
    bool loaded = false;
    try {
        loaded = e.model.load(cl.model);
    } catch (const std::bad_alloc &) {
        log_line("error: memory ran out while the model was loaded");
        std::_Exit(EXIT_MEMORY);
    }
    if (!loaded) {
        if (cl.stream.adapter.size()) {
            preview::log_failed(-3, "model", "the model could not be loaded");     // WHISPER_STREAM_ERR_MODEL
        }
        log_line("error: the model cannot be loaded");
        std::_Exit(EXIT_MODEL);
    }
    if (cl.stream.adapter.size()) {
        preview::log_step("allocated", "model");
    }
    // the preview, before the socket exists: `ready` says that it is ready or why it is not (as whisper-server opens
    // its port only after its stream)
    const std::function<bool()> stopping = [&e] { return e.stop.is_set(); };
    if (!e.stop.is_set() && !e.stream.start(e.model.context(), cl.stream, stopping)) {
        log_line("error: the model cannot transcribe");
        std::_Exit(EXIT_INFERENCE);
    }
    if (e.stop.is_set()) {
        e.model.print_timings();
        std::_Exit(EXIT_OK);
    }

    unix_socket * sock = nullptr;
    rc = bind_unix(cl.socket, &sock, why);
    if (rc != EXIT_OK) {
        log_line("error: %s", why.c_str());
        std::_Exit(rc);
    }

    // the user every caller must be: the engine's own. Only a build for the tests (WHISPERNIB_ENGINE_TESTING) reads a
    // switch that makes this user a stranger, so that the tests, which run as one user, can see the refusal
    unsigned peer_uid = (unsigned) geteuid();
#ifdef WHISPERNIB_ENGINE_TESTING
    if (const char * test_uid = std::getenv("WHISPERNIB_ENGINE_TEST_PEER_UID")) {
        peer_uid = (unsigned) strtoul(test_uid, nullptr, 10);
    }
#endif
    auto callers = make_unix_listener(sock, e.stop, peer_uid, e.io_limit_ms);

    std::vector<std::thread> workers;
    for (int i = 0; i < CONNECTIONS; ++i) {
        workers.emplace_back([&e, &callers] {
            while (auto c = callers->accept()) {
                serve(e, *c);
            }
        });
    }
    log_line("ready pid=%d protocol=%d", (int) getpid(), PROTOCOL_VERSION);

    for (auto & t : workers) {
        t.join();
    }
    const char no_signal = 0;
    (void) !write(signal_pipe[1], &no_signal, 1);
    signal_waiter.join();
    callers.reset();
    remove_socket(sock);
    e.model.print_timings();
    e.stream.stop();            // before the context it was made on
    e.model.unload();
    log_line("ended");
    return EXIT_OK;     // exit(): the leak check of a sanitizer build runs here
}
