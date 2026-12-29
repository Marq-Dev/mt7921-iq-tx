# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""One narrow signal anywhere within 39 MHz of the oscillator, put together from pieces of tones (docs/tone-hopping.md).

The player writes one word every 24 CPU cycles, 187.5 ns. For samples it goes to the generator's I/Q register, TONE_DC. Here it goes to its
control register, TONE_CTL, and each word is a short piece of a tone: bits [14:8] are the step, [22:20] the level, 6 dB each and 7 is off,
[17:16] = 3 is a rate of 160 MHz. The frequency is step x 160 MHz / 96.

Measured over a cable: a new word acts at once and the phase runs on from where it is, but a word with step 0 puts it to 0. With that a
recording differs from what `model` calculates by -37 dB within a channel.

`search` looks for the steps whose tones, one after the other, look like the wanted signal to a receiver: the error goes through a receiver's
filter, and the best ways are kept from word to word. tones.c does it some 25 times as fast as the Python here.

A word that comes late turns the phase of everything after it. A play that fits into the chip's ring has almost none. For longer ones `ticks`
says which words come late, and `search` allows for them."""
import ctypes
from functools import cache

import numpy as np

from . import native, player, regs

RATE, TICKS, TURN = 160e6, 30, 96                    # the generator's rate, how often it moves on within a word, positions in a turn
EVERY, REACH = TICKS / RATE, 39e6                    # seconds of a word, and how far from the oscillator a signal may be
OFF = 7                                              # the level at which nothing comes out
FIXED = 0xc0030000                                   # the bits that all words have in common: on, 160 MHz
SILENT = FIXED | OFF << 20
LEVEL = 2                                            # used for all tones so far, 12 dB below the strongest

# For streams, half bus clocks (3.125 ns): for each word that the copy engine copies, and for each one that is played. At the usual pace of
# 54 its accesses meet the player's at every ninth word, which then comes 12.5 ns late. At 48 that is every eighth, at 50 none
COPY, PLAYED = 50, 60
COPY_FROM = 4720                                     # from this place in a lap the next one is copied (firmware/include/player.inc)
STORED = 5                                           # laps in shared memory. While the last ones of a stream play, nothing more is loaded
LOAD, SOONER = 1900, 170                             # words that are played while a load comes, and between sending it and that
# How many ticks a word comes late, by its place in a lap: in laps in which the program prepares for a load, and in those after the last
# load. Measured with the image e7f1e85e and COPY, mean of two starts, which differed by one step of the generator (2 ticks) at 15 places
LATE = {
    0: (6, 6), 14: (6, 6), 4097: (0, 2), 4110: (6, 6), 4111: (2, 2), 4115: (4, 6), 4116: (2, 2), 4215: (8, 8), 4216: (6, 6), 4217: (0, 2),
    4218: (2, 2), 4315: (6, 6), 4316: (6, 6), 4317: (2, 0), 4318: (2, 2), 4415: (6, 6), 4416: (6, 4), 4418: (2, 2), 4515: (6, 4), 4516: (6, 2),
    4518: (2, 0), 4615: (6, 4), 4616: (2, 0), 4715: (4, 4), 4815: (2, 2), 4816: (2, 2), 4817: (2, 0), 4818: (2, 0), 4820: (4, 0), 4821: (2, 0),
    4920: (6, 0), 4921: (10, 0), 4922: (4, 0), 5021: (8, 0), 5022: (4, 0), 5024: (2, 0), 5121: (6, 0), 5122: (6, 0), 5124: (2, 0), 5221: (6, 0),
    5222: (4, 0), 5245: (4, 0), 5246: (6, 0), 5248: (2, 0), 5249: (6, 0), 5250: (2, 0), 5349: (10, 0), 5350: (10, 0), 5351: (4, 0), 5352: (2, 0),
    5449: (6, 0), 5450: (4, 0), 8192: (2, 2), 8206: (6, 6), 8207: (0, 2), 8211: (2, 2), 8212: (2, 0), 8214: (2, 0), 8215: (2, 0), 12288: (2, 0),
    12289: (2, 0), 12302: (6, 6), 12303: (2, 2), 16384: (2, 2), 16398: (6, 6), 16399: (2, 0)}


@cache
def _native():
    """tones.c, or None without a compiler."""
    p = ctypes.c_void_p
    try:
        return native.declare(native.library('tones'), 'tones_', {
            'new': (p, ctypes.c_int, ctypes.c_int, p, p, ctypes.c_int), 'free': (None, p),
            'go': (ctypes.c_long, p, ctypes.c_long, *[p] * 7, ctypes.c_int)})
    except FileNotFoundError:
        return None


def _filter(edge):
    """A receiver's filter, third order, for values that are held for a tick: state x A + value x B, out x C."""
    w = 2 * np.pi * edge / RATE
    m = np.zeros((4, 4))
    m[0, 0], m[0, 3], m[1, :3], m[2, 1] = -w, w, (w, -w, -w), w
    whole, part = np.eye(4), np.eye(4)
    for k in range(1, 12):
        part = part @ m / k
        whole = whole + part
    return whole[:3, :3], whole[:3, 3], np.array([0, 0, 1.])


