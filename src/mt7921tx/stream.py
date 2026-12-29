# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Samples from a file or another program, as laps for the player, while they are still being made.

A process of its own reads them from a file, a pipe or a local network connection, changes the rate, and keeps a store in shared memory
full. The process that feeds the adapter takes a lap at a time from there and never waits: if the store is empty it sends silence and
counts it. The other program is slowed down by the full store, so it needs no clock of its own.
"""
import ctypes
from functools import cache
from hashlib import sha256
from importlib import resources
import json
from multiprocessing import resource_tracker, shared_memory
import os
import queue
import socket
import subprocess
import sys
import threading
import time

import numpy as np

from . import generator, native, regs, samples
from .player import USUAL
from .realtime import hurry

LAP, PHASES = regs.LAP, 512
SIDE, POINTS = 64, 1024                              # input values on each side of an output (more if the rate goes down)
WRITTEN, TAKEN, OVER, CUT, STOP, FAILED = range(6)   # laps written, laps taken, the source has ended, values cut off, please stop, an error
HEAD = 64                                            # numbers before the laps' sums
IDLE, TAIL = 1., 2                                   # seconds of silence after which a source counts as gone, silent laps at the end
STEP, READ = .01, 1 << 16                            # seconds between two corrections of the frequency, at most. Bytes read at once
# How the frequency of the measured adapter falls while it sends: seconds after the start, millionths to add. From three plays of a minute
# at 2416 MHz, which differed by up to 0.14. It warms up (inferred). Relative to one second after the start
WARMING = ((0, -.07), (1, 0), (2, .16), (3, .36), (4, .56), (5, .75), (6, .93), (8, 1.26), (10, 1.58), (12, 1.85), (15, 2.19), (20, 2.72),
           (25, 3.13), (30, 3.46), (35, 3.77), (40, 4.03), (45, 4.24), (50, 4.42), (55, 4.58), (59, 4.71))
# The images whose player has the times in data/player_timing.txt (firmware/images.json: current, without-tones, player-only)
TIMED = ('e7f1e85eb5a55863084a2356762502faf1e810fb13436699163a74329db813db', 'a356fa093089cbf811f4b6afbfc15b3eefe81d1d812ec7c85cd529cf8e6b84b4',
         '304b0309cbe8e381396391856f3a1b988a33e030f1b1e99b64653973cc1a1402')


@cache
def _native():
    p, n, f, d = ctypes.c_void_p, ctypes.c_long, ctypes.c_float, ctypes.c_double
    return native.declare(native.library('convert'), 'convert_', {
        'new': (p, p, ctypes.c_int, d, d, f, f, f), 'free': (None, p), 'turn': (None, p, d), 'pace': (None, p, d), 'late': (ctypes.c_int, p, p, n),
        'run': (n, p, p, n, p, n, p), 'sum': (ctypes.c_uint64, p, n), 'put': (None, p, ctypes.c_int64), 'get': (ctypes.c_int64, p)})


def is_timed(image, period):
    """Is it known when each value leaves, with this image and at this rate?"""
    return sha256(image).hexdigest() in TIMED and period == USUAL


def timing():
    """How late the values of a lap leave, and the switches between them, in nanoseconds."""
    data = resources.files(__package__) / 'data'
    return tuple(np.loadtxt((data / f'player_{name}.txt').read_text().splitlines()).ravel() for name in ('timing', 'switches'))


@cache
def _filter(old, new):
    """The filter of samples.resample(flat=True) between the input values: PHASES + 1 rows, and values per row."""
    taps = 2 * int(np.ceil(SIDE * max(1, old / new) / 4)) * 4
    edge, places = min(old, new) / 2, PHASES * taps
    f = (np.arange(POINTS) + .5) / POINTS * edge
    keep = np.cos(np.pi / 2 * np.clip((f / edge - 1 + samples.EDGE) / samples.EDGE, 0, 1)) ** 2 / np.sinc(f / new)
    t = np.arange(places + 1) / PHASES - taps / 2    # in input values
    h = np.empty(places + 1)
    for a in range(0, len(t), 4096):
        h[a:a + 4096] = np.cos(2 * np.pi * np.outer(t[a:a + 4096], f / old)) @ keep
    h *= 2 * edge / old / POINTS * np.kaiser(places + 1, 6)
    # Row n, value i belongs to an input value (i - taps / 2 + 1) - n / PHASES away from the output
    at = (np.arange(taps) + 1) * PHASES - np.arange(PHASES + 1)[:, None]
    return h[at].astype(np.float32), taps


class Switches:
    """Cancels late switches from one value to the next, by changing the values around them.

    If the switch into a value comes late by x, the old value lasts longer. That adds a short pulse of (old - new) times x, half a value
    before the new value's middle. Values can only change as a whole, but within the signal's band a sum of them makes the same pulse.
    Nothing is added beyond 0.475 of the rate."""
    REACH, HOLD = 24, 64                             # values

    def __init__(self, late, period):
        f = (np.arange(400) + .5) / 800              # of the rate of values, up to half of it
        keep = np.cos(np.pi / 2 * np.clip((f - .43) / .045, 0, 1)) ** 2 / np.sinc(f)
        k = np.arange(-self.REACH, self.REACH)
        self.pulse = np.cos(2 * np.pi * np.outer(k + .5, f)) @ keep / 400 * np.hanning(2 * self.REACH + 1)[:-1]
        self.late = np.asarray(late).reshape(LAP, 1) * 1e-9 * regs.TICKS / period        # as a part of a value's time
        self.kept, self.start, self.ahead = np.empty(0, np.uint32), True, None

    @staticmethod
    def _parts(words):
        return np.stack([((words >> s & 0xfff).astype(np.int32) ^ 0x800) - 0x800 for s in (0, 16)], 1)

    def __call__(self, words):
        """The words as far as what comes after them is known."""
        x = np.concatenate((self.kept, words))
        if self.start and len(x):
            x, self.start = np.concatenate((np.full(self.HOLD, x[0], np.uint32), x)), False
        done, hold, sent = [], self.HOLD, x.copy()   # x: as the converter made them. sent: changed
        if self.ahead is not None:
            sent[:len(self.ahead)] = self.ahead
        a = 0
        while len(x) - a >= LAP + 2 * hold:
            part, out = x[a:a + LAP + 2 * hold], sent[a:a + LAP + 2 * hold]
            step = np.diff(self._parts(part[hold - 1:hold + LAP]).astype(np.float64), axis=0) * self.late
            near = slice(hold - self.REACH, hold + LAP + self.REACH - 1)
            change = np.stack([np.convolve(step[:, k], self.pulse) for k in (0, 1)], 1)
            new = np.clip(self._parts(out[near]) + np.rint(change).astype(np.int32), (-2048, -1024), 1024) & 0xfff
            out[near] = (new[:, 0] | new[:, 1] << 16).astype(np.uint32)
            done.append(out[hold if a == 0 and self.ahead is None else 0:LAP].copy())
            a += LAP
        if a:
            self.ahead = sent[a:a + 2 * hold].copy()
        self.kept = x[a:]
        return np.concatenate(done) if done else np.empty(0, np.uint32)

    def rest(self):
        x = self.kept.copy()
        if self.ahead is None:
            return x[self.HOLD:]
        x[:len(self.ahead)] = self.ahead
        return x


class Behind:
    """How many seconds the chip's clock is behind after so many seconds of sending, as the same crystal gives clock and frequency.

    Worked out beforehand, as nothing may ask for memory during a play. warm: how much of WARMING, 0 for none."""
    def __init__(self, warm=1., step=.25, most=70):
        t = np.arange(0, most + step, step)
        slow = np.interp(t, *zip(*WARMING)) * warm * 1e-6
        self.step, self.table = step, np.concatenate(([0], np.cumsum((slow[1:] + slow[:-1]) / 2 * step))).tolist()

    def __call__(self, seconds):
        at = min(max(seconds, 0) / self.step, len(self.table) - 1.001)
        i = int(at)
        return self.table[i] + (at - i) * (self.table[i + 1] - self.table[i])


class Converter:
    """What samples.values() and samples.words() do, piece by piece. 1.0 is full strength, and everything above it is cut off and counted.

    late: from `timing`. Each value is then worked out for the moment at which it really leaves."""
    def __init__(self, old, period, shift=0., mhz=2437, ppm=0., offset=generator.NULL, level=0., warm=0., late=None):
        new = regs.TICKS / period
        if not samples.LEAST_LEVEL <= level <= 0 or not 1000 <= old <= 10e6:
            raise ValueError('a level from -40 to 0 dB, and 1,000 to 10 million values per second')
        strength = samples.room(offset) * 10 ** (level / 20)
        rows, self.taps = _filter(old, new)
        self.silent = generator.word(round(offset.real), round(offset.imag))
        self.cut, self.ratio = ctypes.c_long(0), new / old
        self.old, self.new, self.mhz, self.ppm, self.warm, self.made = old, new, mhz, ppm, warm, 0
        self.hz, self.timed = shift + mhz * ppm, late is not None
        self.state = _native().convert_new(rows.ctypes.data, self.taps, old / new, 2 * np.pi * self.hz / new, strength, offset.real, offset.imag)
        if not self.state:
            raise ValueError('these rates are too far apart')
        if self.timed:
            late = np.ascontiguousarray(late, float) * 1e-9 * old
            if late.shape != (LAP,) or not np.all(np.abs(late) < .99) or not _native().convert_late(self.state, late.ctypes.data, LAP):
                raise ValueError('one time for each value of a lap, less than one input value')

    def __call__(self, x):
        x = np.ascontiguousarray(x, np.complex64)
        if not self.warm and not self.timed:
            return self._run(x)
        # The pace of the values is wrong by as much as the frequency, as one crystal gives both. That counts once the times are exact
        n, out = max(1, int(STEP * self.new / self.ratio)), [np.empty(0, np.uint32)]
        for i in range(0, len(x), n):
            more = np.interp(self.made / self.new, *zip(*WARMING)) * self.warm
            _native().convert_turn(self.state, 2 * np.pi * (self.hz + more * self.mhz) / self.new)
            if self.timed:
                _native().convert_pace(self.state, self.old / self.new / (1 - (self.ppm + more) * 1e-6))
            out.append(self._run(x[i:i + n]))
            self.made += len(out[-1])
        return np.concatenate(out)

    def _run(self, x):
        out = np.empty(int((len(x) + 1) * self.ratio * 1.0001) + 4, np.uint32)
        made = _native().convert_run(self.state, x.ctypes.data, len(x), out.ctypes.data, len(out), ctypes.byref(self.cut))
        if made < 0:
            raise RuntimeError('more values than expected')
        return out[:made]

    def rest(self):
        """What the filter still holds."""
        return self(np.zeros(self.taps // 2 + self.timed, np.complex64))

    def __del__(self):
        if getattr(self, 'state', None):
            _native().convert_free(self.state)


def _shared(name, size):
    """Shared memory that only the process that made it takes away again."""
    if sys.version_info >= (3, 13):
        return shared_memory.SharedMemory(name, create=name is None, size=size, track=name is None)
    memory = shared_memory.SharedMemory(name, create=name is None, size=size)
    if name:
        resource_tracker.unregister(memory._name, 'shared_memory')
    return memory


class Store:
    """The laps ready to play, in memory that two processes share."""
    def __init__(self, laps, name=None):
        self.memory, self.laps, self.mine = _shared(name, 8 * (HEAD + laps) + 4 * LAP * laps), laps, name is None
        self.head = np.frombuffer(self.memory.buf, np.int64, HEAD)
        self.sums = np.frombuffer(self.memory.buf, np.uint64, laps, 8 * HEAD)
        self.words = np.frombuffer(self.memory.buf, np.uint32, laps * LAP, 8 * (HEAD + laps)).reshape(laps, LAP)
        self.at = self.head.ctypes.data

    def get(self, what):
        return _native().convert_get(self.at + 8 * what)

    def put(self, what, value):
        _native().convert_put(self.at + 8 * what, value)

    def ready(self):
        return self.get(WRITTEN) - self.get(TAKEN)

    def close(self):
        self.head = self.sums = self.words = None
        self.memory.close()
        if self.mine:
            self.memory.unlink()


class Source:
    """The feeder's side: a lap whenever it asks, without waiting and without asking the system for memory."""
    endless = True

    def __init__(self, store, silent, seconds, rate, mark=regs.MARK_IQ):
        self.store, self.silent, self.mark, self.most = store, silent, mark, max(8, int(seconds * rate / LAP))
        self.quiet, self.now = np.full(LAP, silent, np.uint32), np.zeros(LAP, np.uint32)
        self.bytes = memoryview(self.now).cast('B')
        self.sums = np.zeros(self.most + 1, np.uint64)       # of each lap sent
        self.sent = self.missed = self.gaps = self.row = 0
        self.idle, self.left, self.why, self.least = int(IDLE * rate / LAP), None, None, store.laps

    def finish(self, why):
        if self.left is None:
            self.left, self.why = min(TAIL, self.most - self.sent), why

    def stop(self, *_):
        self.store.put(STOP, 1)

    def wait(self, alive=lambda: True, seconds=600.):
        """Until the store is full, or holds all there is. `alive`: does the converter still run?"""
        store, end = self.store, time.monotonic() + seconds
        while True:
            there = alive()
            if store.ready() >= store.laps or store.get(OVER):
                break
            if not there:
                raise RuntimeError('the converter ended before it began')
            if time.monotonic() > end:
                raise RuntimeError('nothing came from the other program')
            time.sleep(.002)
        if store.get(FAILED) or not store.ready():
            raise RuntimeError('the other program sent nothing, or the converter failed')

    def first(self, laps):
        """What fills the shared memory in the adapter before the start."""
        return b''.join(self.lap().tobytes() for _ in range(laps))

    def lap(self):
        """The next lap with its mark, or None when it is over."""
        store = self.store
        if self.left is None and self.sent >= self.most - TAIL:
            self.finish('the time is up')
        if self.left is None and store.get(STOP):
            self.finish('stopped')
        words = self.quiet
        if self.left is None:
            over = store.get(OVER)                   # before looking for laps: none comes after it
            taken = int(store.head[TAKEN])
            ready = store.get(WRITTEN) - taken
            if ready:
                words, self.row = store.words[taken % store.laps], 0
                self.least = self.least if over else min(self.least, ready)     # at the end it runs empty anyway
            elif over:
                self.finish('the source has ended')
            else:
                self.missed, self.gaps, self.row = self.missed + 1, self.gaps + (not self.row), self.row + 1
                if self.row >= self.idle:
                    self.finish('nothing came from the source')
        if self.left is not None:
            if not self.left:
                return None
            self.left -= 1
        np.bitwise_or(words, self.mark if self.sent % 2 else 0, out=self.now)
        self.sums[self.sent] = self.silent * LAP if words is self.quiet else store.sums[taken % store.laps]
        if words is not self.quiet:
            store.put(TAKEN, taken + 1)
        self.sent += 1
        return self.bytes

    def total(self, played):
        """The sum of the first words. It ends within the silence at the end."""
        whole, more = divmod(played, LAP)
        return (sum(int(x) for x in self.sums[:whole]) + more * self.silent) & 0xffffffff

    def memory(self):
        """What has to stay in memory during a play."""
        return [self.store.words, self.now]

    def report(self):
        return {'laps_sent': self.sent, 'laps_missed': self.missed, 'gaps': self.gaps, 'least_laps_ready': self.least, 'ended': self.why,
                'values_cut_off': self.store.get(CUT)}


