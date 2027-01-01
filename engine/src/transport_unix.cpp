// Copyright 2027 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//
// The Unix socket (#465 step 2). The program makes the folder, 0700, under $XDG_RUNTIME_DIR; the engine makes the
// socket in it with mode 0600 and asks every caller who it is (SO_PEERCRED).
#include "engine.h"
#include "transport.h"

#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <cerrno>
#include <cstring>
#include <thread>

#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

namespace engine {

const char * io_result_name(io_result r) {
    switch (r) {
        case io_result::ok:        return "ok";
        case io_result::closed:    return "closed";
        case io_result::timed_out: return "timed out";
        case io_result::stopped:   return "stopped";
        case io_result::failed:    return "failed";
    }
    return "?";
}

stop_signal::stop_signal() {
    int fds[2];
    if (pipe2(fds, O_CLOEXEC | O_NONBLOCK) == 0) {
        read_fd = fds[0];
        write_fd = fds[1];
    }
}

stop_signal::~stop_signal() {
    if (read_fd >= 0) {
        close(read_fd);
        close(write_fd);
    }
}

void stop_signal::set() {
    const int saved = errno;
    const char c = 1;
    (void) !write(write_fd, &c, 1);     // never read: the pipe stays readable
    errno = saved;
}

bool stop_signal::is_set() const {
    pollfd p{read_fd, POLLIN, 0};
    return poll(&p, 1, 0) > 0;
}

// The bound path, for the life-line's thread and the signal handler: a fixed buffer that lives as long as the
// process, so that neither reads memory that main's end frees
struct removable_path {
    char path[MAX_SOCKET_PATH + 1] = {};
    dev_t dev = 0;
    ino_t ino = 0;
    std::atomic<bool> set{false};
};
removable_path removable;

struct unix_socket {
    int fd = -1;
    std::string path;
    dev_t dev = 0;
    ino_t ino = 0;
};

namespace {

std::string folder_of(const std::string & path) {
    const size_t slash = path.rfind('/');
    return slash == 0 ? "/" : path.substr(0, slash);
}

// the milliseconds until `deadline`, rounded up, at most `cap`
int ms_until(clock::time_point deadline, int cap) {
    const auto left = std::chrono::duration_cast<std::chrono::microseconds>(deadline - clock::now()).count();
    if (left <= 0) {
        return 0;
    }
    return (int) std::min<long long>(cap, (left + 999) / 1000);
}

class unix_connection final : public connection {
public:
    unix_connection(int fd, int stop_fd, int io_limit_ms) : fd(fd), stop_fd(stop_fd), io_limit_ms(io_limit_ms) {}
    ~unix_connection() override { close(fd); }

    io_result read_exact(void * buf, size_t n, clock::time_point deadline) override {
        char * p = static_cast<char *>(buf);
        size_t got = 0;
        while (got < n) {
            const io_result r = wait(POLLIN, deadline, true);
            if (r != io_result::ok) {
                return r;
            }
            const ssize_t k = recv(fd, p + got, n - got, 0);
            if (k > 0) {
                got += (size_t) k;
            } else if (k == 0) {
                return io_result::closed;
            } else if (errno == ECONNRESET) {
                return io_result::closed;
            } else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                return io_result::failed;
            }
        }
        return io_result::ok;
    }

    io_result write_all(const void * buf, size_t n, clock::time_point deadline) override {
        const char * p = static_cast<const char *>(buf);
        size_t sent = 0;
        while (sent < n) {
            const io_result r = wait(POLLOUT, deadline, false);   // an answer goes out also while the engine ends,
            if (r != io_result::ok) {
                return r;
            }
            const ssize_t k = send(fd, p + sent, n - sent, MSG_NOSIGNAL);
            if (k > 0) {
                sent += (size_t) k;
            } else if (k < 0 && (errno == EPIPE || errno == ECONNRESET)) {
                return io_result::closed;
            } else if (k < 0 && errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                return io_result::failed;
            }
        }
        return io_result::ok;
    }

    bool gone() override {
        pollfd p{fd, POLLIN, 0};
        if (poll(&p, 1, 0) <= 0) {
            return false;
        }
        if (p.revents & (POLLERR | POLLNVAL)) {
            return true;
        }
        char c;
        const ssize_t k = recv(fd, &c, 1, MSG_PEEK | MSG_DONTWAIT);
        return k == 0 || (k < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR);
    }

