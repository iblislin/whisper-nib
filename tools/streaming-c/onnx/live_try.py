#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71: try the streaming model (blockcausal1) live from the microphone, outside the app, on ONNX
Runtime. A small window with Start / Stop and Copy: while Start is pressed the default microphone is
read at 16 kHz, and every 2 s of sound one step of the app's rule runs (pad1-e, local agreement:
ortstream.Piece). Final text is drawn in the normal colour, provisional text in grey; the last step
time is shown, with a warning when a step took longer than the 2 s of sound it covers.

  live_try.py [--model DIR] [--ep webgpu|cpu] [--backend D3D12|Vulkan] [--wav FILE [--fast] [--quit]]

The model folder is an export.py / quantize.py folder (default: models/bc1-q8 next to this file, the
int8 weights of docs/research/streaming-onnx.md section 8). The EP is WebGPU (onnxruntime-ep-webgpu;
on Windows its D3D12 backend); when it cannot be used the window says so and the CPU runs instead.

--wav feeds a 16 kHz mono 16-bit file through the same path as the microphone (in real time, or as
fast as the steps allow with --fast) and presses Stop when it ends; --quit then prints the text and
the step times and exits. With QT_QPA_PLATFORM=offscreen no window is shown (how it is tested).
Nothing is recorded unless Start is pressed; the sound is never written anywhere.