def _tone(hz, rate=1e6):
    """A steady tone at `rate`, as bytes of cf32, without an end. A little below full strength, as the filter lifts the outer frequencies."""
    made = 0

    def read(n):
        nonlocal made
        at, made = np.arange(made, made + n // 8), made + n // 8
        return (.8 * np.exp(2j * np.pi * ((hz / rate * at) % 1))).astype(np.complex64).tobytes()
    return read


def incoming(source):
    """A function that waits for bytes, b'' at the end.

    `source`: - for standard input, tcp:PORT, fd:NUMBER, tone:HZ (cf32 at 1 million per second), or a file or named pipe."""
    if source == '-':
        return lambda n: os.read(0, n)
    if source.startswith('tone:'):
        return _tone(float(source[5:]))
    if source.startswith('fd:'):
        f = int(source[3:])
        return lambda n: os.read(f, n)
    if source.startswith('tcp:'):
        with socket.create_server(('127.0.0.1', int(source[4:]))) as server:       # only for programs on this computer
            print(f'waiting for a program on 127.0.0.1 port {server.getsockname()[1]}', file=sys.stderr, flush=True)
            link, _ = server.accept()
        return link.recv
    f = os.open(source, os.O_RDONLY)
    return lambda n: os.read(f, n)


def fill(store, read, kind, convert, parent=None, switches=None, gain=1.):
    """Until the source ends: read, convert, and put whole laps into the store."""
    change = switches or (lambda words: words)
    size, rest = 2 * np.dtype(samples.KINDS[kind]).itemsize, b''
    lap, filled, written = np.empty(LAP, np.uint32), 0, 0

    def room():
        while written - store.get(TAKEN) >= store.laps:
            if store.get(STOP) or (parent and os.getppid() != parent):
                return False
            time.sleep(.0005)
        return not store.get(STOP)

    def put(words):
        nonlocal filled, written
        while len(words):
            n = min(len(words), LAP - filled)
            lap[filled:filled + n], words, filled = words[:n], words[n:], filled + n
            if filled == LAP:
                if not room():
                    return False
                store.words[written % store.laps], filled = lap, 0
                store.sums[written % store.laps] = _native().convert_sum(lap.ctypes.data, LAP)
                written += 1
                store.put(CUT, convert.cut.value)
                store.put(WRITTEN, written)
        return True

    # Converting and the rest take about 40 and 25 % of the time at 5.3 million values per second. Side by side, a busy computer matters less
    made, failed, over = queue.Queue(1), [], threading.Event()

    def work():
        nonlocal rest
        try:
            hurry()
            while not over.is_set() and (data := read(READ)):
                data = rest + data
                whole = len(data) // size * size
                rest, x = data[whole:], samples.numbers(data[:whole], kind)
                made.put(convert(x if gain == 1 else x * np.float32(gain)))
        except BaseException as e:
            failed.append(e)
        made.put(None)
    hurry()
    threading.Thread(target=work, daemon=True).start()
    while (words := made.get()) is not None:
        if not put(change(words)):
            over.set()                               # the thread may still wait for the source or for room: it ends with the program
            return
    if failed:
        raise failed[0]
    if put(change(convert.rest())) and (not switches or put(switches.rest())) and filled:
        put(np.full(LAP - filled, convert.silent, np.uint32))


class Live:
    """The converter's process and the feeder's Source, for as long as this is open."""
    def __init__(self, source, kind, rate, image, seconds=30., store=.5, period=USUAL, shift=0., mhz=2437, ppm=0., offset=generator.NULL, level=0.,
                 warm=1., gain=1., exact=True):
        new = regs.TICKS / period
        exact = exact and is_timed(image, period)
        convert = {'old': rate, 'period': period, 'shift': shift, 'mhz': mhz, 'ppm': ppm, 'offset': [offset.real, offset.imag], 'level': level, 'warm': warm}
        silent = Converter(**{**convert, 'offset': offset}).silent               # raises if something is outside the limits
        self.store = Store(int(store * new / LAP) + 1)
        self.source = Source(self.store, silent, seconds, new)
        self.lag = Behind(warm) if exact else None
        options = {'laps': self.store.laps, 'source': source, 'kind': kind, 'gain': gain, 'exact': exact, 'convert': convert}
        try:                                         # of its own, so that neither Python's lock nor its memory holds up the one that feeds the adapter
            self.child = subprocess.Popen([sys.executable, '-m', __spec__.name, self.store.memory.name, json.dumps(options)], start_new_session=True,
                                          stdin=None if source == '-' else subprocess.DEVNULL, pass_fds=[int(source[3:])] if source.startswith('fd:') else ())
        except BaseException:
            self.free()
            raise

    def __enter__(self):
        return self

    def wait(self):
        self.source.wait(lambda: self.child.poll() is None)

    def __exit__(self, *_):
        self.store.put(STOP, 1)
        try:
            self.child.wait(1)
        except subprocess.TimeoutExpired:            # it may still wait for the other program
            self.child.kill()
            self.child.wait()
        self.free()

    def free(self):
        self.source.store = self.source.now = self.source.bytes = None
        self.store.close()


def main(name, options):
    o = json.loads(options)
    store = Store(o['laps'], name)
    try:
        c = o['convert']
        late, switches = timing() if o['exact'] else (None, None)
        convert = Converter(**{**c, 'offset': complex(*c['offset'])}, late=late)
        fill(store, incoming(o['source']), o['kind'], convert, os.getppid(), Switches(switches, c['period']) if o['exact'] else None, o['gain'])
    except BaseException:
        store.put(FAILED, 1)
        raise
    finally:
        store.put(OVER, 1)
        store.close()


if __name__ == '__main__':
    main(*sys.argv[1:])
