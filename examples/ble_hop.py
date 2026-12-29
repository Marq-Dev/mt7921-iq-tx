# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""One Bluetooth Low Energy packet on each of the 40 channels in 15.4 ms, while the synthesizer stays at 2441 MHz (docs/tone-hopping.md).

    python3 examples/ble_hop.py make hop.u32 --rounds 10
    mt7921tx tones hop.u32 --mhz 2441 --transmit                                  # into a cable with attenuators
    python3 examples/ble_hop.py read recording.cs8 --mhz 2411 --rate 20e6         # what a receiver tuned to 2411 MHz got

A receiver with 20 MS/s hears ten channels at a time, so four recordings show all of them.
"""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from pathlib import Path
import sys

import numpy as np

import ble
from mt7921tx import samples, tones

OSCILLATOR = 2441e6                                  # the only place from which the generator reaches all 40 channels
SLOT = 2048                                          # words from one packet to the next: 384 us
MOST = 100                                           # rounds


def words(rounds):
    """For the tone generator. Each packet is on another channel than the one before, and says which it is."""
    count = rounds * len(ble.CHANNELS)
    lasts, out = tones.ticks(count * SLOT), []       # some words last a little longer, at known places
    for n in range(count):
        mhz = ble.CHANNELS[n * 7 % len(ble.CHANNELS)]
        x = tones.upsample(np.pad(ble.gfsk(ble.packet(f'{n:5} {mhz} MHz'.encode(), mhz)), 50, 'edge'), ble.RATE)
        steps, levels = tones.search(x, mhz * 1e6 - OSCILLATOR, .7e6, near=6, keep=24, lasts=lasts[n * SLOT:(n + 1) * SLOT])
        # Silence with step 0 between two packets, so that each one begins with phase 0
        out += [tones.pack(steps, levels, tones.LEVEL), tones.silence(SLOT - len(steps))]
    return np.concatenate(out)


def read(x, middle, rate):
    """{MHz: [packets that were read right, damaged ones]} in a recording around `middle`, for each channel within it."""
    if rate != ble.RATE:
        x = samples.resample(x, rate, ble.RATE)
    out, piece, over = {}, 400_000, 8000
    for mhz in ble.CHANNELS:
        if abs(mhz * 1e6 - middle) > min(rate, ble.RATE) / 2 - .6e6:
            continue
        right, damaged, last = 0, 0, -over
        for a in range(0, len(x), piece):
            part = x[a:a + piece + over]
            part = part * np.exp(-2j * np.pi * (mhz * 1e6 - middle) / ble.RATE * (a + np.arange(len(part))))
            for at, sender, text, whole in ble.read(part, mhz):
                if sender != ble.SENDER or a + at < last + 3000:       # somebody else's, or the same one from the piece before
                    continue
                last = a + at
                right += whole and text.endswith(f'{mhz} MHz'.encode())
                damaged += not whole
        out[mhz] = [right, damaged]
    return out


if __name__ == '__main__':
    p = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest='command', required=True)
    c = commands.add_parser('make')
    c.add_argument('file', type=Path)
    c.add_argument('--rounds', type=int, default=10, choices=range(1, MOST + 1), metavar='N')
    c = commands.add_parser('read')
    c.add_argument('file', type=Path)
    c.add_argument('--mhz', type=float, required=True)
    c.add_argument('--rate', type=float)
    c.add_argument('--kind', choices=samples.KINDS)
    a = p.parse_args()
    if a.command == 'make':
        made = words(a.rounds)
        made.tofile(a.file)
        print(f'{a.rounds * len(ble.CHANNELS)} packets, {len(made) * tones.EVERY * 1e3:.1f} ms', file=sys.stderr)
    else:
        path, kind, rate, _ = samples.about(a.file, a.rate, a.kind)
        for mhz, (right, damaged) in read(samples.numbers(path.read_bytes(), kind), a.mhz * 1e6, rate).items():
            print(f'{mhz} MHz: {right} right, {damaged} damaged')