def _lengths(lasts, count):
    """Of each word, and where it begins. None: all the same."""
    lasts = np.full(count, TICKS) if lasts is None else np.asarray(lasts)[:count].astype(int)
    if len(lasts) != count or (count and lasts.min() < 1):
        raise ValueError('a length for each word')
    return lasts, np.concatenate(([0], np.cumsum(lasts)))


def steady(hz):
    """The four steps around this distance from the oscillator that only differ in the two lowest bits of their number, and how far
    inside them it is, in steps from their edge (at most 1.5). In a noisy start other bits come late, but these do not (measured)."""
    exact = hz / RATE * TURN % TURN
    low = int(exact // 4) * 4
    inside = min(exact - low, low + 3 - exact)
    return np.array([s - TURN if s > TURN // 2 else s for s in range(low, low + 4)]), inside


def _fast(kinds, wanted, lasts, turned, steps, strength, later, keep, phase):
    """The search in C, with the same arguments as below."""
    longs, single, at = np.array(sorted(kinds), np.int32), np.complex64, lambda v: v.ctypes.data
    kind = np.searchsorted(longs, lasts).astype(np.uint8)
    keeps = np.concatenate([kinds[k][0].ravel() for k in longs.tolist()]).astype(np.float32)
    adds = np.concatenate([kinds[k][1].ravel() for k in longs.tolist()]).astype(single)
    wanted, factor, step = wanted.astype(single), np.exp(-1j * turned).astype(single), steps.astype(np.int32)
    out, low = np.empty(len(lasts), np.uint8), later[[0, 1, 1, 2, 2, 2], [0, 0, 1, 0, 1, 2]].astype(float)
    lib = _native()
    found = lib.tones_new(len(step), keep, at(step), at(low), int(phase) % TURN)
    try:
        given = lib.tones_go(found, len(lasts), at(kind), at(wanted), at(factor), at(keeps), at(adds), at(longs), at(out), 1)
    finally:
        lib.tones_free(found)
    if given != len(lasts):
        raise RuntimeError(f'{given} of {len(lasts)} words')
    return steps[out], strength[out]


def search(signal, hz, edge, near=8, keep=48, phase=0, levels=(0,), lasts=None, among=None, fast=True):
    """The step and the level of each word.

    signal  values at 160 MHz around 0 Hz, a whole number of words, of strength 1 where it is strongest
    hz      where it shall go, counted from the oscillator
    edge    half its width in Hz
    near    how many steps beside the right one are tried, or `among`: exactly which
    phase   the generator's at the first word
    levels  which ones may be used. More than one makes the signal cleaner and the search slower
    lasts   how long each word lasts, if not all last the same, see `ticks`
    fast    with tones.c, if there is a compiler"""
    if abs(hz) > REACH or len(signal) % TICKS or edge > 1.5e6:
        raise ValueError('at most 39 MHz away and 3 MHz wide, and a whole number of words')
    a, b, c = _filter(edge)
    count, turn = len(signal) // TICKS, 2 * np.pi * hz / RATE
    lasts, begins = _lengths(lasts, count)
    signal = np.concatenate((signal, np.full(max(0, begins[-1] - len(signal)), signal[-1])))
    middle = round(hz / RATE * TURN)
    steps = np.arange(max(middle - near, 1 - TURN // 2), min(middle + near, TURN // 2 - 1) + 1) if among is None else np.asarray(among)
    kinds, wanted = {}, np.empty((count, 3), complex)                          # for each length: what the filter keeps, what each step adds
    for long in np.unique(lasts).tolist():
        k, rows = np.arange(long), np.flatnonzero(lasts == long)
        gain = np.array([np.linalg.matrix_power(a, long - 1 - i) @ b for i in k])
        one = np.exp(1j * (2 * np.pi * np.outer(steps, k) / TURN - turn * k)) @ gain
        kinds[long] = np.linalg.matrix_power(a, long).T, np.concatenate([one * (0 if v == OFF else 2. ** -v) for v in levels])
        for part in np.array_split(rows, len(rows) // 65536 + 1):
            wanted[part] = signal[begins[part, None] + k] @ gain
    steps, strength = np.tile(steps, len(levels)), np.repeat(levels, len(steps))
    later, power, usual = np.zeros((3, 3)), np.eye(3), np.linalg.matrix_power(a, TICKS)       # what an error costs that is still in the filter
    for _ in range(400):
        later, power = later + power.T @ np.outer(c, c) @ power, power @ usual
    later = np.linalg.cholesky(later + 1e-12 * np.eye(3))
    if fast and len(steps) <= 160 and keep <= 64 and _native():                # as many as tones.c has room for
        return _fast(kinds, wanted, lasts, turn * begins[:count], steps, strength, later, keep, phase)
    state, at, cost, back = np.zeros((1, 3), complex), np.array([phase % TURN]), np.zeros(1), []
    for n in range(count):
        keeps, pieces = kinds[long := int(lasts[n])]
        begin = np.exp(1j * (2 * np.pi * np.where(steps == 0, 0, at[:, None]) / TURN - turn * begins[n]))
        new = (state @ keeps - wanted[n])[:, None] + begin[..., None] * pieces[None]
        ahead = ((abs(new @ later) ** 2).sum(-1) + cost[:, None]).ravel()
        best = np.argpartition(ahead, keep)[:keep] if len(ahead) > keep else np.arange(len(ahead))
        old, s = np.divmod(best, len(steps))
        back.append((old, s))
        state, cost, at = new[old, s], cost[old] + abs(new[old, s, 2]) ** 2, np.where(steps[s] == 0, 0, at[old] + long * steps[s]) % TURN
    way, out = int(cost.argmin()), []
    for old, s in reversed(back):
        out.append(int(s[way]))
        way = int(old[way])
    return steps[out[::-1]], strength[out[::-1]]


def pack(steps, levels, softer=0):
    """Words for TONE_CTL. softer: so many levels less than these, and off stays off."""
    levels = np.minimum(np.asarray(levels, int) + softer, OFF).astype(np.uint32)
    return (FIXED | levels << 20 | (np.asarray(steps) % TURN).astype(np.uint32) << 8).astype('<u4')


def silence(count):
    """Words that send nothing. Their step is 0, so that whatever comes next begins with phase 0."""
    return np.full(count, SILENT, '<u4')


def checked(words):
    """The same, if the generator takes them all as they are meant."""
    w = np.asarray(words, '<u4')
    if np.any((w & 0xff8f80ff) != FIXED) or np.any((w >> 8 & 0x7f) >= TURN):
        raise ValueError('not a word for this rate')
    return w


def phase_after(words, phase=0, lasts=None):
    """The generator's position after these words, 0 to 95."""
    step = (checked(words) >> 8 & 0x7f).astype(int)
    lasts, zero = _lengths(lasts, len(step))[0], np.flatnonzero(step == 0)
    begin, phase = (zero[-1], 0) if len(zero) else (0, phase)
    return int((phase + np.sum(step[begin:] * lasts[begin:])) % TURN)


def model(words, phase=0, lasts=None):
    """What the generator makes of these words, at 160 MHz. Counters of its own, not the search's arithmetic."""
    words = checked(words)
    lasts, _ = _lengths(lasts, len(words))
    step, level = np.repeat(words >> 8 & 0x7f, lasts).astype(int), np.repeat(words >> 20 & 7, lasts)
    count, tick = phase + np.concatenate(([0], np.cumsum(step)[:-1])), np.arange(len(step))
    zero = np.maximum.accumulate(np.where(step == 0, tick, -1))                # the last tick of a word with step 0
    count = np.where(zero < 0, count, count - count[np.maximum(zero, 0)])
    return np.where(level == OFF, 0, 2. ** -level.astype(float)) * np.exp(2j * np.pi * count / TURN)


def upsample(x, rate):
    """A signal from another program at 160 MHz, cut to a whole number of words."""
    up = RATE / rate
    if up != round(up):
        raise ValueError('160 MHz has to be a multiple of the rate')
    up = round(up)
    x = np.asarray(x, complex)
    x = x[:len(x) * up // TICKS * TICKS // up]
    x = x[:len(x) // (n := TICKS // np.gcd(TICKS, up)) * n]
    f, out = np.fft.fft(x), np.zeros(len(x) * up, complex)
    out[np.fft.fftfreq(len(x), 1 / len(x)).astype(int)] = f
    return np.fft.ifft(out) * up


def error(made, signal, hz, half):
    """How far the channel's content is from the signal, and how much of all power lies in the channel, both in dB."""
    n = len(signal)
    y, x = np.fft.fft(made * np.exp(-2j * np.pi * hz / RATE * np.arange(n))), np.fft.fft(signal)
    f = abs(np.fft.fftfreq(n, 1 / RATE)) <= half
    g = np.vdot(y[f], x[f]) / np.vdot(y[f], y[f]).real
    off, inside = np.sum(abs(g * y[f] - x[f]) ** 2) / np.sum(abs(x[f]) ** 2), np.sum(abs(y[f]) ** 2) / np.sum(abs(y) ** 2)
    return round(float(10 * np.log10(off)), 1), round(float(10 * np.log10(inside)), 1)


def heard(made, hz, rate=20e6):
    """The model's output as a receiver tuned to `hz` gets it."""
    n, m = len(made), round(len(made) * rate / RATE)
    f = np.fft.fft(made * np.exp(-2j * np.pi * hz / RATE * np.arange(n)))
    return np.fft.ifft(f[np.fft.fftfreq(m, 1 / m).astype(int)]) * m / n


# Streams ---------------------------------------------------------------------------------------------------------------------------------

def _copied(step):
    """Up to this place in a lap the next one is still being copied."""
    return COPY_FROM + regs.LAP * step // PLAYED - regs.LAP


def quiet(step=COPY):
    """Where in a lap a load is sent, so that none comes while the copy engine works. None if there is no room for that."""
    spare = regs.BLOCK - _copied(step) - LOAD
    return _copied(step) + spare // 2 - SOONER if spare > 2 * SOONER else None


def ticks(count, late=None, step=COPY):
    """How long each word lasts in a play of `count` words, in the generator's ticks: 30, but for those that the player sends late.

    late: how many ticks, for each place in a lap, in two rows as in LATE. The generator takes a new word every 12.5 ns, so all are even."""
    if late is None:
        if step != COPY:
            raise ValueError(f'measured only for a copy in steps of {COPY}')
        late = np.zeros((2, regs.LAP))
        late[:, list(LATE)] = np.transpose(list(LATE.values()))
    late = np.broadcast_to(np.maximum(2 * np.rint(np.asarray(late) / 2).astype(int), 0), (2, regs.LAP))
    place, laps = np.arange(regs.LAP), max(1, -(-count // regs.LAP))
    table = late[(np.arange(laps) >= laps - STORED).astype(int)]
    own = np.isin(place % regs.BLOCK, (14, 15))      # the work at the start of a block is the same in the first and in the last lap, but
    table[0, (place < regs.BLOCK) & ~own] = 0        # the first one was copied beforehand,
    table[-1, (place >= max(0, _copied(step))) & ~own] = 0                     # and in the last one no other is
    begins = np.arange(count + 1) * TICKS + np.append(table.ravel(), 0)[:count + 1]
    begins[0] = 0                                    # nothing comes before the first word
    return np.diff(begins)


class Tones(player.Words):
    """A play of such words, with silence behind them up to the end of the last chunk. For player.play(..., tones=True)."""
    bit = regs.MARK_TONES

    def __init__(self, words):
        words = checked(words)
        super().__init__(player.mark(np.concatenate((words, silence(-len(words) % player.CHUNK))), self.bit))

    @staticmethod
    def allowed(words):
        return np.all((words & 0xff8f80fe) == FIXED) and np.all((words >> 8 & 0x7f) < TURN)