Threads: the model loads and every step runs on worker threads that touch no Qt object; they put
events in a queue that the window reads on a timer (.claude/rules/pyside-pitfalls.md rule 3).
A take longer than 30 s is cut into pieces by the app's causal rule (whisper_stream.closes and
quiet_cut, copied here so the folder needs nothing of the app; tests/test_live_try.py checks they
are the same).
"""
import argparse
import functools
import logging
import os
import queue
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ortstream as osr  # noqa: E402

log = logging.getLogger('live_try')

SAMPLE_RATE = osr.SAMPLE_RATE
CUT_AFTER = 24.0                        # whisper_stream.CUT_AFTER
STEP_BUDGET_S = osr.CHUNK / osr.FPS     # one step per 2 s of sound
PACKET_S = 0.1                          # seconds of sound per microphone / file packet
_FINISH = object()


def closes(k, cut_after=CUT_AFTER):
    """whisper_stream.closes: step k closes the piece instead of decoding it."""
    return osr.need(k) >= cut_after + 2.0 or osr.need(k) > 29.5


def quiet_cut(x, k, cut_after=CUT_AFTER):
    """whisper_stream.quiet_cut: the middle of the quietest 100 ms between cut_after and need(k)."""
    lo, hi, w = int(cut_after * SAMPLE_RATE), min(len(x), int(round(osr.need(k) * SAMPLE_RATE))), SAMPLE_RATE // 10
    region = x[lo:hi]
    energy = [float(np.mean(region[i:i + w] ** 2)) for i in range(0, max(1, len(region) - w + 1), w)]
    return lo + int(np.argmin(energy)) * w + w // 2


# -- the model ---------------------------------------------------------------------------------

def open_runner(model, ep='webgpu', backend=None, inplace=False):
    """(runner, description, note), warmed up. note is '' on the requested EP, else why the CPU runs.
    A GPU that fails the warm-up counts as unusable too: a WebGPU device that is lost (seen with too
    little GPU memory left, and with the in-place cache on D3D12) fails every later step as well."""
    import onnxruntime as ort
    import bench
    note = ''
    if ep == 'webgpu':
        r = None
        try:
            name = 'WebGpuExecutionProvider'
            so = ort.SessionOptions()
            if name in ort.get_available_providers():          # a build with WebGPU inside
                r = osr.Runner(model, 'webgpu', session_options=so, inplace=inplace)
                what = 'WebGPU'
            else:
                name = bench.register_plugin('webgpu')
                devs = sorted((d for d in ort.get_ep_devices() if d.ep_name == name), key=bench.software_adapter)
                if not devs:
                    raise RuntimeError('WebGPU found no GPU')
                so.add_provider_for_devices(devs[:1], {'dawnBackendType': backend} if backend else {})
                on_device = bench.device_values_work('webgpu')
                r = osr.Runner(model, 'webgpu' if on_device else 'cpu', session_options=so,
                               keep_on_device=on_device, provider_override=[name], inplace=inplace)
                gpu = dict(devs[0].device.metadata).get('Description', '') or devs[0].device.vendor
                what = f'WebGPU {backend or ""} {gpu}'.replace('  ', ' ').strip()
            fell = bench.fallback('webgpu', r.active)
            if fell:
                raise RuntimeError(f'sessions on the CPU: {sorted(fell)}')
            warm_up(r)
            return r, what, ''
        except Exception as e:      # noqa: BLE001 -- any failure: say so and use the CPU
            log.exception('WebGPU could not be used')
            del r
            note = (f'WebGPU 無法使用（{str(e)[-160:]}）。若 WhisperNib 正在執行，顯示卡記憶體可能不夠：'
                    '請從系統匣結束 WhisperNib 後再開一次。現在改用 CPU：每一步會比 2 秒慢很多。')
    r = osr.Runner(model, 'cpu', inplace=inplace)
    warm_up(r)
    return r, 'CPU', note


def warm_up(r):
    """One live and one last step on silence, as the app does after loading (the first steps on a
    fresh GPU context are slow)."""
    silence = np.zeros(int(osr.need(2) * SAMPLE_RATE), np.float32)
    warm = osr.Piece(r)
    warm.step(silence[:int(osr.need(1) * SAMPLE_RATE)], 1, False)
    warm.step(silence, 2, True)


# -- one take ----------------------------------------------------------------------------------

class Take:
    """One Start..Stop on a worker thread: the app's step loop (whisper_stream.PreviewWorker._steps)
    plus, at Stop, one last step over what is left, so the text ends as the offline run's does.

    feed(float32 packet) and finish() may be called from any thread. Events go to `events`:
    ('text', final, provisional), ('step', seconds, last, behind_s), ('done', text, steps),
    ('error', message). behind_s: seconds of sound received but not yet stepped over."""

    def __init__(self, runner, events, cut_after=CUT_AFTER):
        self.r, self.events, self.cut_after = runner, events, cut_after
        self.q = queue.SimpleQueue()
        self.steps = []
        self._thread = threading.Thread(target=self._run, name='live-try-take', daemon=True)
        self._thread.start()

    def feed(self, packet):
        self.q.put(packet)

    def finish(self):
        self.q.put(_FINISH)

    def join(self, timeout=None):
        self._thread.join(timeout)

    def _run(self):
        try:
            self._loop()
        except Exception as e:      # noqa: BLE001 -- reported in the window and the log
            log.exception('a step failed')
            self.events.put(('error', f'{type(e).__name__}: {e}'))

    def _loop(self):
        piece, chunks, have, k, done = osr.Piece(self.r), [], 0, 1, ''
        while True:
            item, finishing = self.q.get(), False
            while True:                         # take everything already waiting
                if item is _FINISH:
                    finishing = True
                else:
                    chunks.append(item)
                    have += len(item)
                try:
                    item = self.q.get_nowait()
                except queue.Empty:
                    break
            x = np.concatenate(chunks) if chunks else np.zeros(0, np.float32)
            chunks = [x]
            while have >= osr.need(k) * SAMPLE_RATE:
                t = time.perf_counter()
                if closes(k, self.cut_after):
                    cut = quiet_cut(x, k, self.cut_after)
                    final, _ = piece.step(x[:cut], k, True)
                    done += final
                    x = x[cut:]
                    chunks, have, k, piece = [x], len(x), 1, osr.Piece(self.r)
                    shown, last, read = (done, ''), True, cut
                else:
                    upto = int(round(osr.need(k) * SAMPLE_RATE))
                    final, prov = piece.step(x[:upto], k, False)
                    k += 1
                    shown, last, read = (done + final, prov), False, upto
                self._stepped(t, last, (have - read) / SAMPLE_RATE, shown)
            if finishing:
                if have:
                    t = time.perf_counter()
                    final, _ = piece.step(x, k, True)
                    done += final
                    self._stepped(t, True, 0.0, (done, ''))
                self.events.put(('done', done, list(self.steps)))
                return

    def _stepped(self, t, last, behind, shown):
        sec = time.perf_counter() - t
        self.steps.append({'seconds': round(sec, 3), 'last': last})
        log.info('step %d: %.3f s%s, %.1f s of sound waiting', len(self.steps), sec, ' (last)' if last else '', behind)
        self.events.put(('step', sec, last, behind))
        self.events.put(('text',) + shown)


# -- sound sources -----------------------------------------------------------------------------

class Resampler:
    """Linear resampling of a stream given in packets, to SAMPLE_RATE: the packets together give
    the same samples as the whole signal resampled at once."""

    def __init__(self, rate):
        self.step = rate / SAMPLE_RATE      # input samples per output sample
        self.next = 0.0                     # position of the next output sample, in input samples
        self.seen = 0                       # input samples before `tail`
        self.tail = np.zeros(0, np.float32)

    def __call__(self, x):
        buf = np.concatenate([self.tail, x])
        end = self.seen + len(buf) - 1      # the last input position that can be interpolated
        n = int(np.floor((end - self.next) / self.step)) + 1 if end >= self.next else 0
        pos = self.next + self.step * np.arange(n)
        out = np.interp(pos - self.seen, np.arange(len(buf)), buf).astype(np.float32)
        self.next += self.step * n
        # input samples still needed: from floor(next), which may lie past this packet when downsampling
        keep = min(len(buf), int(np.floor(self.next)) - self.seen)
        self.seen += keep
        self.tail = buf[keep:]
        return out


class Microphone:
    """The default input device, mono, open only between Start and Stop. 16 kHz when the device
    takes it, else its own rate resampled to 16 kHz."""

    def __init__(self, sink, device=None):
        import sounddevice as sd
        try:
            self.stream = self._open(sd, device, SAMPLE_RATE, sink)
        except Exception:       # noqa: BLE001 -- e.g. a WASAPI device that takes only its own rate
            rate = int(sd.query_devices(device, 'input')['default_samplerate'])
            log.info('the microphone does not take %d Hz; recording at %d Hz and resampling', SAMPLE_RATE, rate)
            resample = Resampler(rate)
            self.stream = self._open(sd, device, rate, lambda x: sink(resample(x)))
        self.stream.start()

    @staticmethod
    def _open(sd, device, rate, sink):
        return sd.InputStream(samplerate=rate, channels=1, dtype='float32', device=device,
                              blocksize=int(PACKET_S * rate),
                              callback=lambda data, frames, t, status: sink(data[:, 0].copy()))

    def stop(self):
        self.stream.stop()
        self.stream.close()


class WavFile:
    """A file fed in packets of PACKET_S, in real time unless fast; on_end() when it is all sent."""

    def __init__(self, path, sink, on_end, fast=False):
        self.x, self.sink, self.on_end, self.fast = osr.read_wav(path), sink, on_end, fast
        self._stop = threading.Event()
        threading.Thread(target=self._feed, name='live-try-wav', daemon=True).start()

    def _feed(self):
        n, t0 = int(PACKET_S * SAMPLE_RATE), time.monotonic()
        for i in range(0, len(self.x), n):
            if not self.fast:
                time.sleep(max(0.0, t0 + (i + n) / SAMPLE_RATE - time.monotonic()))
            if self._stop.is_set():
                return
            self.sink(self.x[i:i + n])
        if not self._stop.is_set():
            self.on_end()

    def stop(self):
        self._stop.set()


# -- the window --------------------------------------------------------------------------------

def make_window(a):
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QFont, QGuiApplication
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout, QWidget

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.setWindowTitle('blockcausal1 即時試用（ONNX int8）')
            self.resize(760, 420)
            self.events = queue.SimpleQueue()
            self.runner = self.take = self.source = None
            self.final = self.prov = ''
            self.result = None
            layout = QVBoxLayout(self)
            row = QHBoxLayout()
            layout.addLayout(row)
            self.start_button = QPushButton('開始', self)
            self.copy_button = QPushButton('複製', self)
            self.start_button.setEnabled(False)
            row.addWidget(self.start_button)
            row.addWidget(self.copy_button)
            row.addStretch(1)
            self.ep_label = QLabel('載入模型中…', self)
            self.ep_label.setWordWrap(True)
            layout.addWidget(self.ep_label)
            self.text = QTextEdit(self)
            self.text.setReadOnly(True)
            font = QFont(self.text.font())
            font.setPointSizeF(font.pointSizeF() * 1.4)
            self.text.setFont(font)
            layout.addWidget(self.text, 1)
            self.step_label = QLabel('', self)
            self.step_label.setWordWrap(True)
            layout.addWidget(self.step_label)
            self.start_button.clicked.connect(self.toggle)
            self.copy_button.clicked.connect(
                lambda: QGuiApplication.clipboard().setText(self.final + self.prov))
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.poll)
            self.timer.start(50)
            threading.Thread(target=self._load, args=(a, self.events), name='live-try-load', daemon=True).start()

        @staticmethod
        def _load(a, events):
            """Worker: open the sessions and warm up; holds no widget."""
            try:
                t = time.perf_counter()
                r, what, note = open_runner(a.model, a.ep, a.backend, a.inplace)
                log.info('loaded on %s in %.1f s; sessions %s', what, time.perf_counter() - t, r.active)
                events.put(('loaded', r, what, note))
            except Exception as e:      # noqa: BLE001
                log.exception('the model could not be loaded')
                events.put(('error', f'模型載入失敗：{type(e).__name__}: {e}'))

        def toggle(self):
            if self.take is None:
                self.begin()
            else:
                self.end()

        def begin(self):
            self.final = self.prov = ''
            self.draw()
            self.take = Take(self.runner, self.events, a.cut_after)
            try:
                if a.wav:
                    # the file thread gets the queue's bound put, never a closure over the window
                    self.source = WavFile(a.wav, self.take.feed, functools.partial(self.events.put, ('wav-end',)),
                                          a.fast)
                else:
                    self.source = Microphone(self.take.feed, a.device)
            except Exception as e:      # noqa: BLE001
                log.exception('the sound source could not be opened')
                self.take.finish()
                self.step_label.setText(f'麥克風無法開啟：{e}')
                return
            log.info('take started (%s)', 'file' if a.wav else 'microphone')
            self.start_button.setText('停止')

        def end(self):
            if self.source is not None:
                self.source.stop()
                self.source = None
                self.take.finish()
                self.start_button.setText('整理最後一段…')
                self.start_button.setEnabled(False)

        def draw(self):
            from html import escape
            self.text.setHtml(f'<span>{escape(self.final)}</span>'
                              f'<span style="color:#8a8a8a">{escape(self.prov)}</span>')
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.maximum())

        def poll(self):
            while True:
                try:
                    ev = self.events.get_nowait()
                except queue.Empty:
                    return
                kind = ev[0]
                if kind == 'loaded':
                    self.runner = ev[1]
                    self.ep_label.setText(f'執行於：{ev[2]}' + (f'\n⚠ {ev[3]}' if ev[3] else ''))
                    if ev[3]:
                        self.ep_label.setStyleSheet('color:#b00000')
                    self.start_button.setEnabled(True)
                    if a.wav:
                        self.begin()
                elif kind == 'text':
                    self.final, self.prov = ev[1], ev[2]
                    self.draw()
                elif kind == 'step':
                    sec, last, behind = ev[1], ev[2], ev[3]
                    msg = f'上一步 {sec:.2f} 秒' + ('（最後一步）' if last else '')
                    if behind >= STEP_BUDGET_S:
                        msg += f'，還有 {behind:.1f} 秒的聲音在排隊'
                    if sec > STEP_BUDGET_S and not last:
                        msg = '⚠ ' + msg + '：比 2 秒的聲音還久，字會越來越慢出來'
                        self.step_label.setStyleSheet('color:#b00000')
                    else:
                        self.step_label.setStyleSheet('')
                    self.step_label.setText(msg)
                elif kind == 'wav-end':
                    self.end()
                elif kind == 'done':
                    self.take = None
                    self.start_button.setText('開始')
                    self.start_button.setEnabled(self.runner is not None)
                    log.info('take ended: %d steps, %d characters', len(ev[2]), len(ev[1]))
                    if a.quit:
                        self.result = (ev[1], ev[2])
                        self.close()
                elif kind == 'error':
                    self.step_label.setText(f'錯誤：{ev[1]}（詳情見 log 檔）')
                    self.step_label.setStyleSheet('color:#b00000')
                    if self.source is not None:
                        self.source.stop()
                        self.source = None
                    self.take = None
                    self.start_button.setText('開始')
                    self.start_button.setEnabled(self.runner is not None)
                    if a.quit:
                        self.result = ('', None)
                        self.close()

        def closeEvent(self, event):
            if self.source is not None:
                self.source.stop()
                self.source = None
            self.timer.stop()
            super().closeEvent(event)

    return Window()


def summary(steps):
    live = [s['seconds'] for s in steps if not s['last']]
    last = [s['seconds'] for s in steps if s['last']]
    out = f'steps: {len(steps)} ({len(live)} live)'
    if live:
        out += f'; live median {np.median(live):.3f} s, p90 {np.percentile(live, 90):.3f} s, max {max(live):.3f} s'
    if last:
        out += f'; last {max(last):.3f} s'
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().split('\n')[0])
    ap.add_argument('--model', default=os.path.join(HERE, 'models', 'bc1-q8'))
    ap.add_argument('--ep', default='webgpu', choices=['webgpu', 'cpu'])
    ap.add_argument('--backend', default='D3D12' if os.name == 'nt' else '',
                    help="WebGPU's backend: D3D12 or Vulkan (default: D3D12 on Windows, WebGPU's own choice elsewhere)")
    # In-place encoder cache (ortstream.Blocks): less GPU memory, but on Windows B (GTX 1650, WebGPU
    # D3D12) its first look-ahead call lost the device every time (int8 and int4), while the same int8
    # run without it, which takes more memory, was fine. So it is off on Windows.
    ap.add_argument('--inplace', action=argparse.BooleanOptionalAction, default=os.name != 'nt',
                    help='update the encoder cache in its own buffer (less GPU memory; default: on, '
                         'off on Windows)')
    ap.add_argument('--cut-after', type=float, default=CUT_AFTER)
    ap.add_argument('--device', default=None, help='sounddevice input device (number or name); default: the system one')
    ap.add_argument('--wav', default='', help='feed this 16 kHz mono 16-bit file instead of the microphone')
    ap.add_argument('--fast', action='store_true', help='with --wav: as fast as the steps allow')
    ap.add_argument('--quit', action='store_true', help='with --wav: print the text and step times, then exit')
    ap.add_argument('--log', default=os.path.join(HERE, 'live_try.log'))
    a = ap.parse_args(argv)
    if a.device is not None and a.device.isdigit():
        a.device = int(a.device)
    a.backend = a.backend or None
    logging.basicConfig(filename=a.log, level=logging.INFO, encoding='utf-8',
                        format='%(asctime)s %(levelname)s %(name)s %(message)s')
    log.info('start: %s; python %s; model %s', ' '.join(sys.argv[1:]), sys.version.split()[0], a.model)
    # started with pythonw (no console) there is no stderr: errors in the window's slots go to the log
    sys.excepthook = lambda *exc: log.error('uncaught exception', exc_info=exc)
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    w = make_window(a)
    w.show()
    code = app.exec()
    if a.quit and w.result is not None:
        text, steps = w.result
        if steps is None:
            print('FAILED; see', a.log)
            return 1
        print('TEXT:', text)
        print(summary(steps))
    return code


if __name__ == '__main__':
    sys.exit(main())
