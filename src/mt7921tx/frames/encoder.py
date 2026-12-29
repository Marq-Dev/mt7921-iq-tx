# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Frame contents whose waveform is right wherever somebody reads it (waveform.py).

A least-squares problem gives the best carrier values. But a sixth of all bits are check bits of the error correction, and the headers are given.
So the code words are chosen one after the other, and in each the bits that matter least are changed until the important check bits are as wanted.

    frame = waveform.Frame(width.W20, 27)
    encoder = Encoder(frame, waveform.Bands(frame, [(-5.4e6, 1e6), (5.4e6, 1e6)]))
    body = encoder.body(signal, factor, joined.header(1), start)

`signal`: frame.rate values per second, frame.length of them. `factor`: its strength, so that an occupied carrier has about half of the largest
level. `start`: the scrambler's start value (ofdm.starts). plan.py does all that for a signal of any length."""
import zlib

import numpy as np

from . import he, joined, ldpc, ofdm
from .fit import fit
from .waveform import TOP, windows
from .width import M, size

LEVELS = np.array(ofdm.levels(M // 2))
TOP_LEVEL = 31


def _nearest(points):
    """The nearest 1024-QAM points: their bits, and for each bit how much further the point with the other value is, and how strong."""
    bits, worse, big = np.empty((len(points), M), np.uint8), np.empty((len(points), M)), np.empty((len(points), M))
    for a, axis in enumerate((points.real, points.imag)):
        near = np.abs(axis[:, None] - LEVELS).argmin(1)
        bits[:, 5 * a:5 * a + 5] = near[:, None] >> np.arange(5)[::-1] & 1
        for b in range(5):
            other = LEVELS[near ^ 1 << 4 - b]
            worse[:, 5 * a + b], big[:, 5 * a + b] = (other - axis) ** 2 - (LEVELS[near] - axis) ** 2, np.abs(other)
    return bits.ravel(), worse.ravel(), big.ravel()


class Encoder:
    """Chooses the code words one after the other, each knowing how much of its errors the later ones can still make good. That takes a
    preparation of 1 to 2 s for each frame length and reader. `small` keeps the filling from growing without need.

    The least-squares problem is a chain: a code word shares the other system's symbols with the next few only. Taking the last one
    out, then the one before it and so on, leaves for each the price of an error on each of its points (`price`), and the way from the
    earlier ones' errors to its own best values. Then the choice goes from the first to the last."""
    def __init__(self, frame, reader, small=1e-2):
        self.frame, self.reader, w = frame, reader, frame.width
        self.pilots = reader.read(frame.send(frame.pilots, w.pilots))
        n, points, looks = frame.symbols, len(w.data), windows(reader)
        wide_ = int(np.ceil(max(look[1] for look in looks) / frame.span)) + 1               # symbols of the frame that can share one symbol of the other system
        self.far = int(np.ceil(wide_ * w.sent / ldpc.N))                                          # and code words
        order, reach = w.data[w.spread], len(frame.shape)
        wave = np.exp(2j * np.pi * np.outer(order, frame.where) / frame.fft) * frame.shape / np.sqrt(frame.fft)
        seen, full = {}, {}                          # for a symbol of the frame {window of the reader: what each point gives there}; products of two symbols
        for m in range(n):
            begin, got = m * frame.span, {}
            for i, (at, wide, bins, factor, on, taper) in enumerate(looks):
                a, b = max(at, begin), min(at + wide, begin + reach, frame.length)
                if a < b:
                    x = np.zeros((points, wide), complex)
                    x[:, a - at:b - at] = wave[:, a - begin:b - begin] * taper[a - at:b - at]
                    got[i] = ((np.fft.fft(x, axis=1) / np.sqrt(wide))[:, bins[on]] * factor[on]).T.astype(np.complex64)
            seen[m] = got
            seen.pop(m - wide_ - 1, None)
            for q, before in seen.items():
                full[q, m] = sum((before[i].conj().T @ got[i] for i in before if i in got), np.zeros((points, points), np.complex64))
        self.words, ends, at = ldpc.blocks(n * w.per, n * w.sent), [], 0
        for k, checks, again in self.words:
            at += k + checks + again
            ends.append(at // M)
        ends[-1] = n * points
        self.edge = e = np.r_[0, ends]

        def part(i, j):
            """Between the points of code words i and j."""
            out = np.zeros((e[i + 1] - e[i], e[j + 1] - e[j]), complex)
            for m in range(e[i] // points, (e[i + 1] - 1) // points + 1):
                for q in range(e[j] // points, (e[j + 1] - 1) // points + 1):
                    if (min(m, q), max(m, q)) in full:
                        h = full[m, q] if m <= q else full[q, m].conj().T
                        a, b = max(e[i], m * points), min(e[i + 1], (m + 1) * points)
                        c, d = max(e[j], q * points), min(e[j + 1], (q + 1) * points)
                        out[a - e[i]:b - e[i], c - e[j]:d - e[j]] = h[a - m * points:b - m * points, c - q * points:d - q * points]
            return out
        count = len(self.words)
        h = {(i, j): part(i, j) for i in range(count) for j in range(i, min(i + self.far + 1, count))}
        self.inverse, self.price, up = [None] * count, [None] * count, {}
        for j in range(count - 1, -1, -1):
            s = (h[j, j] + h[j, j].conj().T) / 2 + small * np.eye(len(h[j, j]))
            self.price[j], self.inverse[j] = s.real.diagonal().copy(), np.linalg.inv(s).astype(np.complex64)
            before = range(max(0, j - self.far), j)
            for i in before:
                up[i, j] = (h[i, j] @ self.inverse[j]).astype(np.complex64)
            for a in before:
                for b in range(a, j):
                    h[a, b] = h[a, b] - up[a, j] @ h[b, j].conj().T
        # side by side, so that one product does it: what the next code words take from this one, and what the last ones leave to it
        none = [np.zeros((e[i + 1] - e[i], 0), np.complex64) for i in range(count)]
        self.later = [np.concatenate([none[i]] + [up[i, j] for j in range(i + 1, min(i + self.far + 1, count))], 1) for i in range(count)]
        self.earlier = [np.concatenate([none[j]] + [h[i, j].conj().T.astype(np.complex64) for i in range(max(0, j - self.far), j)], 1) for j in range(count)]

    def meet(self, free=None):
        """What it costs if two frames meet after 0, 1, 2, ... units, and how many units there are."""
        w, unit = self.frame.width, 8 * joined.UNIT
        price, places, at = np.concatenate(self.price), [], 0
        for k, checks, again in self.words:
            places.append(at + np.arange(k))
            at += k + checks + again
        each = price[np.concatenate(places) // M]                              # of each data bit
        units = (self.frame.symbols * w.per - 16) // unit
        fixed = np.concatenate((np.ones(64), np.ones(8 * joined.HEADER) if free is None else ~free))    # check sum, delimiter, header
        cost = np.array([each[16 + u * unit - 32:][:len(fixed)] @ fixed if 0 < u < units else np.inf for u in range(units + 1)])
        cost[units] = 0
        return cost, units

    def sizes(self, count, most, free=None):
        """Bytes of each of `count` joined frames, without check sums: whole units, none above `most`, and what isn't ours between
        them (34 bytes, less the header's `free` bits) lies where errors cost least, mostly on carriers that nobody reads."""
        (cost, units), biggest = self.meet(free), (most + 8) // joined.UNIT
        best, back = [np.full(units + 1, np.inf)], []
        best[0][0] = 0
        for _ in range(count):
            row, frm = np.full(units + 1, np.inf), np.zeros(units + 1, int)
            for u in range(1, units + 1):
                a = max(0, u - biggest)
                k = a + int(np.argmin(best[-1][a:u]))
                row[u], frm[u] = best[-1][k] + cost[u], k
            best.append(row)
            back.append(frm)
        if not np.isfinite(best[-1][units]):
            raise ValueError('too few frames')
        u, out = units, []
        for frm in back[::-1]:
            out.append(int(u - frm[u]) * joined.UNIT - 8)
            u = frm[u]
        return out[::-1]

    def body(self, wanted, scale, header, start):
        """The body of one frame that fills the symbols, without check sum."""
        w = self.frame.width
        total = self.frame.symbols * w.per
        return self.bodies(wanted, scale, start, joined.Layout(total, [(size(self.frame.symbols, w) - 4, header)], True))[0]

    def bodies(self, wanted, scale, start, layout):
        """The bodies of the frames of `layout` (joined.py), without check sums."""
        frame, reader, e, w = self.frame, self.reader, self.edge, self.frame.width
        goal = reader.spread(wanted) * scale - self.pilots
        g = frame.back(reader.back(goal))[:, w.spread].ravel().astype(np.complex64)
        for i in range(len(self.words) - 2, -1, -1):
            g[e[i]:e[i + 1]] -= self.later[i] @ g[e[i + 1]:][:self.later[i].shape[1]]
        plain, known, sequence = layout.value.copy(), layout.fixed.copy(), ofdm.scramble(start, layout.total)
        x, sent, at, done = np.zeros(e[-1], np.complex64), np.zeros(frame.symbols * w.sent, np.uint8), 0, 0

        def best(j):
            return self.inverse[j] @ (g[e[j]:e[j + 1]] - self.earlier[j] @ x[e[j] - self.earlier[j].shape[1]:e[j]])
        for j, (k, checks, again) in enumerate(self.words):
            p, q, end = at // M, -(-(at + k + checks) // M), done + k
            x[e[j]:e[j + 1]], price = best(j), self.price[j]
            if q > e[j + 1]:                         # the last point also holds bits of the next code word
                x[e[j + 1]], price = best(j + 1)[0], np.append(price, self.price[j + 1][0])
            bits, worse, big = _nearest(x[p:q])
            rank = -np.log10(np.repeat(price[p - e[j]:], M) * (worse + .05) + 1e-6 * (big / TOP_LEVEL) ** 2 + 1e-12)
            a = at - p * M
            word, rank, mix, fixed = bits[a:a + k + checks].copy(), rank[a:a + k + checks], sequence[done:end], known[done:end]
            word[:k][fixed] = (plain[done:end] ^ mix)[fixed]
            matrix, inside = ldpc.parity()[:checks, :k], [f for f in layout.frames if max(f[0], done) < f[1] < end]
            if inside:                               # a frame ends here: its check sum follows from the bits before it
                (f,), k_ = inside, np.arange(k)
                where, table, rest = layout.rule(plain, done, end, *f)
                rest = rest ^ mix[where] ^ (table @ mix.astype(np.int64) & 1).astype(np.uint8)
                others = np.setdiff1d(k_, where)
                both = np.concatenate((matrix[:, others] ^ (matrix[:, where].astype(np.int64) @ table[:, others] & 1).astype(np.uint8), table[:, others]))
                base = np.concatenate(((matrix[:, where] @ rest.astype(np.int64) & 1).astype(np.uint8), rest))
                word[others] = fit(word[others], both, base, np.concatenate((word[k:], word[where])), rank[others],
                                        np.concatenate((rank[k:], rank[where])), fixed[others])
                word[where] = rest ^ (table[:, others] @ word[others].astype(np.int64) & 1).astype(np.uint8)
            else:
                word[:k] = fit(word[:k], ldpc.packed()[:checks, :k], 0, word[k:], rank[:k], rank[k:], fixed)
            plain[done:end] = word[:k] ^ mix
            for f in layout.frames:                  # check sums that lie behind this code word, as a whole or in part, are known now
                if done < f[1] <= end or f in inside:
                    plain[f[1]:f[1] + 32] = joined.bits_of(zlib.crc32(joined.bytes_of(plain[f[0]:f[1]])).to_bytes(4, 'little'))
                    known[f[1]:f[1] + 32] = True
            sent[at:at + k + checks + again] = ldpc.word(word[:k], checks, again)
            at, done = at + k + checks + again, end
            x[e[j]:e[j + 1]] = ofdm.carriers(sent[e[j] * M:e[j + 1] * M], M) * TOP
        self.chosen = x.reshape(frame.symbols, -1)   # as they were chosen, in the order they are sent
        return [joined.bytes_of(plain[a:b]) for a, b in layout.frames]


def alone(body):
    """The bytes of a transmission with a single frame."""
    psdu = body + zlib.crc32(body).to_bytes(4, 'little')
    return he.delimiter(len(psdu)) + psdu


def carriers_of(body, start, width):
    """The carrier values, in level units, that the chip makes of a frame body."""
    psdu = alone(body)
    n = next(n for n in range(1, 60) if n * width.per >= 16 + 8 * len(psdu))
    return carriers_of_bytes(psdu, n, start, width)


def carriers_of_bytes(psdu, n, start, width):
    """The same for the bytes of a whole transmission of n symbols."""
    data = np.zeros(n * width.per, np.uint8)
    data[16:16 + 8 * len(psdu)] = np.unpackbits(np.frombuffer(psdu, np.uint8), bitorder='little')
    sent = ldpc.encode(data ^ ofdm.scramble(start, len(data)), n * width.sent).reshape(n, -1)
    out = np.empty((n, len(width.data)), complex)
    for i, bits in enumerate(sent):
        out[i, width.spread] = ofdm.carriers(bits, M) * TOP
    return out


def error_db(frame, reader, wanted, scale, values):
    """Error where it is read, against the wanted signal, for given carrier values."""
    got = reader.read(frame.send(values) + frame.send(frame.pilots, frame.width.pilots))
    want = reader.spread(wanted) * scale
    return 10 * np.log10((abs(got - want) ** 2).sum() / (abs(want) ** 2).sum())
