# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""An I/Q signal up to 20 MHz wide, cut into Wi-Fi 6 transmissions that follow each other without a break.

The signal: complex values, 20 million per second, its middle is the channel's middle. Rules, because Wi-Fi's frame is around it:
- What counts lies in bands. Outside of them we send what the frame needs. Best up to 1 MHz wide, or up to 1.8 if they fit between two of Wi-Fi's
  pilots, with 0.1 MHz or more between two of them.
- At least 0.07 MHz away from each pilot, steady tones 1.72, 3.75, 7.03 and 9.06 MHz from the middle on both sides, and from the middle itself.
- After each transmission the signal is gone for a while. It goes on underneath, so nothing shifts. If the chip hears somebody else in such a pause,
  it waits, and everything after that comes later."""
import numpy as np

from . import joined, ofdm, waveform, width
from .descriptor import LARGEST
from .encoder import Encoder, carriers_of_bytes

RATE, GUARD, STEP = 20_000_000, .4e-6, 62.5e3        # values per second, Wi-Fi's guard interval (code 3), the grid on which the signal is compared
PREAMBLE, LEVEL = 864, 16.                           # values before the first data symbol, strength of an occupied carrier in level units
PAUSE = 704.5                                        # values after the last symbol, 35.225 us (measured at 20 MHz with a wait of 8 us)
JOINED = 180                                         # so many more after several joined frames, 9 us, one of Wi-Fi's time slots (measured)


def rules(bands):
    """What speaks against these bands, (middle, width) in Hz. The first list forbids them, the second only costs quality."""
    wrong, poor, edge = [], [], max(width.W20.data) * waveform.SPACING
    for m, w in bands:
        name = f'{m / 1e6:+.2f} MHz'
        if abs(m) + w / 2 > edge or w <= 0:
            wrong.append(f'{name}: outside of {edge / 1e6:.2f} MHz')
        if w > 1.9e6:
            poor.append(f'{name}: wider than 1.8 MHz')
        if any(abs(p * waveform.SPACING - m) < w / 2 + 70e3 for p in width.W20.pilots):
            poor.append(f"{name}: one of Wi-Fi's pilots lies in it, or less than 0.07 MHz beside it")
        if abs(m) < w / 2 + 80e3:
            poor.append(f'{name}: covers the empty middle')
    order = sorted(bands)
    for (a, wa), (b, wb) in zip(order, order[1:]):
        if b - wb / 2 - a - wa / 2 < 90e3:
            poor.append(f'{a / 1e6:+.2f} and {b / 1e6:+.2f} MHz: less than 0.1 MHz between them')
    return wrong, poor


def _three_times(x):
    """At three times the rate, which is what the encoder works with."""
    n = len(x)
    f = np.fft.fft(x)
    return np.fft.ifft(np.concatenate((f[:(n + 1) // 2], np.zeros(2 * n), f[(n + 1) // 2:]))) * 3


class Plan:
    """How a transmission of 20 MHz is built. `bands`: (middle, width) in Hz. `symbols`: 31 are 0.41 ms, 124 are 1.64 ms and need four joined frames.

    `before`: bits that the chip's scrambler has seen since the vendor firmware was loaded, 0 if nothing was sent yet."""
    def __init__(self, bands, symbols=31, before=0):
        if wrong := rules(bands)[0]:
            raise ValueError('; '.join(wrong))
        self.bands, self.symbols, w = [tuple(b) for b in bands], symbols, width.W20
        self.frame, self.total = waveform.Frame(w, symbols, GUARD), symbols * w.per
        self.reader = waveform.Bands(self.frame, self.bands, step=STEP)
        self.encoder = Encoder(self.frame, self.reader)
        count = max(1, int(np.ceil((self.total / 8 - 100) / LARGEST)))
        self.sizes = self.encoder.sizes(count, LARGEST, joined.free())
        self.layout = joined.Layout(self.total, [(z, joined.header(k + 1)) for k, z in enumerate(self.sizes)], free=joined.free())
        self.span = symbols * self.frame.span // waveform.TIMES                  # values that a transmission carries
        self.pace = self.span + PREAMBLE + PAUSE + JOINED * (count > 1)          # from one transmission to the next
        self.starts = [ofdm.starts([0], before + i * self.total)[0] for i in range(127)]       # the scrambler, by the number of the transmission

    def carried(self, signal, number):
        """The values that this transmission carries, out of the whole signal. They may lie between its values."""
        at = number * self.pace + PREAMBLE
        whole = int(at)
        x = np.array(signal[whole - 64:whole + self.span + 64])
        if len(x) < self.span + 128:
            raise IndexError('the signal is over')
        if at > whole:
            x = np.fft.ifft(np.fft.fft(x) * np.exp(2j * np.pi * np.fft.fftfreq(len(x)) * (at - whole)))
        return x[64:64 + self.span]

    def count(self, values):
        """How many transmissions a signal of so many values fills."""
        return max(0, int((values - PREAMBLE - self.span - 65) // self.pace) + 1)

    def strength(self, x, level=LEVEL):
        """The factor that brings the strongest band to the level that suits the encoder."""
        f = np.fft.fftfreq(len(x), 1 / RATE)
        p = abs(np.fft.fft(x)) ** 2 / len(x) ** 2
        most = max(p[abs(f - m) <= w / 2].sum() / (w / waveform.SPACING) for m, w in self.bands)
        return float(level * np.sqrt(1 / self.frame.fft / max(most, 1e-30)))

    def frames(self, x, number, factor):
        """The frames of transmission `number` for the values `x` that it carries (`carried`). About 40 ms on one core."""
        return self.encoder.bodies(_three_times(x * factor)[:self.frame.length], 1., self.starts[number % 127], self.layout)

    def error(self, frames, number, x, factor):
        """What the antenna gets from these frames, against the signal: error in dB for each band. Calculated."""
        f, w, wanted = self.frame, width.W20, _three_times(x * factor)[:self.frame.length]
        values = carriers_of_bytes(joined.psdu(frames, self.total), self.symbols, self.starts[number % 127], w)
        off, there = self.reader.read(f.send(values) + f.send(f.pilots, w.pilots) - wanted), self.reader.read(wanted)
        hz, out = self.reader.bins * STEP, []
        for m, wide in self.bands:
            k = abs(hz - m) <= wide / 2
            out.append(10 * np.log10((abs(off[:, k]) ** 2).sum() / max((abs(there[:, k]) ** 2).sum(), 1e-30)))
        return out
