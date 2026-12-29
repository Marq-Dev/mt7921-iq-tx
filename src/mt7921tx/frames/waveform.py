# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""What the chip sends for given carrier values, and who reads it where.

A copy of a wanted signal, carrier by carrier, is spoiled by two things: every symbol begins with a copy of its own end (the guard interval),
and the pilot carriers cannot be chosen. For noise-like signals the error then stays near -7 to -12 dB. But few signals are read everywhere. 5G and
4G may leave blocks of carriers unused, and signals side by side have gaps between them. What is sent in such places is ours. So the readers here
say where the signal has to be right, and encoder.py fills the rest so that every guard interval repeats the end of its symbol by itself. About a
fifth to a third of the spectrum has to be unread, in gaps no further apart than 1.3 MHz (guard interval 0.8 us) or 2 MHz (0.4 us).

JOINT: the adapter does not switch from one symbol to the next at once. The old one runs on and fades into the new one, at 20 MHz width about
0.1 us after the nominal joint (measured in 48 recorded frames). Leaving that out costs 5 to 7 dB at 20 MHz width."""
import numpy as np

from . import ofdm

SPACING = 78125.0                                    # Hz between Wi-Fi 6 carriers
TOP = ofdm.SCALE[10]                                 # level units: the points of 1024-QAM are odd numbers up to 31, pilots this strong
JOINT = {20: (88e-9, 116e-9), 40: (10e-9, 40e-9), 80: (25e-9, 40e-9)}      # by width: middle of the fade after the nominal joint, half its length
TIMES = 3                                            # samples per 1/(256 * 78.125 kHz) at 20 MHz width: a common grid for 15 and 30 kHz


def reading(first, step, count, unread=()):
    """Carriers `first`, `first + step`, ... Hz, blocks of 12, without the blocks in `unread`."""
    k = np.arange(12 * count)
    return first + step * k[~np.isin(k // 12, list(unread))]


def unread_blocks(width, first, step, count, apart, margin=60e3):
    """Blocks of 12 carriers that touch a pilot or the empty middle, and more so that no two are further apart than `apart` Hz.

    `apart`: at most 1 / guard interval. With narrow blocks (180 kHz) a fifth less, or they need much more power than the rest."""
    size = 12 * step
    out = set()
    empty = range(1 - width.data[width.data > 0].min(), width.data[width.data > 0].min())
    for p in [*width.pilots, *empty]:
        x = (p * SPACING - first) / size
        out |= {int(np.floor(x - margin / size)), int(np.floor(x + margin / size))}
    out = {b for b in out if 0 <= b < count}
    if apart:
        marks = sorted(out | {-1, count})
        for a, b in zip(marks, marks[1:]):
            parts = int(np.ceil((b - a) * size / apart))
            out |= {int(round(a + (b - a) * j / parts)) for j in range(1, parts)}
    return {b for b in out if 0 <= b < count}


class Frame:
    """What the chip sends for given carrier values, and the adjoint of that. Time starts at the first guard interval."""
    def __init__(self, width, symbols, guard=.8e-6, joint=None):
        self.width, self.symbols, self.guard = width, symbols, guard
        self.rate = width.rate * TIMES
        self.fft, self.before = width.fft * TIMES, int(round(guard * self.rate))
        self.span = self.fft + self.before
        self.length = symbols * self.span
        middle, half = joint or JOINT[width.rate // 1_000_000]
        over = int(np.ceil((middle + half) * self.rate))
        t = np.arange(over) / self.rate
        up = np.sin(np.pi / 2 * np.clip((t - middle + half) / (2 * half), 0, 1)) ** 2 if half else np.ones(over)
        self.shape = np.ones(self.span + over)
        self.shape[:over] = up
        self.shape[len(self.shape) - over:] = 1 - up
        self.over, self.where = over, (np.arange(self.span + over) - self.before) % self.fft
        self.pilots = np.stack([np.roll(width.signs, -i) * ofdm.POLARITY[(i + 4) % 127] for i in range(symbols)]) * TOP

    def send(self, values, carriers=None):
        carriers = self.width.data if carriers is None else carriers
        f = np.zeros((self.symbols, self.fft), complex)
        f[:, carriers % self.fft] = values
        t = (np.fft.ifft(f, axis=1) * np.sqrt(self.fft))[:, self.where] * self.shape
        out = np.zeros(self.length + self.over, complex)
        for i, part in enumerate(t):
            out[i * self.span:i * self.span + len(part)] += part
        return out[:self.length]

    def back(self, x):
        x = np.concatenate((x, np.zeros(self.over)))
        lead = self.where[0]
        size = -(-(lead + len(self.shape)) // self.fft) * self.fft
        out = np.empty((self.symbols, self.fft), complex)
        for i in range(self.symbols):
            row = np.zeros(size, complex)
            row[lead:lead + len(self.shape)] = x[i * self.span:i * self.span + len(self.shape)] * self.shape
            out[i] = row.reshape(-1, self.fft).sum(0)
        return (np.fft.fft(out, axis=1) / np.sqrt(self.fft))[:, self.width.data % self.fft]


class Symbols:
    """A reader with an FFT: `starts` (s) of the useful parts of its symbols, `step` Hz between carriers, `carriers` in Hz.

    `prefix`: its own guard interval. It may begin anywhere in there and has to get the same values, so the signal
    must be right for all of it: asked for every half microsecond, up to 0.1 us from the beginning."""
    def __init__(self, frame, starts, step, carriers, prefix):
        self.size = int(round(frame.rate / step))
        self.bins = np.round(np.asarray(carriers) / step).astype(int)
        most = max(prefix - .1e-6, 0.)
        self.sooner = np.linspace(0, most, 1 + int(np.ceil(most / .55e-6)))
        self.length, self.parts, self.weight = frame.length, [], len(self.sooner) ** -.5
        for start in starts:
            for sooner in self.sooner:
                at = int(round((start - sooner) * frame.rate))
                if at < 0 or at + self.size > frame.length:
                    raise ValueError('a symbol lies outside the frame')
                self.parts.append((at, self.weight * np.exp(2j * np.pi * self.bins * step * (start - at / frame.rate))))

    def spread(self, wanted):
        return np.repeat(wanted, len(self.sooner), axis=0) * self.weight

    def read(self, x):
        return np.stack([(np.fft.fft(x[at:at + self.size]) / np.sqrt(self.size))[self.bins % self.size] * turn for at, turn in self.parts])

    def back(self, values):
        out = np.zeros(self.length, complex)
        for (at, turn), v in zip(self.parts, values):
            f = np.zeros(self.size, complex)
            f[self.bins % self.size] = v * turn.conj()
            out[at:at + self.size] += np.fft.ifft(f) * np.sqrt(self.size)
        return out


class Bands:
    """A reader for signals of any kind side by side: what lies in the `bands` (middle, width in Hz from the channel's middle) counts, at any time from
    `first` to `last` seconds of the frame. It looks through windows of 1 / `step` that overlap by half, with a smooth rise and fall, so what is right
    here is right for every receiver that filters out one of the bands. `wanted` is the signal itself, frame.rate values per second."""
    def __init__(self, frame, bands, first=None, last=None, step=30e3):
        self.length, self.size, hop = frame.length, int(round(frame.rate / step)), int(round(frame.rate / step / 2))
        k = np.arange(-self.size // 2, self.size // 2)
        self.bins = k[np.any([abs(k * step - m) <= w / 2 for m, w in bands], 0)]
        self.taper = np.sin(np.pi * (np.arange(self.size) + .5) / self.size)
        a, b = int(frame.span if first is None else first * frame.rate), int(frame.length if last is None else last * frame.rate)
        self.parts = [(at, 1.) for at in range(max(a - hop, 0), min(b, frame.length) - self.size + 1, hop)]

    def spread(self, wanted):
        return self.read(wanted)

    def read(self, x):
        return np.stack([(np.fft.fft(x[at:at + self.size] * self.taper) / np.sqrt(self.size))[self.bins % self.size] for at, _ in self.parts])

    def back(self, values):
        out, f = np.zeros(self.length, complex), np.zeros(self.size, complex)
        for (at, _), v in zip(self.parts, values):
            f[self.bins % self.size] = v
            out[at:at + self.size] += np.fft.ifft(f) * np.sqrt(self.size) * self.taper
        return out


class Several:
    """Readers of different kinds at once, each for its own part of the spectrum. What is wanted is then a list, one entry for each."""
    def __init__(self, readers):
        self.readers = readers
        self.ends = np.cumsum([len(r.parts) * len(r.bins) for r in readers])

    def spread(self, wanted):
        return np.concatenate([r.spread(w).ravel() for r, w in zip(self.readers, wanted)])

    def read(self, x):
        return np.concatenate([r.read(x).ravel() for r in self.readers])

    def back(self, values):
        return sum(r.back(v.reshape(len(r.parts), -1)) for r, v in zip(self.readers, np.split(values, self.ends[:-1])))


def windows(reader):
    """All of a reader's windows: first sample, length, bins, factor and weight of each bin, taper."""
    if isinstance(reader, Several):
        return [w for r in reader.readers for w in windows(r)]
    each = getattr(reader, 'each', np.ones((len(reader.parts), len(reader.bins))))
    taper = getattr(reader, 'taper', np.ones(reader.size))
    return [(at, reader.size, reader.bins % reader.size, turn * e, e > 0, taper) for (at, turn), e in zip(reader.parts, each)]
