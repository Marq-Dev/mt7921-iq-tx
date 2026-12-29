# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The carriers of Wi-Fi 6 at 20, 40 and 80 MHz, for one user with 1024-QAM and LDPC at rate 5/6 (MCS 11)."""
import numpy as np

from . import he, ldpc

M = 10                                               # bits per carrier: 1024-QAM


class Width:
    """One channel width: carriers 78.125 kHz apart, guard interval 0.8 us."""
    def __init__(self, mhz, pilots, first, last, step):
        self.rate, self.fft, self.guard = mhz * 1_000_000, mhz * 64 // 5, mhz * 4 // 5
        self.span = self.fft + self.guard
        self.pilots = np.array(sorted(s * k for s in (-1, 1) for k in pilots))
        self.data = np.array([k for k in range(-last, last + 1) if abs(k) >= first and k not in self.pilots])
        n = len(self.data)
        self.tones = n + len(self.pilots)
        self.spread = step * (np.arange(n) % (n // step)) + np.arange(n) * step // n      # carrier of the k-th point
        self.sent, self.per = n * M, n * M * 5 // 6                    # coded and data bits per symbol
        self.signs = np.tile(he.SIGNS, len(self.pilots) // 8)


W80 = Width(80, (24, 92, 158, 226, 266, 334, 400, 468), 3, 500, 20)
W40 = Width(40, (10, 36, 78, 104, 144, 170, 212, 238), 3, 244, 12)
W20 = Width(20, (22, 48, 90, 116), 2, 122, 9)
WIDTHS = {20: W20, 40: W40, 80: W80}


def size(symbols, width):
    """Bytes of a single frame with its check sum that fills this many symbols."""
    ldpc.blocks(symbols * width.per, symbols * width.sent)       # raises if the length is not simple
    return (symbols * width.per - 16) // 8 - 4
