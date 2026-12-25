# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Say where the program stands when its end by SIGTERM takes too long (#318), just before the limit
(sigterm.LIMIT_S) ends it. Linux only. Two witnesses, because the end has two parts:

- faulthandler's timer, a C thread: the Python stacks of all threads. The interpreter's last clean-up
  switches it off, after the atexit functions, the wait for threads and most destructors.
- a copy of this process (fork), which waits: the C stacks of all threads, from the kernel's view of the
  process. Nothing in the hanging process has to work for that: no Python, no GIL. So it also sees what
  runs after Python is gone (the exit functions and destructors of C libraries).

There are no debug symbols and no unwinder here: a "C stack" is every word of the stack that is an
address behind a call instruction. So a line can be left over from an earlier call. The offsets can be
given to addr2line. Only names of functions and files are written, never data.

The copy ends when the process ends (its end of the pipe closes), so a normal end prints nothing. It
closes every file it has inherited at once: a lock or a socket must not live longer than the program.
"""
import ctypes
import faulthandler
import os
import platform
import select
import signal
import struct
import sys

_PR_SET_PTRACER = 0x59616d61
_STACK_BYTES = 64 * 1024
_MAIN_LINES, _OTHER_LINES, _THREADS = 48, 12, 64


class _DlInfo(ctypes.Structure):
    _fields_ = [('file', ctypes.c_char_p), ('base', ctypes.c_void_p),
                ('symbol', ctypes.c_char_p), ('address', ctypes.c_void_p)]


def start(after_s, limit_s):
    """Watch this process from now on: `after_s` seconds from now, if it still lives, the stacks go to
    sys.stderr. Any thread. `limit_s`: when the process will be ended; the copy never lives much longer.
    Raises nothing: the end of the program goes before."""
    if not sys.platform.startswith('linux'):
        return
    try:
        # a number of its own: the clean-up may close sys.stderr's
        out = os.dup(sys.stderr.fileno())
    except (AttributeError, OSError, ValueError):
        return
    try:
        faulthandler.dump_traceback_later(after_s, file=out)
    except (OSError, RuntimeError, ValueError):
        pass
    try:
        _start_copy(out, after_s + 0.1, limit_s + 1)     # after the Python stacks, not among them
    except Exception as e:  # noqa: BLE001 -- see above
        print(f'The end is not watched: {type(e).__name__}')


def _start_copy(out, after_s, limit_s):
    libc = ctypes.CDLL(None)            # made here: the copy should load nothing
    libc.dladdr.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DlInfo)]
    watched = os.getpid()
    reader, _writer = os.pipe()         # `_writer` stays open for as long as this process lives
    copy = os.fork()
    if copy:
        os.close(reader)
        # Where Yama guards processes, only a parent may look into another one, and the copy is a child.
        libc.prctl(_PR_SET_PTRACER, ctypes.c_ulong(copy), 0, 0, 0)
        return
    try:
        signal.set_wakeup_fd(-1)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.alarm(int(limit_s) + 1)
        low, high = sorted((reader, out))
        os.closerange(0, low)
        os.closerange(low + 1, high)
        os.closerange(high + 1, os.sysconf('SC_OPEN_MAX'))
        waiting = select.poll()
        waiting.register(reader, select.POLLIN)
        if not waiting.poll(after_s * 1000):
            for line in _threads(watched, libc):
                os.write(out, (line + '\n').encode('utf-8', 'replace'))
    finally:
        os._exit(0)


def _read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return ''


def _threads(pid, libc):
    yield f'The end of process {pid} hangs. Its threads in C code (a line may be left over from an earlier call):'
    code = []                           # (start, end, offset in the file, file) of what can be run
    for line in _read(f'/proc/{pid}/maps').splitlines():
        span, mode, offset, _device, _inode, *name = line.split(maxsplit=5)
        if 'x' in mode and name and name[0].startswith('/'):
            begin, end = (int(x, 16) for x in span.split('-'))
            code.append((begin, end, int(offset, 16), os.path.basename(name[0])))
    try:
        memory = os.open(f'/proc/{pid}/mem', os.O_RDONLY)
    except OSError as e:
        yield f'  no look at the stacks: {e.strerror}'
        memory = None
    threads = sorted(map(int, os.listdir(f'/proc/{pid}/task')), key=lambda tid: (tid != pid, tid))
    for tid in threads[:_THREADS]:
        task = f'/proc/{pid}/task/{tid}'
        # "running", or: number, six arguments, stack pointer, program counter
        where = _read(f'{task}/syscall').split()
        state = f'waits in {_read(f"{task}/wchan")}' if len(where) > 2 else 'runs'
        yield f'Thread {tid} ({_read(f"{task}/comm")}) {state}'
        if memory is not None and len(where) > 2:
            limit = _MAIN_LINES if tid == pid else _OTHER_LINES
            yield from _stack(memory, code, libc, int(where[-2], 16), int(where[-1], 16), limit)
    if len(threads) > _THREADS:
        yield f'and {len(threads) - _THREADS} more threads'


def _stack(memory, code, libc, sp, pc, limit):
    data = b''
    while len(data) < _STACK_BYTES:     # by pages: the stack may end before
        try:
            piece = os.pread(memory, 4096 - (sp + len(data)) % 4096, sp + len(data))
        except OSError:
            break
        if not piece:
            break
        data += piece
    words = struct.unpack(f'={len(data) // 8}Q', data[:len(data) // 8 * 8])
    for address in (pc, *words):
        found = next((c for c in code if c[0] <= address < c[1]), None)
        if found is None or (address != pc and not _behind_a_call(memory, address)):
            continue
        begin, _end, offset, name = found
        info, symbol = _DlInfo(), ''
        if libc.dladdr(address, ctypes.byref(info)) and info.symbol:
            symbol = f' {info.symbol.decode("ascii", "replace")}+{address - info.address:#x}'
        yield f'  {name}+{address - begin + offset:#x}{symbol}'
        limit -= 1
        if not limit:
            return


def _behind_a_call(memory, address):
    if platform.machine() != 'x86_64':
        return True
    try:
        before = os.pread(memory, 7, address - 7)
    except OSError:
        return False
    # call rel32, or call through a register or memory (ff /2, two to seven bytes)
    return len(before) == 7 and (before[2] == 0xe8 or any(
        before[-n] == 0xff and before[-n + 1] >> 3 & 7 == 2 for n in range(2, 8)))
