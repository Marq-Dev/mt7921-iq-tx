# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Bits that follow from others by a matrix, and how to make the important ones of them right. fit.c does it, or without a compiler Python,
some 20 times slower."""
import ctypes
from functools import cache

import numpy as np

from .. import native


@cache
def _native():
    """fit.c, or None without a compiler."""
    p, n = ctypes.c_void_p, ctypes.c_long
    try:
        return native.declare(native.library('frames/fit'), 'fit_', {
            'pack': (None, p, n, n, n, p), 'follow': (None, p, n, n, n, p, p), 'bits': (ctypes.c_int, p, p, n, n, p, p, n, p, p, p)})
    except FileNotFoundError:
        return None


class Matrix:
    """Single bits, rows x columns, also in the form that the C program takes. `matrix[:rows, :columns]` of it costs nothing."""
    def __init__(self, bits, packed=None):
        self.bits, self.shape, self.packed = bits, bits.shape, packed
        if packed is None and _native():
            bits = np.ascontiguousarray(bits, np.uint8)
            self.tall = (len(bits) + 63) // 64
            self.packed = np.empty((bits.shape[1], self.tall), np.uint64)
            _native().fit_pack(bits.ctypes.data, *bits.shape, self.tall, self.packed.ctypes.data)

    def __getitem__(self, part):
        rows, columns = part
        out = Matrix(self.bits[rows, columns], self.packed if self.packed is None else self.packed[columns])
        if self.packed is not None:
            out.tall = self.tall
        return out


def follow(matrix, data):
    """matrix times data, single bits."""
    m = matrix if isinstance(matrix, Matrix) else Matrix(matrix)
    if m.packed is None:
        return (m.bits @ np.asarray(data, np.int64) & 1).astype(np.uint8)
    data, out = np.ascontiguousarray(data, np.uint8), np.empty(m.shape[0], np.uint8)
    _native().fit_follow(m.packed.ctypes.data, *m.shape, m.tall, data.ctypes.data, out.ctypes.data)
    return out


def fit(info, matrix, base, wanted, rank, rows, fixed):
    """Changes unimportant ones of the bits `info` until the important ones of the bits that follow from them, `matrix` times `info` plus `base`,
    are as `wanted`. `rank`, `rows`: importance of both kinds, 0 the highest. `fixed`: must stay."""
    m = matrix if isinstance(matrix, Matrix) else Matrix(matrix)
    wrong = follow(m, info) ^ base ^ wanted
    columns = np.argsort(rank, kind='stable')
    columns = columns[~np.asarray(fixed, bool)[columns]]                         # least important last
    if m.packed is None:
        return _slowly(info, m.bits, wrong, rank, rows, columns)
    out, order = np.array(info, np.uint8), np.argsort(rows, kind='stable').astype(np.int64)
    rank, rows, wrong, columns = (np.ascontiguousarray(v, t) for v, t in ((rank, np.float64), (rows, np.float64), (wrong, np.uint8), (columns, np.int64)))
    if _native().fit_bits(out.ctypes.data, m.packed.ctypes.data, m.shape[0], m.tall, wrong.ctypes.data, columns.ctypes.data, len(columns), rank.ctypes.data,
                    order.ctypes.data, rows.ctypes.data):
        raise MemoryError
    return out


def _slowly(info, matrix, wrong, rank, rows, columns):
    packed = np.packbits(matrix[:, columns], axis=1, bitorder='little')
    kept = {}
    for r in np.argsort(rows, kind='stable'):
        mask, value = int.from_bytes(packed[r].tobytes(), 'little'), int(wrong[r])
        while mask:
            top = mask.bit_length() - 1
            if top not in kept:
                if rank[columns[top]] > rows[r]:
                    kept[top] = mask, value
                break
            mask, value = mask ^ kept[top][0], value ^ kept[top][1]
    change = 0
    for top in sorted(kept):
        mask, value = kept[top]
        change |= (value ^ (mask & change).bit_count() & 1) << top
    out = info.copy()
    out[columns] ^= np.array([change >> i & 1 for i in range(len(columns))], np.uint8)
    return out
