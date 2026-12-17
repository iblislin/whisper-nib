# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Our connection to the Wayland compositor, kept open for the life of the program on a thread of its
own: a selection we set is handed over whenever another program asks for it, and a virtual keyboard
has to stay (docs/research/wayland-input.md, "Two lessons").

`Compositor` can be asked from any thread. Every request runs on the connection's thread. A request
that fails is made once more over a new connection (the compositor may have been restarted); what
fails twice in a row, or is not offered here, raises, and the caller takes its next way.
"""
import os
import queue
import select
import threading

from whisperwriter.wayland import data_control, virtual_keys, wire

# The longest any request keeps its caller waiting (s); each wait inside has a shorter limit.
CALL_TIMEOUT_S = 4.0


class Unsupported(wire.Refused):
    """This compositor does not offer the protocol."""


class _Desk:
    """What one connection has: made on its thread, used only there."""

    def __init__(self, client):
        self.client = client
        self._clipboard = self._keys = None
        if 'wl_seat' in client.globals:
            if data_control.offered(client.globals):
                self._clipboard = data_control.DataControl(client)
            if virtual_keys.INTERFACE in client.globals:
                self._keys = virtual_keys.VirtualKeys(client)
                try:
                    self._keys.prepare()        # early: see "it stays" in virtual_keys.py
                except wire.Refused:
                    pass                        # no keyboard yet; asked again before each paste

    @property
    def clipboard(self):
        if self._clipboard is None:
            raise Unsupported('data-control')
        return self._clipboard

    @property
    def keys(self):
        if self._keys is None:
            raise Unsupported('virtual-keyboard')
        return self._keys


class _Request:
    def __init__(self, function):
        self.function, self.result, self.error = function, None, None
        self.done, self.given_up = threading.Event(), False


class _Connection:
    def __init__(self, path):
        self._requests, self._closed = queue.SimpleQueue(), False
        self._wakes, self._wake = os.pipe()
        self._guard = threading.Lock()          # over _closed and the life of _wake
        self.thread = threading.Thread(target=self._run, args=(path,), daemon=True, name='wayland')
        self.thread.start()

    def call(self, function):
        request = _Request(function)
        with self._guard:
            if self._closed:
                raise ConnectionError('the connection to the compositor is closed')
            self._requests.put(request)
            os.write(self._wake, b'.')
        if not request.done.wait(CALL_TIMEOUT_S):
            request.given_up = True             # it must not be carried out later
            raise TimeoutError('the compositor does not answer')
        if request.error is not None:
            raise request.error
        return request.result

    def close(self):
        with self._guard:
            if not self._closed:
                self._requests.put(None)
                os.write(self._wake, b'.')

    def _run(self, path):
        client, error = None, ConnectionError('the connection to the compositor was closed')
        try:
            client = wire.Client(path)
            desk = _Desk(client)
            while self._serve(client, desk):
                pass
        except Exception as fault:      # every fault ends the connection; compositor.py opens another
            error = fault
        with self._guard:
            self._closed = True
            os.close(self._wake)
            os.close(self._wakes)
        if client is not None:
            client.close()
        while not self._requests.empty():
            request = self._requests.get()
            if request is not None:
                request.error = error
                request.done.set()

    def _serve(self, client, desk):
        """One turn: an event of the compositor or a request of ours. False: close."""
        ready = select.select([client, self._wakes], [], [])[0]
        if client in ready:
            client.pump(0)
        if self._wakes in ready:
            os.read(self._wakes, 1)
            request = self._requests.get()
            if request is None:
                return False
            if not request.given_up:
                try:
                    request.result = request.function(desk)
                except wire.Refused as refusal:
                    request.error = refusal
                except Exception as fault:
                    request.error = fault
                    raise
                finally:
                    request.done.set()
        return True


class Compositor:
    def __init__(self, path=None):
        self._path, self._guard, self._connection = path, threading.Lock(), None

    def open(self):
        """Connect now, without waiting for it."""
        with self._guard:
            if self._connection is None:
                self._connection = _Connection(self._path)
            return self._connection

    def close(self):
        with self._guard:
            connection, self._connection = self._connection, None
        if connection is not None:
            connection.close()
            connection.thread.join(CALL_TIMEOUT_S)

    def _drop(self, connection):
        connection.close()
        with self._guard:
            if self._connection is connection:
                self._connection = None

    def once(self, function):
        """`function(desk)` on the connection's thread."""
        connection = self.open()
        try:
            return connection.call(function)
        except wire.Refused:
            raise
        except Exception:
            self._drop(connection)
            raise

    def twice(self, function):
        """once(), and once more over a new connection when that failed."""
        try:
            return self.once(function)
        except wire.Refused:
            raise
        except Exception:
            return self.once(function)

    # -- the clipboard -------------------------------------------------------------------------

    def read_selections(self, selections=data_control.BOTH):
        return self.twice(lambda desk: desk.clipboard.read(selections))

    def set_text(self, text):
        """`text` on both selections."""
        content = data_control.text_content(text)
        self.twice(lambda desk: desk.clipboard.set(dict.fromkeys(data_control.BOTH, content)))

    def restore(self, contents):
        # not a second time: over a new connection nothing is ours, so nothing would be put back
        self.once(lambda desk: desk.clipboard.restore(contents))

    # -- the keys ------------------------------------------------------------------------------

    def prepare_keys(self):
        """Before the text is put in place: a connection that has to be replaced here would take
        the selections with it."""
        self.twice(lambda desk: desk.keys.prepare())

    def press(self, chord):
        # once: nobody knows how much of a failed chord arrived
        self.once(lambda desk: desk.keys.press(chord))
