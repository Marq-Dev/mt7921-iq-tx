# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""What all of Wi-Fi's OFDM frames share: the scrambler and its start values, constellations, the convolutional code, finding frames.

Written from the published standard (IEEE 802.11-2020, clause 17)."""
import numpy as np

RATE = 20_000_000
KEEP = {'1/2': (1, 1), '2/3': (1, 1, 1, 0), '3/4': (1, 1, 1, 0, 0, 1), '5/6': (1, 1, 1, 0, 0, 1, 1, 0, 0, 1)}
PILOTS = np.array([-21, -7, 7, 21])
DATA = np.array([k for k in range(-26, 27) if k and k not in PILOTS])
_l = [1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 0,
      1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1]
LONG = np.zeros(64, complex)
LONG[np.arange(-26, 27) % 64] = _l
SHORT = np.zeros(64, complex)
for _k, _s in zip((-24, -20, -16, -12, -8, -4, 4, 8, 12, 16, 20, 24), (1, -1, 1, -1, -1, 1, -1, -1, 1, 1, 1, 1)):
    SHORT[_k % 64] = _s * (1 + 1j) * np.sqrt(13 / 6)


def scramble(start, n):
    """The sequence of x^7 + x^4 + 1. `start` is the register, x^7 as the highest bit. It repeats after 127 bits."""
    out = np.empty(127, np.uint8)
    for i in range(127):
        b = (start >> 6 ^ start >> 3) & 1
        out[i], start = b, (start << 1 | b) & 0x7f
    return np.resize(out, n)


SEQUENCES = {tuple(scramble(s, 7)): s for s in range(1, 128)}
POLARITY = 1 - 2. * scramble(0x7f, 127)


def starts(bits, before=0):
    """The scrambler's start value in each of several transmissions, in advance. `bits`: how many bits each of them puts through it
    (`scrambled` in he.py and joined.py). `before`: bits since the vendor firmware was loaded.

    Measured (docs/wifi-frames.md): the register is 127 when the firmware has been loaded and is never set again. It goes on where the
    last transmission ended."""
    cycle = [0x7f]
    for _ in range(126):
        cycle.append((cycle[-1] << 1 | (cycle[-1] >> 6 ^ cycle[-1] >> 3) & 1) & 0x7f)
    out = []
    for count in bits:
        out.append(cycle[before % 127])
        before += count
    return out


def encode(bits):
    state, out = 0, np.empty(2 * len(bits), np.uint8)
    for i, b in enumerate(bits):
        state = (int(b) << 6 | state >> 1)
        out[2 * i], out[2 * i + 1] = (state & 0o133).bit_count() & 1, (state & 0o171).bit_count() & 1
    return out


_next = np.array([[b << 5 | s >> 1 for b in (0, 1)] for s in range(64)])
_out = np.array([[[((b << 6 | s) & g).bit_count() & 1 for g in (0o133, 0o171)] for b in (0, 1)] for s in range(64)])
_from = np.array([[(s, b) for s in range(64) for b in (0, 1) if _next[s, b] == t] for t in range(64)])
_sign = 1 - 2. * _out[_from[..., 0], _from[..., 1]]


def viterbi(soft, ended=False):
    """Soft values, positive for a 0. Pairs; a left-out bit is 0."""
    cost, back = np.full(64, -1e9), np.empty((len(soft) // 2, 64), np.uint8)
    cost[0] = 0
    for i, (a, b) in enumerate(soft.reshape(-1, 2)):
        c = cost[_from[..., 0]] + _sign[..., 0] * a + _sign[..., 1] * b
        back[i] = c[:, 1] > c[:, 0]
        cost = np.maximum(c[:, 0], c[:, 1])
    s, out = 0 if ended else int(cost.argmax()), np.empty(len(back), np.uint8)
    for i in range(len(back) - 1, -1, -1):
        s, out[i] = _from[s, back[i, s]]
    return out


def order(per_carrier):
    """Interleaver: coded bit k goes to place order[k]."""
    n, s = 48 * per_carrier, max(per_carrier // 2, 1)
    k = np.arange(n)
    i = n // 16 * (k % 16) + k // 16
    return s * (i // s) + (i + n - 16 * i // n) % s


def levels(per_axis):
    """Value on one axis for each group of bits (first bit highest), in steps of 1, 3, 5, 7."""
    out = []
    for bits in range(1 << per_axis):
        place = bits
        for k in range(1, per_axis):
            place ^= bits >> k                       # Gray code
        out.append(2 * place - (1 << per_axis) + 1)
    return out


SCALE = {1: 1, 2: np.sqrt(2), 4: np.sqrt(10), 6: np.sqrt(42), 8: np.sqrt(170), 10: np.sqrt(682)}


def carriers(bits, m):
    b = bits.reshape(-1, m)
    if m == 1:
        return 2. * b[:, 0] - 1 + 0j
    h, lev = m // 2, np.array(levels(m // 2))
    w = 1 << np.arange(h)[::-1]
    return (lev[b[:, :h] @ w] + 1j * lev[b[:, h:] @ w]) / SCALE[m]


def soft_bits(x, m):
    """Positive for a 0."""
    if m == 1:
        return -x.real
    h, lev = m // 2, np.array(levels(m // 2)) / SCALE[m]
    groups, out = np.arange(1 << h), []
    for axis in (x.real, x.imag):
        d = (axis[:, None] - lev) ** 2
        out += [d[:, groups >> (h - 1 - k) & 1 == 1].min(1) - d[:, groups >> (h - 1 - k) & 1 == 0].min(1) for k in range(h)]
    return np.stack(out, 1).ravel()


def frames(x, reader=None):
    """Every frame in the recording: rate, bytes, scrambler start, and whether the check sum is right."""
    # The short preamble repeats every 16 samples.
    p = np.convolve(np.abs(x) ** 2, np.ones(64), 'valid')
    c = np.convolve(x[16:] * x[:-16].conj(), np.ones(64), 'valid')
    fit = np.abs(c) / np.maximum(p[:len(c)], 1e-9)
    floor = np.percentile(p, 10)
    hot = np.flatnonzero((fit > .8) & (p[:len(c)] > 4 * floor))
    long, at = np.fft.ifft(LONG), 0
    for i in hot:
        if i < at or i + 40 >= len(fit) or fit[i + 40] < .8:
            continue
        turn = np.angle(c[i + 20]) / 16
        y = x[i:i + 480] * np.exp(-1j * turn * np.arange(len(x[i:i + 480])))
        m = np.abs(np.correlate(y, long, 'valid'))
        if len(m) < 400:
            return
        pairs = m[:-64] + m[64:]
        first = i + int(pairs.argmax())
        got = reader(x, first, turn)
        if got:
            at = got['end']
            yield got
        else:
            at = i + 40                              # noise can look like a preamble just before a real one


def load(path):
    raw = np.fromfile(path, np.int8).astype(np.float32)
    x = raw[::2] + 1j * raw[1::2]
    return x - x.mean()