    bool more_waiting() override {
        char c;
        return recv(fd, &c, 1, MSG_PEEK | MSG_DONTWAIT) > 0;
    }

private:
    // until `fd` is ready for `events`: no longer than the pause limit and not past the deadline. A read
    // (`stoppable`) ends when the engine begins to end; a write then gets at most WRITE_AFTER_STOP_MS more, so that a
    // caller that does not read its answer cannot hold the end up
    io_result wait(short events, clock::time_point deadline, bool stoppable) {
        bool shortened = false;
        for (;;) {
            if (!stoppable && !shortened && stop_is_set()) {
                deadline = std::min(deadline, clock::now() + std::chrono::milliseconds(WRITE_AFTER_STOP_MS));
                shortened = true;
            }
            const int ms = ms_until(deadline, io_limit_ms);
            if (ms == 0) {
                return io_result::timed_out;
            }
            pollfd p[2] = {{fd, events, 0}, {stop_fd, POLLIN, 0}};
            const int r = poll(p, shortened ? 1 : 2, ms);
            if (r < 0) {
                if (errno == EINTR) {
                    continue;
                }
                return io_result::failed;
            }
            if (!shortened && p[1].revents) {
                if (stoppable) {
                    return io_result::stopped;
                }
                continue;                        // the deadline is shortened above
            }
            if (r == 0) {
                return io_result::timed_out;     // the pause limit, or the deadline
            }
            if (p[0].revents) {
                return io_result::ok;            // also an error or a hang-up: recv() or send() says which
            }
        }
    }

    bool stop_is_set() const {
        pollfd p{stop_fd, POLLIN, 0};
        return poll(&p, 1, 0) > 0;
    }

    const int fd;
    const int stop_fd;
    const int io_limit_ms;
};

class unix_listener final : public listener {
public:
    unix_listener(int fd, int stop_fd, uid_t peer_uid, int io_limit_ms)
        : fd(fd), stop_fd(stop_fd), peer_uid(peer_uid), io_limit_ms(io_limit_ms) {}

    std::unique_ptr<connection> accept() override {
        for (;;) {
            pollfd p[2] = {{fd, POLLIN, 0}, {stop_fd, POLLIN, 0}};
            const int r = poll(p, 2, -1);
            if (r < 0) {
                if (errno == EINTR) {
                    continue;
                }
                log_line("error: waiting for callers: %s", strerror(errno));
                return nullptr;
            }
            if (p[1].revents) {
                return nullptr;
            }
            const int c = accept4(fd, nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK);
            if (c < 0) {
                if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR || errno == ECONNABORTED) {
                    continue;        // another thread took it, or the caller left
                }
                log_line("error: a caller could not be taken: %s", strerror(errno));
                std::this_thread::sleep_for(std::chrono::milliseconds(100));    // EMFILE and the like
                continue;
            }
            ucred who{};
            socklen_t size = sizeof(who);
            if (getsockopt(c, SOL_SOCKET, SO_PEERCRED, &who, &size) != 0 || who.uid != peer_uid) {
                log_line("refused a caller of another user (uid %u)", (unsigned) who.uid);
                close(c);
                continue;
            }
#ifdef WHISPERNIB_ENGINE_TESTING
            // a build for the tests: a small send buffer, so that a caller that does not read fills it soon
            if (const char * size = std::getenv("WHISPERNIB_ENGINE_TEST_SNDBUF")) {
                const int n = atoi(size);
                setsockopt(c, SOL_SOCKET, SO_SNDBUF, &n, sizeof(n));
            }
#endif
            return std::make_unique<unix_connection>(c, stop_fd, io_limit_ms);
        }
    }

private:
    const int fd;
    const int stop_fd;
    const uid_t peer_uid;
    const int io_limit_ms;
};

}  // namespace

