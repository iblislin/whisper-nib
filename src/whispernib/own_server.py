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
is waited for while our server listens on that port. When it does not, the connection is somebody else's:
the process of another user, or of a container, has no name there either.
"""
import http.client
import os
import socket
import time
import urllib.request

ACCEPT_WAIT_S = 30.0        # at most, when the request itself may take longer (a computer that stalls)
LOOK_AGAIN_S, LOOK_AGAIN_MAX_S = 0.002, 0.1
# Linux: before all processes are read, our server's own rows are read again, after each of these. That is 15 ms
# of pauses; with the four looks themselves (about 6 ms each on a busy computer) all processes are read, and
# NotOurServer or OwnerUnknown said, up to about 40 ms later than without them.
# 7 of 100 looks came before the accept, and reading every process then cost 63 ms (#465); one more look of our
# own was enough in each of 45 such looks of 300.
SOON_PAUSES_S = (0.001, 0.002, 0.004, 0.008)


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
        self._given_up = False

    def give_up(self):
        """The server is stopped: whoever waits in check(), on another thread, stops waiting."""
        self._given_up = True

    def check(self, sock, wait_s):
        """Return when our server holds the other end of `sock`, a connected TCP socket.

        Raises:
            NotOurServer: another process holds it, or our server does not listen there.
            OwnerUnknown: our server listens there, but did not take it within `wait_s`.
            ConnectionError: our server has ended, or was given up.
        """
        import psutil       # here: the start of the program does not wait for it
        ends = sock.getpeername()[:2], sock.getsockname()[:2]
        port = ends[0][1]
        until = time.monotonic() + wait_s
        pause = LOOK_AGAIN_S
        # only Linux is known to name no process before the accept
        soon = list(SOON_PAUSES_S) if psutil.LINUX else []
        while True:
            if self._given_up or self._proc.poll() is not None:
                raise ConnectionError('whisper-server has ended')
            rows = ()
            try:
                # net_connections() reads whoever has the pid now: is_running() compares the start time too
                if self._holder is not None and not self._holder.is_running():
                    self._holder = None
                holder = self._holder or psutil.Process(self._proc.pid)
                rows = holder.net_connections('tcp')
                if any(_is_end(c, ends) for c in rows):
                    same = holder.is_running()      # it was so while its rows were read
                    # Our own pid is kept for us until poll() (here or on another thread) has reaped it
                    if self._proc.poll() is not None:
                        raise ConnectionError('whisper-server has ended')
                    if same:
                        self._holder = holder
                        return
                    self._holder, rows = None, ()
            except psutil.Error:
                self._holder = None
            # It listens there, by the rows just read: the connection may only not be accepted yet. A script
            # that started the server has no such row (and at the first connection its child is not known).
            left = until - time.monotonic()
            if soon and left > 0 and any(c.status == psutil.CONN_LISTEN and c.laddr[1] == port for c in rows):
                time.sleep(min(soon.pop(0), left))
                continue
            pid = _holder_of(psutil, ends)
            if pid:
                self._holder = self._ours(psutil, pid)
                if self._holder is None:
                    raise NotOurServer(f'another program answers on port {port}')
                if self._proc.poll() is not None:       # reaped meanwhile: its pid may be another program's
                    raise ConnectionError('whisper-server has ended')
                return
            if not self._listens(psutil, port):
                raise NotOurServer(f'another program answers on port {port}')
            if time.monotonic() >= until:
                raise OwnerUnknown(f'the system does not say which program answers on port {port}')
            time.sleep(pause)
            pause = min(2 * pause, LOOK_AGAIN_MAX_S)

    def end_children(self):
        """Ask the processes to end that our server's process started, and return them (psutil.Process)."""
        import psutil
        # Once reaped, its pid may be another program's, whose children these would be; ours are then nobody's
        # children by that pid. (On Windows the Popen handle keeps the pid from being used again.)
        if psutil.POSIX and self._proc.poll() is not None:
            return []
        # psutil reads every process to find children (45 ms on Linux); the default server has none
        if psutil.LINUX and not _has_children(self._proc.pid):
            return []
        try:
            children = psutil.Process(self._proc.pid).children(recursive=True)
        except psutil.Error:
            return []
        for process in children:
            try:
                process.terminate()
            except psutil.Error:
                pass
        return children

    def _listens(self, psutil, port):
        """Whether our server or a child of it listens on `port`; True too when the system does not say.
        A connection that nobody accepted yet waits at the program that listens, so one that waits
        elsewhere is not ours. That needs no time limit: a server that still loads its model does not
        listen, and nothing connects."""
        try:
            family = [psutil.Process(self._proc.pid)]
            family += family[0].children(recursive=True)
            return any(c.status == psutil.CONN_LISTEN and c.laddr[1] == port
                       for process in family for c in process.net_connections('tcp'))
        except psutil.Error:
            return True

    def _ours(self, psutil, pid):
        """The process `pid` when it is our server or a descendant of it, else None."""
        try:
            process = psutil.Process(pid)
            if pid == self._proc.pid or any(p.pid == self._proc.pid for p in process.parents()):
                return process
        except psutil.Error:
            pass
        return None


def _has_children(pid):
    """Linux: whether process `pid` has a child now, by the lists of its own threads only. True too when the
    system does not give them (a kernel without CONFIG_PROC_CHILDREN, a thread that ends meanwhile)."""
    try:
        for thread in os.listdir(f'/proc/{pid}/task'):
            with open(f'/proc/{pid}/task/{thread}/children', 'rb') as f:
                if f.read().strip():
                    return True
    except OSError:
        return True
    return False


def end_for_good(processes, wait_s, kill_wait_s):
    """Kill those of `processes`, which were asked to end, that still run after `wait_s`, and return those
    that run `kill_wait_s` later too. psutil compares the start time before it signals, so a pid that
    another program has by then is left alone."""
    import psutil
    left = psutil.wait_procs(processes, timeout=wait_s)[1]
    for process in left:
        try:
            process.kill()
        except psutil.Error:
            pass
    return psutil.wait_procs(left, timeout=kill_wait_s)[1]


def _is_end(connection, ends):
    """Whether `connection` is the one between `ends`, (address, port) of its own side and of the other one. The
    ports alone do not say it: this computer has more than one address."""
    def plain(end):         # (a server that listens on IPv6 as well has its IPv4 connections in that form)
        return end[0].removeprefix('::ffff:'), end[1]
    return bool(connection.raddr) and (plain(connection.laddr), plain(connection.raddr)) == tuple(map(plain, ends))


def _holder_of(psutil, ends):
    """The pid of the process that holds that end, or None when the system does not say."""
    try:
        return next((c.pid for c in psutil.net_connections('tcp') if c.pid and _is_end(c, ends)), None)
    except (psutil.Error, OSError):
        return None


def answers(port):
    """Whether somebody listens on `port` of this computer. Nothing is sent."""
    try:
        socket.create_connection(('127.0.0.1', port), timeout=1.0).close()
        return True
    except OSError:
        return False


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
