# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Several Wi-Fi frames joined into one transmission (A-MPDU): its bytes, and which of its bits are ours to choose.

In front of each frame the MAC puts a delimiter of 4 bytes, behind it a check sum of 4 bytes, and it fills up to 4 bytes. Behind the last one
it puts empty delimiters with the end-of-frame bit until the symbols are full, the last of them cut off (measured). Delimiters and headers are
known beforehand. A check sum depends on all of its frame, but in a linear way (IEEE 802.11-2020, 9.2.4.8 and 9.7), so encoder.py can choose the
bits before it so that it comes out as they need it."""
from functools import lru_cache
import itertools
import struct
import zlib

import numpy as np

from . import he

UNIT = 128                                           # bytes in which the MAC plans (measured on the MT7996 by SQ6EMM). Whole ones suit any planning
HEADER = 26                                          # QoS data
DURATION = 36                                        # us. What our chip writes there itself when an answer is expected (measured)
TO, FROM = bytes.fromhex('020000000001'), bytes.fromhex('020000000002')


def header(number, tid=0, again=False):
    """QoS data from and to our made-up addresses. `again`: as the MAC changes it when it sends the frame once more."""
    return struct.pack('<BBH', 0x88, 8 * again, DURATION) + TO + FROM + FROM + struct.pack('<HH', (number & 0xfff) << 4, tid)


def free():
    """Which bits of `header` nobody needs: the three addresses, except the two bits in each that say "one station" and "made up, not from a maker"."""
    out = np.zeros(8 * HEADER, bool)
    for a in (4, 10, 16):
        out[8 * a + 2:8 * a + 48] = True
    return out


def bits_of(data):
    return np.unpackbits(np.frombuffer(data, np.uint8), bitorder='little')


def bytes_of(bits):
    return np.packbits(bits, bitorder='little').tobytes()


def sizes(symbols, per, count):
    """Bytes of each frame without its check sum: `count` frames that fill `symbols` symbols of `per` data bits as far as whole units go."""
    units = (symbols * per - 16) // 8 // UNIT
    share = [units // count + (i < units % count) for i in range(count)]
    return [UNIT * s - 8 for s in share]


@lru_cache
def effect():
    """What one bit of a message does to its check sum: [bytes behind the bit's own][bit in the byte], 32 bits in the order they are sent."""
    out = np.empty((260, 8, 32), np.uint8)
    for behind in range(260):
        nothing = zlib.crc32(bytes(behind + 1))
        for b in range(8):
            out[behind, b] = bits_of((zlib.crc32(bytes([1 << b]) + bytes(behind)) ^ nothing).to_bytes(4, 'little'))
    return out


class Layout:
    """The data bits of one transmission, the 16 service bits first. `fixed`: known beforehand, as in `value`. The rest is ours, or a check sum."""
    def __init__(self, total, frames, alone=False, free=None, gaps=()):
        """`frames`: (bytes without check sum, header) each. `alone`: a single frame that says so in its delimiter. `free`: bits of the header that are
        ours, too. `gaps`: bytes of empty delimiters that the chip puts behind the first frame, the second, ..."""
        self.total, self.frames = total, []
        self.value, self.fixed = np.zeros(total, np.uint8), np.ones(total, bool)
        at, room = 16, 16 + (total - 16) // 8 * 8
        for (size, head), gap in itertools.zip_longest(frames, gaps, fillvalue=0):
            self.value[at:at + 32] = bits_of(he.delimiter(size + 4, alone))
            begin, end = at + 32, at + 32 + 8 * size
            self.value[begin:begin + 8 * len(head)] = bits_of(head)
            self.fixed[begin + 8 * len(head):end + 32] = False
            if free is not None:
                self.fixed[begin:begin + 8 * len(head)] = ~free
            self.frames.append((begin, end))
            at = end + 32
            if at > total:
                raise ValueError('too long')
            at += 8 * (-size % 4)
            self.value[at:at + 8 * gap] = np.resize(bits_of(he.delimiter(0, False)), 8 * gap)
            at += 8 * gap
        self.value[at:room] = np.resize(bits_of(he.delimiter(0)), max(room - at, 0))

    def rule(self, data, begin, end, a, b):
        """For the code word that holds data bits `begin` to `end`, and the frame from `a` to `b` that ends in it: the check sum's bits as a sum of the
        code word's bits. Returns (which bits of the code word are the check sum, the matrix, what the rest of the frame gives)."""
        inside = np.arange(max(a, begin), b)
        some = data[a:b].copy()
        some[inside - a] = 0
        rest = bits_of(zlib.crc32(bytes_of(some)).to_bytes(4, 'little'))
        where = b + np.arange(min(32, end - b))
        table = np.zeros((32, end - begin), np.uint8)
        table[:, inside - begin] = effect()[(b - 1 - inside) // 8, (inside - a) % 8].T
        return where - begin, table[:len(where)], rest[:len(where)]


def psdu(bodies, total, gaps=()):
    """The bytes as the MAC puts them together, from frames without check sum. `gaps`: as in Layout."""
    size = (total - 16) // 8
    out = b''.join(he.delimiter(len(f) + 4, False) + f + zlib.crc32(f).to_bytes(4, 'little') + bytes(-len(f) % 4) + he.delimiter(0, False) * (gap // 4)
                   for f, gap in itertools.zip_longest(bodies, gaps, fillvalue=0))
    return (out + he.delimiter(0) * (max(size - len(out), 0) // 4 + 1))[:size]


def split(data, places=False):
    """The frames with a right check sum in the bytes of a transmission. `places`: with the byte where each delimiter lies."""
    out, at = [], 0
    while at + 4 <= len(data):
        v = data[at] | data[at + 1] << 8
        size = v >> 4 | (v >> 2 & 3) << 12
        if data[at:at + 4] not in (he.delimiter(size, False), he.delimiter(size, True)):
            at += 4
            continue
        f = data[at + 4:at + 4 + size]
        if size > 4 and len(f) == size and zlib.crc32(f[:-4]) == int.from_bytes(f[-4:], 'little'):
            out.append((at, f[:-4]) if places else f[:-4])
        at += 4 + (size + 3 & ~3)
    return out


def scrambled(sizes, mhz=20):
    """By how many bits the chip's scrambler goes on in a joined transmission of `mhz` width with frames of so many bytes, without check sums:
    up to the last quarter symbol that is needed (measured, MCS 11 with LDPC)."""
    per, quarter = {20: (1950, 500), 40: (3900, 1000), 80: (8166, 2000)}[mhz]
    whole, rest = divmod(16 + 8 * sum(z + 8 for z in sizes), per)
    return whole * per + (per if rest > 3 * quarter else -(-rest // quarter) * quarter)