int check_socket_path(const std::string & path, std::string & why) {
    if (path.empty() || path[0] != '/') {
        why = "the socket's path is not absolute";
        return EXIT_PATH;
    }
    if (path.size() > MAX_SOCKET_PATH) {
        why = "the socket's path has " + std::to_string(path.size()) + " bytes, more than " +
              std::to_string(MAX_SOCKET_PATH);
        return EXIT_PATH;
    }
    if (path.back() == '/') {
        why = "the socket's path names a folder";
        return EXIT_PATH;
    }
    const std::string folder = folder_of(path);
    struct stat st{};
    if (lstat(folder.c_str(), &st) != 0) {
        why = "the socket's folder " + folder + ": " + strerror(errno);
        return EXIT_FOLDER;
    }
    if (!S_ISDIR(st.st_mode)) {
        why = "the socket's folder " + folder + " is not a folder (a link is not taken)";
        return EXIT_FOLDER;
    }
    uid_t owner = geteuid();
#ifdef WHISPERNIB_ENGINE_TESTING
    // a build for the tests: the user that must own the folder (the tests cannot make a folder of another user)
    if (const char * test_owner = std::getenv("WHISPERNIB_ENGINE_TEST_OWNER_UID")) {
        owner = (uid_t) strtoul(test_owner, nullptr, 10);
    }
#endif
    if (st.st_uid != owner) {
        why = "the socket's folder " + folder + " belongs to another user";
        return EXIT_FOLDER;
    }
    if ((st.st_mode & 07777) != 0700) {
        char mode[8];
        snprintf(mode, sizeof(mode), "%04o", (unsigned) (st.st_mode & 07777));
        why = "the socket's folder " + folder + " has mode " + mode + ", not 0700";
        return EXIT_FOLDER;
    }
    if (lstat(path.c_str(), &st) == 0) {
        why = "something is at the socket's path already";
        return EXIT_TAKEN;
    }
    return EXIT_OK;
}

int bind_unix(const std::string & path, unix_socket ** out, std::string & why) {
    const int rc = check_socket_path(path, why);       // again: the model took its time
    if (rc != EXIT_OK) {
        return rc;
    }
    const int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) {
        why = std::string("socket: ") + strerror(errno);
        return EXIT_SOCKET;
    }
    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    memcpy(addr.sun_path, path.c_str(), path.size() + 1);
    // the socket is made 0600 from its first moment
    const mode_t old_mask = umask(0177);
    const int bound = bind(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr));
    const int bind_errno = errno;
#ifdef WHISPERNIB_ENGINE_TESTING
    // a build for the tests: a pause between bind and chmod, in which a test can see the socket's first mode
    if (const char * pause = std::getenv("WHISPERNIB_ENGINE_TEST_BIND_PAUSE_MS")) {
        std::this_thread::sleep_for(std::chrono::milliseconds(atoi(pause)));
    }
#endif
    umask(old_mask);
    if (bound != 0) {
        close(fd);
        why = std::string("bind: ") + strerror(bind_errno);
        return bind_errno == EADDRINUSE ? EXIT_TAKEN : EXIT_SOCKET;
    }
    struct stat st{};
    if (chmod(path.c_str(), 0600) != 0 || lstat(path.c_str(), &st) != 0 || listen(fd, SOMAXCONN) != 0) {
        why = std::string("the socket: ") + strerror(errno);
        unlink(path.c_str());
        close(fd);
        return EXIT_SOCKET;
    }
    *out = new unix_socket{fd, path, st.st_dev, st.st_ino};
    memcpy(removable.path, path.c_str(), path.size() + 1);
    removable.dev = st.st_dev;
    removable.ino = st.st_ino;
    removable.set.store(true);
    return EXIT_OK;
}

void unlink_socket_now() {
    struct stat st{};
    // only our own: after a takeover of the path the other one stays. lstat and unlink are async-signal-safe
    if (removable.set.load() && lstat(removable.path, &st) == 0 && st.st_dev == removable.dev &&
        st.st_ino == removable.ino) {
        unlink(removable.path);
    }
}

void remove_socket(unix_socket * s) {
    if (s == nullptr) {
        return;
    }
    unlink_socket_now();
    close(s->fd);
    delete s;
}

std::unique_ptr<listener> make_unix_listener(unix_socket * s, const stop_signal & stop, unsigned peer_uid,
                                             int io_limit_ms) {
    return std::make_unique<unix_listener>(s->fd, stop.fd(), (uid_t) peer_uid, io_limit_ms);
}

}  // namespace engine
