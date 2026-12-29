# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The LDPC code of Wi-Fi with 1944 bits and rate 5/6, for Wi-Fi 6 frames with 1024-QAM.

Written from the published standard (IEEE 802.11-2020, 19.3.11.7 and annex F, IEEE 802.11ax-2021, 27.3.12.5). The table was checked
against frames that the adapter sent (docs/wifi-frames.md)."""
from functools import lru_cache

import numpy as np

from .fit import Matrix, follow

N, K, Z = 1944, 1620, 81
TABLE = '''13 48 80 66 4 74 7 30 76 52 37 60 - 49 73 31 74 73 23 - 1 0 - -
69 63 74 56 64 77 57 65 6 16 51 - 64 - 68 9 48 62 54 27 - 0 0 -
51 15 0 80 24 25 42 54 44 71 71 9 67 35 - 58 - 29 - 53 0 - 0 0
16 29 36 41 44 56 59 37 50 24 - 65 4 65 52 - 4 - 73 52 1 - - 0'''


@lru_cache
def parity():
    """324 x 1620: parity bits from information bits."""
    h = np.zeros((4 * Z, 24 * Z), np.uint8)
    for r, line in enumerate(TABLE.split('\n')):
        for c, v in enumerate(line.split()):
            if v != '-':
                h[r * Z + np.arange(Z), c * Z + (np.arange(Z) + int(v)) % Z] = 1
    a = np.concatenate((h[:, K:], h[:, :K]), 1)
    for i in range(4 * Z):                           # Gauss: the parity part becomes the identity
        row = i + int(a[i:, i].argmax())
        if not a[row, i]:
            raise ValueError('not invertible')
        a[[i, row]] = a[[row, i]]
        others = np.flatnonzero(a[:, i])
        others = others[others != i]
        a[others] ^= a[i]
    return a[:, 4 * Z:]


@lru_cache
def packed():
    """The same for fit.py."""
    return Matrix(parity())


def blocks(data_bits, sent_bits):
    """For each code word: information bits, parity bits sent, and how many are sent again."""
    n = -(-data_bits // K)
    short = n * K - data_bits
    left_out = max(0, n * N - sent_bits - short)
    checks = n * (N - K)
    if left_out > .3 * checks or (left_out > .1 * checks and short < 1.2 * left_out * 5):
        raise ValueError('this length needs the extra symbol segment')
    again = max(0, sent_bits - checks - data_bits)
    share = lambda total: [total // n + (i < total % n) for i in range(n)]
    return [(K - s, N - K - p, r) for s, p, r in zip(share(short), share(left_out), share(again))]


def word(data, checks, again):
    """One code word as it is sent."""
    full = np.zeros(K, np.uint8)
    full[:len(data)] = data
    out = np.concatenate((data, follow(packed(), full)[:checks]))
    return np.concatenate((out, np.resize(out, again)))


def encode(data, sent_bits):
    out, at = [], 0
    for k, checks, again in blocks(len(data), sent_bits):
        out.append(word(np.asarray(data[at:at + k], np.uint8), checks, again))
        at += k
    return np.concatenate(out)
