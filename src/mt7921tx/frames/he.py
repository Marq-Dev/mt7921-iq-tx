# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Wi-Fi 6 (802.11ax) frames for one user: their layout, and at 20 MHz a receiver and a transmitter to test it.

The receiver finds the scrambler's start value, and reads the whole frame when it uses the convolutional code. With LDPC the information
bits come first and unchanged, so the start value is found by comparing them with the known beginning of our own frames. Written from the
published standard (IEEE 802.11ax-2021, clause 27). The long training symbols are not taken from a table: the signs are read from the frame
itself, with the channel that its older part shows."""
from functools import lru_cache
import zlib

import numpy as np

from . import ofdm as w

# bits per carrier, code rate
MCS = ((1, '1/2'), (2, '1/2'), (2, '3/4'), (4, '1/2'), (4, '3/4'), (6, '2/3'), (6, '3/4'), (6, '5/6'), (8, '3/4'), (8, '5/6'),
       (10, '3/4'), (10, '5/6'))
PILOTS = np.array([-116, -90, -48, -22, 22, 48, 90, 116])
USED = np.array([k for k in range(-122, 123) if abs(k) > 1])
DATA = np.array([k for k in USED if k not in PILOTS])
SIGNS = np.array([1, 1, 1, -1, -1, 1, 1, 1])
WIDE = np.array([k for k in range(-28, 29) if k and k not in w.PILOTS])     # the header symbols use 52 data carriers
GUARD_LTF = ((16, 1), (16, 2), (32, 2), (64, 4))     # samples, and length of the training symbol in 3.2 us
LEGACY = 144                                         # from the first long training symbol to the data of L-SIG
SIGNATURE = 0x4e


def per_symbol(mcs):
    """Coded bits, data bits, and data bits per quarter of the last symbol."""
    m, rate = MCS[mcs]
    top, bottom = map(int, rate.split('/'))
    return 234 * m, 234 * m * top // bottom, 60 * m * top // bottom


def interleave(n, columns, m):
    k, s = np.arange(n), max(m // 2, 1)
    i = n // columns * (k % columns) + k // columns
    return s * (i // s) + (i + n - columns * i // n) % s


def spread():
    """LDPC: data carrier number of the k-th point."""
    k = np.arange(234)
    return 9 * (k % 26) + k * 9 // 234


def crc(bits):
    c = 0xff
    for b in bits:
        c = (c << 1 ^ (0x07 if (c >> 7 ^ int(b)) & 1 else 0)) & 0xff
    return [(~c >> 7 - i) & 1 for i in range(8)]


def layout(size, mcs, ldpc):
    """Symbols and quarters of the last one (4: all of it) for a block of `size` bytes."""
    _, per, short = per_symbol(mcs)
    need = 16 + 8 * size + (0 if ldpc else 6)
    n = -(-need // per)
    left = need % per
    return n, 4 if left == 0 else min(-(-left // short), 4)


def capacity(n, quarters, mcs):
    _, per, short = per_symbol(mcs)
    return (n - 1) * per + (per if quarters == 4 else quarters * short)


def scrambled(size, mcs, ldpc):
    """By how many bits the chip's scrambler goes on in a transmission at 20 MHz with one frame of `size` bytes, check sum included (measured)."""
    return capacity(*layout(4 + size, mcs, ldpc), mcs)


def delimiter(size, last=True):
    v = int(last) | (size >> 12) << 2 | (size & 0xfff) << 4
    c = crc([v >> i & 1 for i in range(16)])
    return bytes((v & 255, v >> 8, sum(b << i for i, b in enumerate(c)), SIGNATURE))


def _wave(values, carriers, size, guard, tones):
    f = np.zeros(size, complex)
    f[carriers % size] = values
    t = np.fft.ifft(f) * size / np.sqrt(tones)
    return np.concatenate((t[-guard:], t)) if guard else t


def _header(bits, index, wide=True):
    m = interleave(52, 13, 1) if wide else w.order(1)
    mixed = np.empty(len(m), int)
    mixed[m] = w.encode(bits)
    f = np.concatenate((2. * mixed - 1, np.array([1, 1, 1, -1]) * w.POLARITY[index]))
    where = np.concatenate((WIDE if wide else w.DATA, w.PILOTS))
    if not wide:
        f, where = np.concatenate((f, [-1, -1, -1, 1])), np.concatenate((where, [-28, -27, 27, 28]))
    return _wave(f, where, 64, 16, 56)


