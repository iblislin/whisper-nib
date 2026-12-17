# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Wayland wire protocol with the standard library alone: enough for data_control.py and
virtual_keys.py. The format is in the Wayland book, "Wire Protocol and Model of Operation":
a message is the object's id, then size << 16 | opcode, then the arguments in 32-bit words of the
host's byte order; file descriptors travel beside the bytes.

`Client` is one connection and belongs to one thread (compositor.py has that thread).
"""
import os
import select
import socket
import struct
import time
from array import array

# The longest wait (s) for an answer of the compositor, which normally comes in under a millisecond.
ANSWER_TIMEOUT_S = 1.0

DISPLAY = 1                         # wl_display is always object 1
_SYNC, _GET_REGISTRY = 0, 1         # its requests
_ERROR, _DELETE_ID = 0, 1           # its events
_SERVER_IDS = 0xff000000            # objects from here on were made by the compositor


def uint(*numbers):
    return struct.pack(f'={len(numbers)}I', *numbers)


def string(text):
    data = text.encode() + b'\0'
    return uint(len(data)) + data + bytes(-len(data) % 4)


def read_uint(body, at=0):
    return struct.unpack_from('=I', body, at)[0]


def read_string(body, at=0):
    """(the string at `at`, where the next argument starts)."""
    size = read_uint(body, at)
    return body[at + 4:at + 3 + size].decode('utf-8', 'replace'), at + 4 + size + (-size % 4)


def socket_path(environ=None):
    """Where the compositor listens. Raises KeyError when the environment does not say."""
    environ = os.environ if environ is None else environ
    # (an absolute WAYLAND_DISPLAY replaces the folder)
    return os.path.join(environ['XDG_RUNTIME_DIR'], environ.get('WAYLAND_DISPLAY') or 'wayland-0')


class Refused(Exception):
    """A request that cannot be done now or here, while the connection is fine."""


class ProtocolError(Exception):
    """The compositor refused a request; it closes the connection after that."""


class Client:
    """Requests out, events handed to the object they are for."""

    def __init__(self, path=None):
        self.sock = socket.socket(socket.AF_UNIX)
        try:
            self.sock.settimeout(ANSWER_TIMEOUT_S)
            self.sock.connect(path or socket_path())
            self.buffer, self.fds = b'', []     # fds: received, taken by the handler of their event
            self.last_id, self.free_ids = DISPLAY, []
            self.handlers = {DISPLAY: self._on_display}
            self.globals = {}                   # interface -> (name, version)
            self.registry = self.new_id(self._on_registry)
            self.send(DISPLAY, _GET_REGISTRY, uint(self.registry))
            self.sync()
        except BaseException:
            self.sock.close()
            raise

    def fileno(self):
        return self.sock.fileno()

    def close(self):
        self.sock.close()
        while self.fds:
            os.close(self.fds.pop())

    def new_id(self, handler=None):
        """The id of a new object. `handler(opcode, body)` gets its events."""
        if self.free_ids:
            number = self.free_ids.pop()
        else:
            self.last_id += 1       # the compositor accepts the next number only
            number = self.last_id
        self.handlers[number] = handler
        return number

    def forget(self, number):
        """After the destroy request of an object the compositor made; for ours `delete_id` comes."""
        if number >= _SERVER_IDS:
            self.handlers.pop(number, None)

    def send(self, target, opcode, body=b'', fd=None):
        data = uint(target, (8 + len(body)) << 16 | opcode) + body
        extra = [] if fd is None else [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array('i', [fd]))]
        sent = self.sock.sendmsg([data], extra)
        if sent < len(data):
            self.sock.sendall(data[sent:])

    def pump(self, seconds):
        """Read and dispatch what comes within `seconds`; returns whether anything came."""
        if not select.select([self.sock], [], [], max(0, seconds))[0]:
            return False
        data, extra, _flags, _address = self.sock.recvmsg(
            65536, socket.CMSG_SPACE(28 * array('i').itemsize), socket.MSG_CMSG_CLOEXEC)
        for _level, _kind, value in extra:
            got = array('i')
            got.frombytes(value[:len(value) - len(value) % got.itemsize])
            self.fds += got
        if not data:
            raise ConnectionError('the compositor closed the connection')
        self.buffer += data
        while len(self.buffer) >= 8:
            target, word = read_uint(self.buffer), read_uint(self.buffer, 4)
            size = word >> 16
            if size < 8:
                raise ProtocolError(f'a message of {size} bytes')
            if len(self.buffer) < size:
                break
            body, self.buffer = self.buffer[8:size], self.buffer[size:]
            handler = self.handlers.get(target)
            if handler:
                handler(word & 0xffff, body)
        return True

    def sync(self):
        """Returns when the compositor has handled every request sent so far."""
        done = []
        self.send(DISPLAY, _SYNC, uint(self.new_id(lambda _opcode, _body: done.append(True))))
        deadline = time.monotonic() + ANSWER_TIMEOUT_S
        while not done:
            if not self.pump(deadline - time.monotonic()):
                raise TimeoutError('no answer from the compositor')

    def bind(self, interface, version, handler=None):
        """The id of a global, in `version` or the older one the compositor has. KeyError: none."""
        name, offered = self.globals[interface]
        number = self.new_id(handler)
        self.send(self.registry, 0,
                  uint(name) + string(interface) + uint(min(version, offered), number))
        return number

    def _on_display(self, opcode, body):
        if opcode == _ERROR:
            message, _end = read_string(body, 8)
            raise ProtocolError(f'object {read_uint(body)}, code {read_uint(body, 4)}: {message}')
        if opcode == _DELETE_ID:
            number = read_uint(body)
            self.handlers.pop(number, None)
            self.free_ids.append(number)

    def _on_registry(self, opcode, body):
        if opcode == 0:         # global (1 is global_remove: nothing we use goes away alone)
            interface, at = read_string(body, 4)
            self.globals.setdefault(interface, (read_uint(body), read_uint(body, at)))
