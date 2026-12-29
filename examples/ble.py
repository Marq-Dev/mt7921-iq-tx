# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Bluetooth Low Energy advertising packets (LE 1M) as I/Q, and a plain reader for them. Written from the public specification.

    python3 examples/ble.py packets.cs16 --mhz 2426 --count 200
    mt7921tx play packets.cs16 --rate 4e6 --mhz 2426 --transmit                   # into a cable with attenuators
    python3 examples/ble_hop.py read recording.cs8 --mhz 2424 --rate 20e6         # what a receiver tuned to 2424 MHz got

Every packet is one that nobody can connect to (ADV_NONCONN_IND), from a random static address, with manufacturer data under the company
number 0xffff, which is reserved for tests."""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from pathlib import Path
import sys

import numpy as np

RATE = 20_000_000                                    # samples per second
OVER, DEVIATION = 20, 250e3                          # samples per bit, Hz
ADDRESS = bytes.fromhex('d6be898e')                  # access address of all advertising packets, as sent
CHANNELS = tuple(range(2402, 2482, 2))               # MHz
SENDER = b'TESTT\xc7'                                # the two highest bits say that the address is a random static one


def number(mhz):
    """The channel's number in the specification: the three for advertising lie between the others."""
    return {2402: 37, 2426: 38, 2480: 39}.get(mhz) or (mhz - 2404) // 2 - (mhz > 2426)


def low(edge, half):
    """A low-pass filter."""
    k = np.arange(-half, half + 1)
    h = np.sinc(2 * edge / RATE * k) * np.hamming(2 * half + 1)
    return h / h.sum()


FILTER = low(.65e6, 40)


def bits(data):
    return np.unpackbits(np.frombuffer(data, np.uint8), bitorder='little')


def whitening(channel, count):
    state, out = [1] + [channel >> i & 1 for i in range(5, -1, -1)], []
    for _ in range(count):                           # x^7 + x^4 + 1
        last = state[6]
        out.append(last)
        state = [last] + state[:6]
        state[4] ^= last
    return np.array(out, np.uint8)


def crc24(b):
    state = 0x555555                                 # as bits 23 to 0. x^24 + x^10 + x^9 + x^6 + x^4 + x^3 + x + 1
    for v in b:
        state = state << 1 & 0xffffff ^ (0x00065b if (state >> 23) ^ int(v) else 0)
    return np.array([state >> i & 1 for i in range(23, -1, -1)], np.uint8)


def packet(text, mhz, sender=SENDER):
    """The bits on the air."""
    data = bytes([len(text) + 3, 0xff, 0xff, 0xff]) + text
    if len(data) > 31:
        raise ValueError('at most 27 bytes of text')
    pdu = bits(bytes([0x42, 6 + len(data)]) + sender + data)
    body = np.concatenate((pdu, crc24(pdu)))
    return np.concatenate((bits(b'\xaa' + ADDRESS), body ^ whitening(number(mhz), len(body))))


def gfsk(b):
    """Its signal around 0 Hz, with a Gaussian filter (BT 0.5) and strength 1."""
    x = np.repeat(2. * np.asarray(b) - 1, OVER)
    s = np.sqrt(np.log(2)) / (2 * np.pi * .5) * OVER
    g = np.exp(-.5 * (np.arange(-30, 31) / s) ** 2)
    return np.exp(2j * np.pi * DEVIATION / RATE * np.cumsum(np.convolve(np.pad(x, 30, 'edge'), g / g.sum(), 'valid')))


def read(x, mhz):
    """The packets in a signal around 0 Hz that came from this channel: (first sample, sender, text or raw data, is the check sum right)."""
    y = np.convolve(x, FILTER, 'same')
    f = np.angle(y[1:] * np.conj(y[:-1])) * RATE / (2 * np.pi * DEVIATION)
    m = np.convolve(f, np.ones(OVER) / OVER, 'valid')      # mean frequency of the bit that starts here
    want = 2. * bits(b'\xaa' + ADDRESS) - 1
    size, out, after = len(want), [], 0
    count = len(m) - OVER * (size + 40)
    if count <= 0:
        return out

    def fits(places):
        """How many of the known bits are right there, how clearly, and what lies between the two frequencies, as the oscillators differ."""
        seen = np.stack([m[places + i * OVER] for i in range(size)])
        middle = (seen[want > 0].mean(0) + seen[want < 0].mean(0)) / 2
        clear = (seen - middle) * want[:, None]
        return (clear > 0).sum(0), clear.mean(0), middle
    every = np.arange(0, count, 4)
    for at in every[fits(every)[0] >= size - 1]:
        if at < after:
            continue
        near = np.arange(max(after, at - 4), min(count, at + OVER))
        good, score, middle = fits(near)
        best = int(np.argmax(np.where(good >= size - 1, score, -9)))
        at, middle = near[best], middle[best]
        raw = (m[at::OVER][size:] > middle).astype(np.uint8)
        raw ^= whitening(number(mhz), len(raw))
        length = 8 * (2 + int(np.packbits(raw[:16], bitorder='little')[1]))
        if len(raw) < length + 24:
            continue
        whole = np.array_equal(crc24(raw[:length]), raw[length:length + 24])
        data = np.packbits(raw[16:length], bitorder='little').tobytes()
        text = data[10:] if data[7:10] == b'\xff\xff\xff' else data[6:]
        out.append((int(at), data[:6], text, whole))
        after = at + (size + length + 24) * OVER if whole else at + OVER
    return out


def series(mhz, count, every=1e-3, down=5):
    """`count` packets, one per `every` seconds, at RATE / down samples per second. Each one says its number and its channel."""
    out = np.zeros((count, round(every * RATE / down)), complex)
    for n in range(count):
        x = gfsk(packet(f'{n:5} {mhz} MHz'.encode(), mhz))[::down]
        out[n, :len(x)] = x
    return out.ravel()


if __name__ == '__main__':
    p = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    p.add_argument('file', type=Path)
    p.add_argument('--mhz', type=int, required=True, choices=CHANNELS, metavar='MHZ', help='2402 to 2480, even numbers')
    p.add_argument('--count', type=int, default=100)
    a = p.parse_args()
    made = series(a.mhz, a.count)
    np.round(np.stack((made.real, made.imag), -1) * 30000).astype('<i2').tofile(a.file)
    print(f'{a.count} packets, {a.count} ms, cs16 at {RATE // 5} samples per second', file=sys.stderr)
