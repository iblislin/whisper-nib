# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A compositor for the tests of `whisperwriter.wayland`: it listens on a real socket and knows the
data-control and the virtual-keyboard protocol as far as the program uses them, and it closes the
connection with an error on a request that makes no sense, as the real ones do.

`Replay` plays the compositor's half of a conversation recorded on a real one instead.
"""
import os
import select
import socket
import struct
import tempfile
import threading
from array import array

DATA_CONTROL = 'ext_data_control_manager_v1'
VIRTUAL_KEYBOARD = 'zwp_virtual_keyboard_manager_v1'
KEYMAP = b'a keymap\0'


def words(*numbers):
    return struct.pack(f'={len(numbers)}I', *numbers)


def text(value):
    data = value.encode() + b'\0'
    return words(len(data)) + data + bytes(-len(data) % 4)


def event(target, opcode, body=b''):
    return words(target, (8 + len(body)) << 16 | opcode) + body


def send_with_fds(sock, data, fds):
    sock.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array('i', fds))] if fds else [])


class Listener:
    """A socket in a folder of its own; `_serve(sock)` runs on a thread for each connection."""

    def __init__(self):
        self._folder = tempfile.TemporaryDirectory(prefix='fw-')
        self.path = os.path.join(self._folder.name, 'wayland-9')
        self._server = socket.socket(socket.AF_UNIX)
        self._server.bind(self.path)
        self._server.listen()
        self.connections, self.faults, self._threads = 0, [], []
        self._accepting = threading.Thread(target=self._accept, daemon=True)
        self._accepting.start()

    def _accept(self):
        while True:
            try:
                sock, _address = self._server.accept()
            except OSError:
                return
            self.connections += 1
            thread = threading.Thread(target=self._guarded, args=(sock,), daemon=True)
            self._threads.append(thread)
            thread.start()

    def _guarded(self, sock):
        try:
            self._serve(sock)
        except Exception as error:  # noqa: BLE001 -- the test looks at `faults`
            self.faults.append(repr(error))
        finally:
            sock.close()

    def close(self):
        self._server.shutdown(socket.SHUT_RDWR)     # close() alone does not end accept()
        self._server.close()
        for thread in (self._accepting, *self._threads):
            thread.join(10)
        self._folder.cleanup()


class FakeCompositor(Listener):
    def __init__(self, interfaces=(DATA_CONTROL, VIRTUAL_KEYBOARD), has_keyboard=True, kwin=False,
                 answers=True):
        self.interfaces = {'wl_seat': 9, **dict.fromkeys(interfaces, 1)}
        self.has_keyboard, self.answers = has_keyboard, answers
        self.kwin = kwin                    # says `cancelled` twice
        self.copied = {'clipboard': {}, 'primary': {}}      # what "other programs" hold
        self.owner = {'clipboard': None, 'primary': None}   # our client's source, if it has it
        self.keys, self.keymaps = [], []
        self.asked = []                     # MIME types our client asked other programs for
        self.lock, self.client = threading.RLock(), None
        super().__init__()

    # -- what a test does ----------------------------------------------------------------------

    def user_copies(self, which, content):
        with self.lock:
            self.copied[which] = content
            if self.client:
                self.client.take_over(which)
                self.client.offer(which)

    def paste(self, which='clipboard', name='text/plain;charset=utf-8'):
        """What another program gets when it pastes `which`."""
        with self.lock:
            source = self.owner[which]
            if source is None:
                return self.copied[which].get(name)
            here, there = os.pipe()
            self.client.send(event(source, 0, text(name)), [there])
            os.close(there)
        with open(here, 'rb') as pipe:
            if not select.select([pipe], [], [], 10)[0]:
                raise AssertionError('the program does not hand its selection over')
            return pipe.read()

    def hang_up(self):
        with self.lock:
            self.client.sock.shutdown(socket.SHUT_RDWR)

    def _serve(self, sock):
        client = _Peer(self, sock)
        with self.lock:
            self.client = client
            self.owner = dict.fromkeys(self.owner)
        try:
            client.run()
        finally:
            with self.lock:
                if self.client is client:
                    self.client, self.owner = None, dict.fromkeys(self.owner)


class _Peer:
    """One connected program."""

    def __init__(self, server, sock):
        self.server, self.sock, self.fds = server, sock, []
        self.kinds, self.highest = {1: 'display'}, 1        # the program's objects
        self.offers = {}                    # ours -> the selection they are for
        self.sources = {}                   # source -> its MIME types
        self.device, self.next_offer = None, 0xff000000

    def send(self, data, fds=()):
        send_with_fds(self.sock, data, list(fds))

    def run(self):
        buffer = b''
        while True:
            data, extra, _flags, _address = self.sock.recvmsg(65536, socket.CMSG_SPACE(28 * 4))
            if not data:
                return
            for _level, _kind, value in extra:
                got = array('i')
                got.frombytes(value)
                self.fds += got
            buffer += data
            while len(buffer) >= 8 and len(buffer) >= struct.unpack_from('=I', buffer, 4)[0] >> 16:
                target, word = struct.unpack_from('=II', buffer)
                body, buffer = buffer[8:word >> 16], buffer[word >> 16:]
                with self.server.lock:
                    if not self.request(target, word & 0xffff, body):
                        self.send(event(1, 0, words(target, 0) + text('that makes no sense')))
                        return

    def new(self, number, kind):
        # libwayland's rule: a number that was free again, or the next one
        assert number not in self.kinds and number <= self.highest + 1, 'a wrong new id'
        self.kinds[number], self.highest = kind, max(self.highest, number)

    def deleted(self, number):
        del self.kinds[number]
        self.send(event(1, 1, words(number)))

    def request(self, target, opcode, body):
        """Carry one request out; a false answer is a protocol error."""
        server, kind = self.server, self.kinds.get(target) or ('offer' if target in self.offers else None)
        number = struct.unpack_from('=I', body)[0] if len(body) >= 4 else None
        if kind == 'display' and opcode == 0:
            self.new(number, 'callback')
            if server.answers:
                self.send(event(number, 0, words(0)))
                self.deleted(number)
        elif kind == 'display':
            self.new(number, 'registry')
            for name, (interface, version) in enumerate(server.interfaces.items(), 1):
                self.send(event(number, 0, words(name) + text(interface) + words(version)))
        elif kind == 'registry':
            new = struct.unpack_from('=I', body, len(body) - 4)[0]
            interface = list(server.interfaces)[number - 1]
            self.new(new, interface)
            if interface == 'wl_seat':
                self.send(event(new, 0, words(2 if server.has_keyboard else 1)))
        elif kind == 'wl_seat' and opcode == 1 and server.has_keyboard:
            self.new(number, 'keyboard')
            self.give_keymap(number)
        elif kind == DATA_CONTROL and opcode == 0:
            self.new(number, 'source')
            self.sources[number] = []
        elif kind == DATA_CONTROL and opcode == 1:
            self.new(number, 'device')
            self.device = number
            for which in server.copied:
                self.offer(which)
        elif kind == 'source' and opcode == 0:
            self.sources[target].append(body[4:3 + number].decode())
        elif kind == 'source' and opcode == 1:
            self.deleted(target)
        elif kind == 'device' and opcode in (0, 2):
            which = 'clipboard' if opcode == 0 else 'primary'
            self.take_over(which)
            if number:
                server.owner[which] = number
            else:                           # the program empties the selection
                server.copied[which] = {}
            self.offer(which)
        elif kind == 'offer' and opcode == 0:
            name, fd = body[4:3 + number].decode(), self.fds.pop(0)
            server.asked.append(name)
            with open(fd, 'wb') as pipe:
                pipe.write(server.copied[self.offers[target]][name])
        elif kind == 'offer' and opcode == 1:
            del self.offers[target]
        elif kind == VIRTUAL_KEYBOARD:
            self.new(struct.unpack_from('=I', body, 4)[0], 'virtual keyboard')
        elif kind == 'virtual keyboard' and opcode == 0:
            fd = self.fds.pop(0)
            server.keymaps.append(os.pread(fd, struct.unpack_from('=I', body, 4)[0], 0))
            os.close(fd)
        elif kind == 'virtual keyboard' and server.keymaps:
            server.keys.append(('key', *struct.unpack('=II', body[4:])) if opcode == 1
                               else ('modifiers', *struct.unpack('=IIII', body)))
        else:
            return False
        return True

    def give_keymap(self, keyboard, keymap=KEYMAP):
        with tempfile.TemporaryFile() as file:
            file.write(keymap)
            file.flush()
            self.send(event(keyboard, 0, words(1, len(keymap))), [file.fileno()])

    def take_over(self, which):
        """Whoever has the selection loses it."""
        source, self.server.owner[which] = self.server.owner[which], None
        if source is not None:
            self.send(event(source, 1) * (2 if self.server.kwin else 1))

    def offer(self, which):
        """Tell the program what the selection holds now."""
        source = self.server.owner[which]
        names = self.sources[source] if source is not None else list(self.server.copied[which])
        offer = 0
        if names:
            offer, self.next_offer = self.next_offer, self.next_offer + 1
            self.offers[offer] = which
            self.send(event(self.device, 0, words(offer))
                      + b''.join(event(offer, 0, text(name)) for name in names))
        self.send(event(self.device, 1 if which == 'clipboard' else 3, words(offer)))


class Replay(Listener):
    """`lines`: [direction, bytes in hex, file descriptors with them]; '>' is what the program sent.
    Each of its messages has to be the recorded one; then comes the recorded answer. A descriptor
    of the program is one it wants a selection written to; ours are the keymap, then pipes, whose
    other ends are in `received` as the texts that came out."""

    def __init__(self, lines, copied):
        self.lines, self.copied, self.received, self.done = lines, list(copied), [], False
        self.at = -1                        # the line that is being sent or waited for
        super().__init__()

    def _serve(self, sock):
        keymap_given, pipes = False, []
        for self.at, (direction, recorded, fds) in enumerate(self.lines):
            data = bytes.fromhex(recorded)
            if direction == '>':
                got, extra = b'', []
                while len(got) < len(data):
                    part, more, _flags, _address = sock.recvmsg(len(data) - len(got), 64)
                    if not part:
                        raise AssertionError('the program hung up')
                    got, extra = got + part, extra + more
                if got != data:
                    raise AssertionError(f'sent {got.hex()}, recorded {data.hex()}')
                for _level, _kind, value in extra:
                    (fd,) = struct.unpack('=i', value)
                    with open(fd, 'wb') as pipe:
                        if len(data) > 16:      # `receive`; the other one is our keymap
                            pipe.write(self.copied.pop(0))
            elif not fds:
                sock.sendall(data)
            elif not keymap_given and data[8:12] == words(1):
                with tempfile.TemporaryFile() as file:
                    file.write(bytes(struct.unpack_from('=I', data, 12)[0]))
                    file.flush()
                    send_with_fds(sock, data, [file.fileno()])
                keymap_given = True
            else:
                here, there = os.pipe()
                send_with_fds(sock, data, [there])
                os.close(there)
                pipes.append(here)
        for here in pipes:
            with open(here, 'rb') as pipe:
                self.received.append(pipe.read())
        self.done = True
