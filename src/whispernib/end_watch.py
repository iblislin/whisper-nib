# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Say where the program stands when its end by SIGTERM takes too long (#318), just before the limit
(sigterm.LIMIT_S) ends it. Linux only. Two witnesses, because the end has two parts:

- a thread of Python: the Python stacks of all threads. It needs the GIL, so it says nothing when C code
  keeps that, or when the interpreter's last clean-up has begun. Not faulthandler's own timer
  (`dump_traceback_later`): that C thread reads the other threads without the GIL, and one that ended just
  then crashed the program (#532: SIGSEGV in pthread_getname_np, Python 3.14.10).
- a watcher, this file run by a small Python of its own: the C stacks of all threads, read from /proc.
  Nothing in the hanging process has to work for that: no Python, no GIL. So it also sees what runs
  after Python is gone (the exit functions and destructors of C libraries). From source only: the
  AppImage has no Python that could run a file.

The watcher is not a fork: a copy shares the memory, so every page that the clean-up writes to is
copied first, and a usual end took 0.2 s longer (measured with 0.4 s). The small Python costs about
15 ms, on a slow and busy computer 80 ms.

There is no unwinder here: a "C stack" is every word of the stack that is an address behind a call
instruction. So a line can be left over from an earlier call. The offsets can be given to addr2line.
Only names of functions and files are written, never data.

The watcher ends when the process ends (its end of the pipe closes), so a usual end prints nothing.
"""
import bisect
import os
import select
import signal
import struct
import sys
import threading
import time

_PR_SET_PTRACER = 0x59616d61
_STACK_BYTES = 64 * 1024
_MAIN_LINES, _OTHER_LINES, _THREADS = 48, 12, 64
_SHT_SYMTAB, _SHT_DYNSYM, _STT_FUNC = 2, 11, 2


# -- in the program ---------------------------------------------------------------------------------

def start(after_s, limit_s):
    """Watch this process from now on: `after_s` seconds from now, if it still lives, the stacks go to
    sys.stderr. Any thread. `limit_s`: when the process will be ended; the watcher never lives much
    longer. Raises nothing: the end of the program goes before."""
    if not sys.platform.startswith('linux'):
        return
    say_at = time.monotonic() + after_s     # one clock for the whole computer
    try:
        # a number of its own: the clean-up may close sys.stderr's
        out = os.dup(sys.stderr.fileno())
    except (AttributeError, OSError, ValueError):
        return
    try:
        threading.Thread(target=_say_python, args=(after_s, out), name='end-watch', daemon=True).start()
    except RuntimeError:        # the interpreter ends already
        pass
    if getattr(sys, 'frozen', False):
        return
    try:
        _start_watcher(out, say_at + 0.1, limit_s + 1)      # after the Python stacks, not among them
    except Exception as e:  # noqa: BLE001 -- see above
        print(f'The end is not watched: {type(e).__name__}')


def _say_python(after_s, out):
    import faulthandler
    time.sleep(after_s)
    faulthandler.dump_traceback(file=out)       # all threads; this one holds the GIL meanwhile


def _start_watcher(out, say_at, limit_s):
    import ctypes
    reader, _writer = os.pipe()         # `_writer` stays open for as long as this process lives
    watcher = os.posix_spawn(
        sys.executable, [sys.executable, '-I', '-S', os.path.abspath(__file__), str(os.getpid()), str(say_at),
                         str(limit_s)],
        os.environ, file_actions=[(os.POSIX_SPAWN_DUP2, reader, 0), (os.POSIX_SPAWN_DUP2, out, 2)],
        setsigmask=(signal.SIGTERM,))   # systemd sends it to every process of the service
    os.close(reader)
    # Where Yama guards processes, only a parent may look into another one, and the watcher is a child.
    ctypes.CDLL(None).prctl(_PR_SET_PTRACER, ctypes.c_ulong(watcher), 0, 0, 0)


# -- in the watcher ---------------------------------------------------------------------------------

def main(pid, say_at, limit_s):
    signal.alarm(int(limit_s) + 1)
    # what a C library left open in the program must not stay open here
    os.closerange(3, os.sysconf('SC_OPEN_MAX'))
    waiting = select.poll()
    waiting.register(0, select.POLLIN)
    if not waiting.poll(max(0, say_at - time.monotonic()) * 1000):
        for line in _threads(pid):
            os.write(2, (line + '\n').encode('utf-8', 'replace'))


def _read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return f.read().strip()
    except OSError:
        return ''


def _threads(pid):
    yield f'The end of process {pid} hangs. Its threads in C code (a line may be left over from an earlier call):'
    code = []                           # (start, end, offset in the file, path) of what can be run
    for line in _read(f'/proc/{pid}/maps').splitlines():
        span, mode, offset, _device, _inode, *path = line.split(maxsplit=5)
        if 'x' in mode and path and path[0].startswith('/'):
            begin, end = (int(x, 16) for x in span.split('-'))
            code.append((begin, end, int(offset, 16), path[0]))
    try:
        memory = os.open(f'/proc/{pid}/mem', os.O_RDONLY)
    except OSError as e:
        yield f'  no look at the stacks: {e.strerror}'
        memory = None
    symbols = {}
    threads = sorted(map(int, os.listdir(f'/proc/{pid}/task')), key=lambda tid: (tid != pid, tid))
    for tid in threads[:_THREADS]:
        task = f'/proc/{pid}/task/{tid}'
        # "running", or: number, six arguments, stack pointer, program counter
        where = _read(f'{task}/syscall').split()
        state = f'waits in {_read(f"{task}/wchan")}' if len(where) > 2 else 'runs'
        yield f'Thread {tid} ({_read(f"{task}/comm")}) {state}'
        if memory is not None and len(where) > 2:
            limit = _MAIN_LINES if tid == pid else _OTHER_LINES
            yield from _stack(memory, code, symbols, int(where[-2], 16), int(where[-1], 16), limit)
    if len(threads) > _THREADS:
        yield f'and {len(threads) - _THREADS} more threads'


def _stack(memory, code, symbols, sp, pc, limit):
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
        begin, _end, offset, path = found
        place = address - begin + offset
        if path not in symbols:
            try:
                symbols[path] = _functions(path)
            except (OSError, ValueError, struct.error):     # deleted by an update, or no ELF file
                symbols[path] = []
        # (one less: a call that never returns is the last thing in its function)
        nearest = bisect.bisect_right(symbols[path], (place - 1, sys.maxsize, '')) - 1
        name = ''
        if nearest >= 0:
            start_, size, symbol = symbols[path][nearest]
            if place - 1 < start_ + size:       # else in a function that the file does not name
                name = f' {symbol}+{place - start_:#x}'
        yield f'  {os.path.basename(path)}+{place:#x}{name}'
        limit -= 1
        if not limit:
            return


def _behind_a_call(memory, address):
    if os.uname().machine != 'x86_64':
        return True
    try:
        before = os.pread(memory, 7, address - 7)
    except OSError:
        return False
    # call rel32, or call through a register or memory (ff /2, two to seven bytes)
    return len(before) == 7 and (before[2] == 0xe8 or any(
        before[-n] == 0xff and before[-n + 1] >> 3 & 7 == 2 for n in range(2, 8)))


def _functions(path):
    """[(offset in the file, size, name)] of the functions that a 64-bit ELF file names, sorted."""
    with open(path, 'rb') as f:
        def read(offset, size):
            f.seek(offset)
            return f.read(size)
        head = read(0, 64)
        if head[:6] != b'\x7fELF\x02\x01':
            return []
        segments_at, sections_at = struct.unpack_from('<QQ', head, 32)
        _size, segments, _size, sections = struct.unpack_from('<4H', head, 54)
        loaded = []                     # (address, offset, size) of the segments
        for kind, _flags, offset, address, _p, size, _m, _a in struct.iter_unpack(
                '<IIQQQQQQ', read(segments_at, 56 * segments)):
            if kind == 1:
                loaded.append((address, offset, size))
        table = list(struct.iter_unpack('<IIQQQQIIQQ', read(sections_at, 64 * sections)))
        found = []
        for _name, kind, _flags, _address, offset, size, link, *_rest in table:
            if kind not in (_SHT_SYMTAB, _SHT_DYNSYM):
                continue
            names = read(table[link][4], table[link][5])
            for name, info, _other, section, value, size_ in struct.iter_unpack('<IBBHQQ', read(offset, size)):
                if info & 15 != _STT_FUNC or not section:
                    continue
                for address, start_, length in loaded:
                    if address <= value < address + length:
                        text = names[name:names.index(b'\0', name)].decode('ascii', 'replace')
                        found.append((value - address + start_, size_, text))
                        break
    return sorted(found)


if __name__ == '__main__':
    main(int(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3]))
