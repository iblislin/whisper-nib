// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// How callers reach the engine: a listener hands out connections, a connection moves bytes with time limits.
// transport_unix.cpp is the Unix socket; the Windows named pipe (#465 step 5) is another implementation of the same
// two classes, with a fixed pool of CONNECTIONS pipe instances.
#pragma once

#include <chrono>
#include <cstddef>
#include <memory>
#include <string>

namespace engine {

using clock = std::chrono::steady_clock;

enum class io_result {
    ok,
    closed,      // the caller closed its end
    timed_out,   // a pause longer than the limit, or the deadline passed
    stopped,     // the engine is ending
    failed,      // any other error of the system
};

const char * io_result_name(io_result r);

class connection {
public:
    virtual ~connection() = default;

    // exactly n bytes, before `deadline`, with no pause longer than IO_LIMIT_MS (or the limit the engine was given)
    virtual io_result read_exact(void * buf, std::size_t n, clock::time_point deadline) = 0;
    virtual io_result write_all(const void * buf, std::size_t n, clock::time_point deadline) = 0;

    // Whether the caller has gone: it closed its end (also only its writing side, as whisper-server takes it). Bytes
    // that wait to be read do not count. Called from the thread that computes, many times a second.
    virtual bool gone() = 0;

    // Bytes that wait to be read now, without waiting: after the whole request there must be none.
    virtual bool more_waiting() = 0;
};

class listener {
public:
    virtual ~listener() = default;

    // The next caller that may be answered; nullptr once the engine ends. Several threads call it at once.
    virtual std::unique_ptr<connection> accept() = 0;
};

// Something that every wait of a transport watches: set once, it stays set.
class stop_signal {
public:
    stop_signal();
    ~stop_signal();
    stop_signal(const stop_signal &) = delete;
    stop_signal & operator=(const stop_signal &) = delete;

    void set();          // async-signal-safe
    bool is_set() const;
    int fd() const { return read_fd; }   // readable once set (Unix)

private:
    int read_fd = -1;
    int write_fd = -1;
};

// The Unix socket at `path`. check_socket_path() before the model is loaded, bind_unix() after it.
// Both return an exit_code (EXIT_OK when all is well) and say why in `why`.
int check_socket_path(const std::string & path, std::string & why);

struct unix_socket;   // the bound socket, removed again by remove_socket()
int bind_unix(const std::string & path, unix_socket ** out, std::string & why);
void remove_socket(unix_socket * s);       // after every listener and connection is gone
// Removes the bound path if it is still ours: from any thread and from a signal handler (async-signal-safe)
void unlink_socket_now();

// peer_uid: the user every caller must be (the engine's own, see main.cpp); io_limit_ms: the pause limit.
std::unique_ptr<listener> make_unix_listener(unix_socket * s, const stop_signal & stop, unsigned peer_uid,
                                             int io_limit_ms);

}  // namespace engine
