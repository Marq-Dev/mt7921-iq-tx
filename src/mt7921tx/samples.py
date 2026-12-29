# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""I/Q files, and what has to be done to samples before the player can have them.

The player holds every value until the next one. That weakens the outer frequencies, which is made up for here, and leaves copies of
the signal one sample rate away. This is the reference in plain numpy. The live path does the same in C, piece by piece (stream.py)."""
from fractions import Fraction
import json
from pathlib import Path

import numpy as np

from . import generator, regs

PEAK = 1000                                          # largest I/Q value used, of 1024
EDGE = .05                                           # the outer part of the band where the filter goes down
LEAST_LEVEL = -40.                                   # dB
TYPES = {'.cs8': 'cs8', '.cu8': 'cu8', '.cs16': 'cs16', '.c16': 'cs16', '.cf32': 'cf32', '.fc32': 'cf32', '.cfile': 'cf32'}
SIGMF = {'ci8': 'cs8', 'cu8': 'cu8', 'ci16_le': 'cs16', 'cf32_le': 'cf32'}
KINDS = {'cs8': 'i1', 'cu8': 'u1', 'cs16': '<i2', 'cf32': '<f4'}


def about(path, rate=None, kind=None):
    """The file with the samples, their kind and rate, and the frequency they were recorded at, if anything says so.

    Knows .cs8 (HackRF), .cu8 (RTL-SDR), .cs16, .c16 (PortaPack, with its .TXT), .cf32, .fc32, .cfile and SigMF."""
    path, middle = Path(path), None
    if path.suffix in ('.sigmf-data', '.sigmf-meta'):
        meta = json.loads(path.with_suffix('.sigmf-meta').read_text())
        kind = kind or SIGMF.get(meta['global']['core:datatype'])
        rate = rate or meta['global'].get('core:sample_rate')
        middle = (meta.get('captures') or [{}])[0].get('core:frequency')
        path = path.with_suffix('.sigmf-data')
    else:
        kind = kind or TYPES.get(path.suffix.lower())
        for side in (path.with_suffix('.TXT'), path.with_suffix('.txt')):
            if path.suffix.lower() == '.c16' and side.is_file():
                said = dict(line.split('=', 1) for line in side.read_text().split() if '=' in line)
                rate, middle = rate or float(said['sample_rate']), float(said.get('center_frequency', 0)) or None
                break
    if kind not in KINDS:
        raise ValueError(f'unknown kind of I/Q file: {path.name}')
    if not rate:
        raise ValueError('the file does not say its sample rate, please give it')
    return path, kind, float(rate), middle


def numbers(data, kind):
    """Bytes as complex values. 1.0, or the largest whole number, is full strength."""
    x = np.frombuffer(data, KINDS[kind]).astype(np.float32)
    x = (x - 127.5) / 127.5 if kind == 'cu8' else x if kind == 'cf32' else x / (128 if kind == 'cs8' else 32768)
    return x.astype(np.float32).view(np.complex64)


def loudest(path, kind):
    """The largest I or Q value in a file."""
    size, most = np.dtype(KINDS[kind]).itemsize * 2, 0.
    with open(path, 'rb') as f:
        while data := f.read(size << 20):
            x = numbers(data[:len(data) // size * size], kind)
            if len(x) and not np.isfinite(x).all():
                raise ValueError('the file has values that are not numbers')
            most = max(most, float(abs(x.real).max(initial=0)), float(abs(x.imag).max(initial=0)))
    if not most:
        raise ValueError('the file is empty, or silent')
    return most


def room(offset):
    """How far values may go from `offset` without leaving the range that the player takes."""
    if (out := min(PEAK, 2048 + offset.real, 1024 - offset.real, 1024 - abs(offset.imag))) < 1:
        raise ValueError('the offset leaves no room for the signal')
    return out


def resample(x, old, new, flat=False):
    """From one sample rate to another, in overlapping pieces. `flat`: make up for holding every value.

    Keeps what fits both rates, going down over the outermost 5 %."""
    ratio = Fraction(new / old).limit_denominator(20000)             # exact for the player's rates
    up, down = ratio.numerator, ratio.denominator
    trim = -(-4096 // max(up, down))                 # a piece: 8 of these in, the outer two thrown away
    size, made = 8 * trim * down, 8 * trim * up
    f, edge = np.fft.fftfreq(size, 1 / old), min(old, new) / 2
    keep = np.cos(np.pi / 2 * np.clip((abs(f) / edge - 1 + EDGE) / EDGE, 0, 1)) ** 2
    if flat:
        keep = keep / np.sinc(np.clip(f / new, -.5, .5))
    m, count = min(size, made) // 2, round(len(x) * new / old)
    x = np.concatenate((np.zeros(trim * down, x.dtype), x, np.zeros(size, x.dtype)))
    out = []
    for a in range(0, len(x) - size, 6 * trim * down):
        spectrum, wide = np.fft.fft(x[a:a + size]) * keep, np.zeros(made, complex)
        wide[:m], wide[-m:] = spectrum[:m], spectrum[-m:]
        out.append((np.fft.ifft(wide) * made / size)[trim * up:-trim * up].astype(np.complex64))
    out = np.concatenate(out)
    return np.pad(out, (0, max(0, count - len(out))))[:count]


def turn(x, hz, rate):
    """Shifted in frequency."""
    out = np.empty(len(x), np.complex64)
    for a in range(0, len(x), 1 << 20):              # in pieces, for memory and for exact phases
        n = np.arange(a, min(len(x), a + (1 << 20)))
        out[a:a + len(n)] = x[a:a + len(n)] * np.exp(2j * np.pi * ((hz / rate * n) % 1))
    return out


def values(x, old, period, shift=0., mhz=2437, ppm=0., offset=generator.NULL, level=0.):
    """Whole I/Q values for the player, one every `period`, `shift` Hz above the middle, and the loudest one as strong as fits.

    ppm: how much too low the adapter's frequency is. offset: what takes the generator's own constant off (generator.null). level: dB, 0 to -40."""
    if not LEAST_LEVEL <= level <= 0:
        raise ValueError('a level from -40 to 0 dB')
    new = regs.TICKS / period
    y = turn(resample(x, old, new, True), shift + mhz * ppm, new)
    top = max(abs(y.real).max(), abs(y.imag).max())
    if not top > 0:
        raise ValueError('nothing is left of the signal')
    strength = room(offset) * 10 ** (level / 20) / top
    return np.rint(y.real * strength + offset.real) + 1j * np.rint(y.imag * strength + offset.imag)


def words(x):
    """Whole I/Q values as words for TONE_DC, without marks."""
    return (x.real.astype(np.int64) & 0xfff | (x.imag.astype(np.int64) & 0xfff) << 16).astype(np.uint32)


def iq(w):
    """The I/Q values in words."""
    i, q = ((w >> s & 0xfff).astype(np.int32) for s in (0, 16))
    return (i ^ 0x800) - 0x800 + 1j * ((q ^ 0x800) - 0x800)
