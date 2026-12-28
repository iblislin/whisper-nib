# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Is it our whisper-server that answers (#425)?

The backend looks for a free port, lets it go, and starts the server on it. Another program can take the
port in between, or later, when the server has ended. A server that says "ready" by itself would not be
enough either: whisper.cpp's httplib binds with SO_REUSEPORT on Linux and with SO_REUSEADDR on Windows, and
then two programs can listen on one port, and the system deals the connections out.

So every connection is looked at, after the connect and before the first byte: the system says which
process holds the other end, and that must be the process we started or one that it started (the user's
server_path may be a script). It needs nothing from the server, so a stock one is checked like ours.

A look costs a few milliseconds. On Linux a connection has no process before the server accepted it, so it
is waited for. The process of another user has no name there either: such a connection is never used, and
it ends with an OwnerUnknown, which is a TimeoutError.
"""
import http.client
import time
import urllib.request

ACCEPT_WAIT_S = 30.0        # at most, when the request itself may take longer (a computer that stalls)
LOOK_AGAIN_S, LOOK_AGAIN_MAX_S = 0.002, 0.1


class NotOurServer(ConnectionError):
    """Another program holds the other end of the connection. Nothing was sent to it."""


def is_foreign(error):
    """Whether `error`, or what urllib wrapped in it, is a NotOurServer."""
    return isinstance(error, NotOurServer) or isinstance(getattr(error, 'reason', None), NotOurServer)


class OwnerUnknown(TimeoutError):
    """The system did not say who holds the other end. Nothing was sent to it."""


def is_unknown(error):
    """Whether `error`, or what urllib wrapped in it, is an OwnerUnknown."""
    return isinstance(error, OwnerUnknown) or isinstance(getattr(error, 'reason', None), OwnerUnknown)


class OwnServer:
    """The process `proc` (subprocess.Popen) as the owner of connections."""

    def __init__(self, proc):
        self._proc = proc
        self._holder = None         # the psutil.Process that held the last one: a child, for a script

    def check(self, sock, wait_s):
        """Return when our server holds the other end of `sock`, a connected TCP socket.

        Raises:
            NotOurServer: another process holds it.
            OwnerUnknown: the system named nobody within `wait_s`.
            ConnectionError: our server has ended.
        """
        import psutil       # here: the start of the program does not wait for it
        ports = sock.getpeername()[1], sock.getsockname()[1]
        until = time.monotonic() + wait_s
        pause = LOOK_AGAIN_S
        while True:
            if self._proc.poll() is not None:
                raise ConnectionError('whisper-server has ended')
            try:
                holder = self._holder or psutil.Process(self._proc.pid)
                if any(_is_end(c, ports) for c in holder.net_connections('tcp')):
                    self._holder = holder
                    return
            except psutil.Error:
                self._holder = None
            pid = _holder_of(psutil, ports)
            if pid:
                self._holder = self._ours(psutil, pid)
                if self._holder is None:
                    raise NotOurServer(f'another program answers on port {ports[0]}')
                return
            if time.monotonic() >= until:
                raise OwnerUnknown(f'the system does not say which program answers on port {ports[0]}')
            time.sleep(pause)
            pause = min(2 * pause, LOOK_AGAIN_MAX_S)

    def _ours(self, psutil, pid):
        """The process `pid` when it is our server or a descendant of it, else None."""
        try:
            process = psutil.Process(pid)
            if pid == self._proc.pid or any(p.pid == self._proc.pid for p in process.parents()):
                return process
        except psutil.Error:
            pass
        return None


def _is_end(connection, ports):
    """Whether `connection` is the end with the ports `ports`: its own, and the other side's."""
    return bool(connection.raddr) and (connection.laddr[1], connection.raddr[1]) == ports


def _holder_of(psutil, ports):
    """The pid of the process that holds that end, or None when the system does not say."""
    try:
        return next((c.pid for c in psutil.net_connections('tcp') if c.pid and _is_end(c, ports)), None)
    except (psutil.Error, OSError):
        return None


class Connection(http.client.HTTPConnection):
    """An HTTPConnection to 127.0.0.1 that sends nothing before the server is known to be ours.
    `own()` gives the OwnServer of that moment."""

    def __init__(self, host, port=None, *, own, **kwargs):
        super().__init__(host, port, **kwargs)
        self._own = own

    def connect(self):
        super().connect()
        try:
            limit = self.sock.gettimeout()
            self._own().check(self.sock, ACCEPT_WAIT_S if limit is None else min(limit, ACCEPT_WAIT_S))
        except BaseException:
            self.close()
            raise


def urlopen_for(own):
    """An `urlopen` whose connections are such ones. It uses no proxy (#157)."""
    class Handler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(Connection, req, own=own)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), Handler()).open