def modulate(body, mcs, start, training=None, kind=1):
    """A whole frame with the convolutional code. `body` has no check sum yet. A list of them: joined into one transmission."""
    several = body if isinstance(body, list) else [body]
    psdu = b''
    for f in several:
        psdu += bytes(-len(psdu) % 4) + delimiter(len(f) + 4, len(several) == 1) + f + zlib.crc32(f).to_bytes(4, 'little')
    (m, rate), coded = MCS[mcs], per_symbol(mcs)[0]
    n, a = layout(len(psdu), mcs, False)
    total = capacity(n, a, mcs)
    psdu += bytes(min(-len(psdu) % 4, (total - 22) // 8 - len(psdu)))
    while 16 + 8 * (len(psdu) + 4) + 6 <= total:
        psdu += delimiter(0)
    psdu += bytes((total - 22) // 8 - len(psdu))
    data = np.zeros(total, np.uint8)
    data[16:16 + 8 * len(psdu)] = np.unpackbits(np.frombuffer(psdu, np.uint8), bitorder='little')
    data[:-6] ^= w.scramble(start, total - 6)
    bits = w.encode(data)
    bits = bits[np.resize(np.array(w.KEEP[rate], bool), len(bits))]
    bits = np.concatenate((bits, np.zeros(n * coded - len(bits), np.uint8)))
    guard, times = GUARD_LTF[kind]
    preamble = 16 + (64 * times + guard) / 20
    length = int(np.ceil((preamble + n * (256 + guard) / 20) / 4)) * 3 - 3 - 2
    head = [1, 1, 0, 1, 0] + [length >> i & 1 for i in range(12)]
    head = np.array(head + [sum(head) % 2] + [0] * 6)
    one = [1, 0, 0] + [mcs >> i & 1 for i in range(4)] + [0] + [0] * 6 + [1] + [0] * 4 + [0, 0] + [kind >> i & 1 for i in range(2)] + [0] * 3
    two = [1] * 7 + [0, 0, 0, 0] + [a % 4 >> i & 1 for i in range(2)] + [0, 1, 0]
    sig = np.array(one + two + crc(one + two)[:4] + [0] * 6)
    short = np.tile(np.fft.ifft(w.SHORT) * 64 / np.sqrt(52), 3)[:160]
    long = np.fft.ifft(w.LONG) * 64 / np.sqrt(52)
    code = w.encode(sig)
    out = [short, long[-32:], long, long, _header(head, 0, False), _header(head, 1, False)]
    for k in (0, 1):
        mixed = np.empty(52, int)
        mixed[interleave(52, 13, 1)] = code[52 * k:52 * k + 52]
        out.append(_wave(np.concatenate((2. * mixed - 1, np.array([1, 1, 1, -1]) * w.POLARITY[2 + k])),
                         np.concatenate((WIDE, w.PILOTS)), 64, 16, 56))
    out.append(short[:80])
    step = 4 // times
    some = USED[USED % step == 0]
    signs = np.random.default_rng(3).choice([-1, 1], len(some)) if training is None else training
    out.append(_wave(signs, some // step, 64 * times, guard, len(some)))
    for i in range(n):
        mixed = np.empty(coded, int)
        mixed[interleave(coded, 26, m)] = bits[i * coded:(i + 1) * coded]
        f = np.concatenate((w.carriers(mixed, m), np.roll(SIGNS, -i) * w.POLARITY[(i + 4) % 127]))
        out.append(_wave(f, np.concatenate((DATA, PILOTS)), 256, guard, 242))
    return np.concatenate(out)


def _smooth(k, h, at, degree):
    """A smooth channel through the measured carriers."""
    return np.polyval(np.polyfit(k / 30, h, degree), at / 30)


def read(x, first, turn, beginning=b''):
    """`beginning`: first bytes of our own frames, after the delimiter, for LDPC."""
    first -= 3
    y = x[first:first + 128] * np.exp(-1j * turn * np.arange(len(x[first:first + 128])))
    if len(y) < 128:
        return None
    turn += np.angle(np.vdot(y[:64], y[64:])) / 64

    def part(at, size=64):
        t = at + np.arange(size)
        if t[-1] + first >= len(x):
            return None
        return np.fft.fft(x[first + t] * np.exp(-1j * turn * t))
    f, k = [part(LEGACY + 80 * i) for i in range(4)], np.arange(-26, 27)
    if any(v is None for v in f):
        return None
    k = k[k != 0]
    channel = np.ones(64, complex)
    channel[k % 64] = (part(0) + part(64))[k % 64] / 2 / w.LONG[k % 64]
    lead = np.exp(2j * np.pi * -3 * ((np.arange(64) + 32) % 64 - 32) / 64)   # the window starts 3 samples early
    flat = _smooth(k, channel[k % 64] / lead[k % 64], np.arange(-32, 32), 5)
    for edge in (-28, -27, 27, 28):
        channel[edge % 64] = flat[edge + 32] * lead[edge % 64]

    def head(i, carriers):
        v = f[i] / channel
        v = v / (v[w.PILOTS % 64] * np.array([1, 1, 1, -1]) * w.POLARITY[i]).mean()
        return v[carriers % 64]
    old = (head(0, w.DATA) + head(1, w.DATA)) / 2
    if np.abs(head(0, w.DATA) - head(1, w.DATA)).mean() > .7:
        return None                                  # the first header symbol is not repeated: not Wi-Fi 6
    sig = w.viterbi(w.soft_bits(old, 1)[w.order(1)], True)
    length = int(sum(int(b) << i for i, b in enumerate(sig[5:17])))
    if sig[:18].sum() % 2 or length % 3 != 1:
        return None
    soft = np.concatenate([w.soft_bits(head(i, WIDE), 1)[interleave(52, 13, 1)] for i in (2, 3)])
    sig = w.viterbi(soft, True)
    if list(sig[42:46]) != crc(sig[:42])[:4] or not sig[0]:
        return None

    def field(at, bits):
        return int(sum(int(b) << i for i, b in enumerate(sig[at:at + bits])))
    mcs, kind, ldpc, quarters = field(3, 4), field(21, 2), bool(sig[33]), field(37, 2) or 4
    out = {'at': first, 'rate': f'he{mcs}', 'ldpc': ldpc, 'kind': kind, 'quarters': quarters, 'length': length, 'good': False,
           'start': None, 'offset_hz': round(turn * w.RATE / 2 / np.pi), 'end': first + 2000}
    if mcs > 11 or field(19, 2) or field(23, 3) or sig[7]:
        return out
    guard, times = GUARD_LTF[kind]
    n = ((length + 5) // 3 * 80 - 320 - 64 * times - guard) // (256 + guard) - int(sig[39])
    at = LEGACY + 4 * 80 - 16 + 80 + guard           # past the headers and the short training
    step, size = 4 // times, 64 * times
    some = USED[USED % step == 0]
    t = part(at, size)
    out.update(symbols=n, end=first + at + size + n * (256 + guard))
    if t is None or n < 1 or part(out['end'] - first - 256, 256) is None:
        return out

    def early(c):
        return np.exp(-2j * np.pi * 3 * c / 256)
    # `flat` holds the older part's channel at whole carriers of 312.5 kHz.
    guess = _smooth(k, channel[k % 64] / lead[k % 64], some / 4, 5)
    v = t[(some // step) % size] / early(some)
    ratio = v / guess
    ratio = ratio / np.sqrt((ratio ** 2).mean())     # +1 or -1, up to a common sign
    signs = np.where(ratio.real > 0, 1, -1)
    fine = v * signs
    h = np.interp(USED, some, fine.real) + 1j * np.interp(USED, some, fine.imag)
    h = .5 * h + .5 * _smooth(USED, h, USED, 9)
    at += size
    points, polarity, turned = [], [], []
    where, pilot = np.searchsorted(USED, DATA), np.searchsorted(USED, PILOTS)
    for i in range(n):
        v = part(at + guard + i * (256 + guard), 256)[USED % 256] / early(USED) / h
        q = v[pilot] * np.roll(SIGNS, -i) * w.POLARITY[(i + 4) % 127]
        slope = np.angle(np.vdot(q[:4], q[4:])) / 138
        v = v * np.exp(-1j * slope * USED)
        q = v[pilot] * np.roll(SIGNS, -i) * w.POLARITY[(i + 4) % 127]
        points.append(v[where] / np.exp(1j * np.angle(q.mean())))
        polarity.append(abs(q.mean()))
        turned.append(float(np.angle(q.mean())))
    points = np.array(points) / np.mean(polarity)
    out['training'], out['phase'] = signs, np.unwrap(turned)     # of each symbol, from the pilots
    m, rate = MCS[mcs]
    coded = per_symbol(mcs)[0]
    grid = w.carriers(np.unpackbits(np.arange(1 << m, dtype='>u2').view(np.uint8)).reshape(-1, 16)[:, 16 - m:].ravel(), m)
    first_two = points[:2].ravel()
    out['error_rms'] = round(float(np.sqrt((np.abs(first_two[:, None] - grid) ** 2).min(1).mean())), 4)
    total = capacity(n, quarters, mcs)
    if ldpc:
        # Only the start: hard decisions on information bits, where our own frames are known.
        hard = np.concatenate([w.soft_bits(p[spread()], m) for p in points]) < 0
        known = np.unpackbits(np.frombuffer(bytes(5) + bytes([SIGNATURE]) + beginning, np.uint8), bitorder='little')
        where = np.concatenate((np.arange(16), np.arange(40, len(known))))
        where = where[where < min(len(hard), total)]
        match = [(float((hard[where] == known[where] ^ w.scramble(s, len(known))[where]).mean()), s) for s in range(1, 128)]
        best, second = sorted(match, reverse=True)[:2]
        out.update(start=best[1], match=best[0], second=second[0], scrambled=total)
        return out
    soft = np.concatenate([w.soft_bits(p, m)[interleave(coded, 26, m)] for p in points])
    keep = np.resize(np.array(w.KEEP[rate], bool), 2 * total)
    full = np.zeros(2 * total)
    full[keep] = soft[:keep.sum()]
    bits = w.viterbi(full, True)
    start = w.SEQUENCES.get(tuple(bits[:7]))
    if beginning:                                    # stands bit errors, unlike the decoder
        codes, where = _starts(beginning, rate)
        where = where[where < keep.sum()]
        match = [(float(((soft[where] < 0) == c[:len(where)]).mean()), s + 1) for s, c in enumerate(codes)]
        best, second = sorted(match, reverse=True)[:2]
        out.update(match=best[0], second=second[0])
        if best[0] > max(.75, second[0] + .1):
            start = best[1]
    out.update(start=start, scrambled=total - 6)
    if not start:
        return out
    plain = np.packbits((bits[:-6] ^ w.scramble(start, total - 6))[16:16 + (total - 22) // 8 * 8], bitorder='little').tobytes()
    out['psdu'] = plain                              # all of it, for joined frames
    v = plain[0] | plain[1] << 8
    size = v >> 4 | (v >> 2 & 3) << 12
    mpdu = plain[4:4 + size]
    if plain[3] == SIGNATURE and len(mpdu) == size > 14 and zlib.crc32(mpdu[:-4]) == int.from_bytes(mpdu[-4:], 'little'):
        out.update(good=True, body=mpdu[:-4], bytes=size)
    return out


@lru_cache
def _starts(beginning, rate):
    """Coded bits of our known beginning for each start value, and which of them are known."""
    known = np.unpackbits(np.frombuffer(bytes(6) + beginning, np.uint8), bitorder='little')
    keep = np.resize(np.array(w.KEEP[rate], bool), 2 * len(known))
    sure = (np.arange(2 * len(known)) >= 2 * 54)[keep]           # after the delimiter and the encoder's memory
    return np.array([w.encode(known ^ w.scramble(s, len(known)))[keep][sure] for s in range(1, 128)]), np.flatnonzero(sure)


def frames(x, beginning=b''):
    return w.frames(x, lambda *a: read(*a, beginning=beginning))
