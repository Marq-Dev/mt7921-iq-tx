# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Wi-Fi 6 frames that carry another signal: their contents, their descriptors, and how they go to the chip."""
import struct
import unittest
from unittest import mock
import zlib

import numpy as np

from mt7921tx.frames import descriptor, encoder, fit, he, joined, ldpc, ofdm, plan, send, waveform, width
from vendor import Adapter, Clock


def noise(frame, bands, seed=1):
    """A noise-like signal in some bands, of unit strength in all of them together."""
    f = np.fft.fftfreq(frame.length, 1 / frame.rate)
    inside = np.any([abs(f - m) < w / 2 - 20e3 for m, w in bands], 0)
    rng = np.random.default_rng(seed)
    x = np.fft.ifft(np.fft.fft(rng.normal(size=frame.length) + 1j * rng.normal(size=frame.length)) * inside)
    return x / np.sqrt((abs(x) ** 2).mean())


class Contents(unittest.TestCase):
    def test_scrambler(self):
        state, want = 0x5b, []
        for _ in range(300):
            bit = (state >> 6 ^ state >> 3) & 1
            want.append(bit)
            state = (state << 1 | bit) & 0x7f
        self.assertEqual(ofdm.scramble(0x5b, 300).tolist(), want)

    def test_start_values_run_on(self):
        """Joined frames at 80 MHz: how far the register had moved on in recordings, modulo 127, by the frames of a transmission."""
        five = [6136, 5112, 6264, 7032, 7032]
        seen = [(five, 20, 66), (five, 80, 35), ([7032], 80, 12), ([6008], 80, 101), ([7800, 888], 80, 81), ([2424], 80, 12), ([2936], 80, 114)]
        for sizes, mhz, steps in seen:
            self.assertEqual(joined.scrambled(sizes, mhz) % 127, steps)
        self.assertEqual(ofdm.starts([127, 1, 5]), [127, 127, ofdm.starts([0], 1)[0]])

    def test_a_frame_comes_back_out_of_its_waveform(self):
        rng = np.random.default_rng(3)
        for mcs in (0, 4, 7, 9):
            body = joined.header(5) + rng.bytes(200)
            x = np.concatenate((np.zeros(500), he.modulate(body, mcs, 77), np.zeros(500))) * np.exp(2j * np.pi * 30e3 / 20e6 * np.arange(1))
            x = x + .01 * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))
            got, = he.frames(x)
            self.assertEqual((got['good'], got['body'], got['start']), (True, body, 77))

    def test_ldpc_check_bits(self):
        """Every row of the standard's matrix gives 0 for a whole code word."""
        data = np.random.default_rng(4).integers(0, 2, ldpc.K, np.uint8)
        word = ldpc.word(data, ldpc.N - ldpc.K, 0)
        for r, line in enumerate(ldpc.TABLE.split('\n')):
            total = np.zeros(ldpc.Z, int)
            for c, v in enumerate(line.split()):
                if v != '-':
                    total += word[c * ldpc.Z + (np.arange(ldpc.Z) + int(v)) % ldpc.Z]
            self.assertFalse((total % 2).any(), r)

    def test_both_programs_change_the_same_bits(self):
        rng = np.random.default_rng(1)
        for n, rows in ((1620, 324), (1500, 290), (700, 65), (64, 64), (63, 20)):
            matrix = ldpc.parity()[:rows, :n]
            info, wanted, base = rng.integers(0, 2, n, np.uint8), rng.integers(0, 2, rows, np.uint8), rng.integers(0, 2, rows, np.uint8)
            rank, weight, fixed = rng.exponential(size=n), rng.exponential(size=rows) * .7, rng.random(n) < .1
            got = fit.fit(info, matrix, base, wanted, rank, weight, fixed)
            with mock.patch.object(fit, '_native', lambda: None):
                want = fit.fit(info, matrix, base, wanted, rank, weight, fixed)
                follows = fit.follow(matrix, got)
            self.assertTrue((got == want).all() and (got[fixed] == info[fixed]).all())
            wrong = follows ^ base ^ wanted                      # what is still wrong is unimportant
            if n > 3 * rows and wrong.any():
                self.assertGreater(weight[wrong > 0].min(), np.median(weight))

    def test_the_way_back_belongs_to_the_way_out(self):
        rng = np.random.default_rng(0)
        for w, guard in ((width.W20, .8e-6), (width.W40, .4e-6)):
            f = waveform.Frame(w, 4, guard)
            x = rng.normal(size=(4, len(w.data))) + 1j * rng.normal(size=(4, len(w.data)))
            y = rng.normal(size=f.length) + 1j * rng.normal(size=f.length)
            self.assertAlmostEqual(np.vdot(y, f.send(x)), np.vdot(f.back(y), x), places=6)
            for r in (waveform.Symbols(f, np.arange(3) * 13e-6 + 15e-6, 120e3, waveform.reading(1e6, 120e3, 2), 1.2e-6), waveform.Bands(f, [(2e6, 1e6)])):
                v = r.read(y)
                u = rng.normal(size=v.shape) + 1j * rng.normal(size=v.shape)
                self.assertAlmostEqual(np.vdot(u, v), np.vdot(r.back(u), y), places=6)

    def test_what_nobody_reads_makes_the_rest_right(self):
        w, bands = width.W20, [(-8.1e6, .8e6), (-5.4e6, 1e6), (2.7e6, 1e6), (5.4e6, 1e6)]
        f = waveform.Frame(w, 14)
        signal, reader = 5 * noise(f, bands), waveform.Bands(f, bands)
        e = encoder.Encoder(f, reader)
        body = e.body(signal, 1., joined.header(9), 101)
        self.assertEqual((body[:26], len(body)), (joined.header(9), width.size(14, w) - 4))
        points = encoder.carriers_of(body, 101, w)
        self.assertLess(abs(points[:, w.spread] - e.chosen).max(), 1e-9)
        self.assertLess(encoder.error_db(f, reader, signal, 1., points), -17)
        self.assertGreater(encoder.error_db(f, reader, signal, 1., encoder.carriers_of(body, 100, w)), -5)     # with another start value it is something else

    def test_a_plan(self):
        """Two bands, four joined frames in each transmission."""
        rng, p = np.random.default_rng(6), plan.Plan([(-5.4e6, 1e6), (2.7e6, 1e6)], 124)
        n = int(2 * p.pace)
        hz = np.fft.fftfreq(n, 1 / plan.RATE)
        x = sum(np.fft.ifft(np.fft.fft(rng.normal(size=n) + 1j * rng.normal(size=n)) * (abs(hz - m) < .45e6)) for m, _ in p.bands)
        part, factor = p.carried(x, 0), p.strength(x)
        frames = p.frames(part, 0, factor)
        self.assertEqual([len(f) for f in frames], p.sizes)
        self.assertEqual(joined.split(joined.psdu(frames, p.total)), frames)
        self.assertTrue(all(f[a] & 3 == 2 for f in frames for a in (4, 10, 16)))         # the addresses are chosen, too, but still made up
        self.assertLess(max(p.error(frames, 0, part, factor)), -18)
        self.assertEqual((p.count(n), p.count(int(p.pace) - 900)), (2, 0))

    def test_rules_for_bands(self):
        self.assertEqual(plan.rules([(-5.4e6, 1e6), (2.7e6, 1e6)]), ([], []))
        self.assertEqual([list(map(len, plan.rules([b]))) for b in ((9.4e6, 1e6), (3.7e6, .5e6), (0., 1e6), (5.4e6, 3e6))], [[1, 1], [0, 1], [0, 1], [0, 1]])
        self.assertRaises(ValueError, plan.Plan, [(12e6, 1e6)])

    def test_a_check_sum_follows_from_the_bits_before_it(self):
        rng = np.random.default_rng(1)
        for symbols, per, count in ((31, 1950, 2), (32, 3900, 2)):
            sizes, total = joined.sizes(symbols, per, count), symbols * per
            layout = joined.Layout(total, [(s, joined.header(i + 1)) for i, s in enumerate(sizes)])
            data = np.where(layout.fixed, layout.value, rng.integers(0, 2, total, np.uint8))
            for a, b in layout.frames:
                right = joined.bits_of(zlib.crc32(joined.bytes_of(data[a:b])).to_bytes(4, 'little'))
                for begin, end in ((b - 700, b + 500), (b - 9, b + 20), (b - 1600, b + 1)):
                    where, table, rest = layout.rule(data, begin, min(end, total), a, b)
                    got = (table @ data[begin:min(end, total)].astype(int) & 1) ^ rest
                    self.assertTrue(where[0] + begin == b and (got == right[:len(got)]).all())
                data[b:b + 32] = right


class Bytes(unittest.TestCase):
    """What goes over USB. The two long strings are what the program sent that was used for the measurements."""
    def test_descriptors(self):
        f = joined.header(77) + bytes(40)
        self.assertEqual(descriptor.single(f).hex(), SINGLE)
        self.assertEqual(descriptor.joinable(f).hex(), JOINABLE)
        self.assertEqual(len(descriptor.packet(descriptor.single(f), f)) % 4, 0)
        words = struct.unpack('<16I', descriptor.single(f, 80, port=2))
        self.assertEqual((words[6] & 3, words[7]), (2, 1 << 11))

    def test_the_power_answer(self):
        table = lambda half: bytes([half & 255] * 162)
        raw = struct.pack('<I', 7 << 27) + bytes(25) + b'\x09' + bytes(10) + b'\x06\0\0\0' + table(-20) + table(37) + table(-17)
        self.assertEqual(descriptor.power_answer(raw), (6, [-8.5] * 48))
        self.assertIsNone(descriptor.power_answer(raw, 10))
        self.assertIsNone(descriptor.power_answer(b'\0\0\0\x10' + raw[4:]))              # a received frame

    def test_which_rates_count_for_the_power(self):
        rows = [20.5] * 4 + [-14.5] * 8 + [-14.4] * 12 + [-14.3] * 12 + [-14.2] * 12
        self.assertEqual(max(descriptor.that_count(7, rows, 20)), 20.5)                  # 802.11b exists on 2.4 GHz
        self.assertEqual([max(descriptor.that_count(155, rows, m)) for m in (20, 40, 80)], [-14.4, -14.3, -14.2])


SINGLE = '82008002136002802020008001084d90000000000000000004d80b020000000020000000' + '00' * 28
JOINABLE = '82008002136802802800000000084d800000000000000000000000000000000028000000' + '00' * 28


class Streams(unittest.TestCase):
    def frames(self, count, sizes=(1000, 3000, 3000)):
        rng, n = np.random.default_rng(5), iter(range(1, 10000))
        return [[joined.header(next(n)) + rng.bytes(z - 26) for z in sizes] for _ in range(count)]

    def test_a_stream_is_fed_without_a_break_and_stops_if_anything_is_wrong(self):
        sent = self.frames(200)
        for bad in (None, 'rate', 'power', 'deaf', 'waits', 'slow', 'flaky'):
            adapter = Adapter(bad, clock=Clock())
            before = dict(adapter.memory)
            chip = send.Vendor(adapter)
            out = send.stream(chip, sent, clock=adapter.clock)
            fine = bad in (None, 'flaky')
            self.assertEqual(out['error'] is None, fine, (bad, out))
            left = {a: v for a, v in adapter.memory.items() if v != before.get(a, 0)}
            if fine:
                self.assertEqual((left, out['back'], out['counted'], out['off']), ({}, True, 200, None))
                self.assertTrue(adapter.out == sent)
                self.assertGreater(adapter.most, 30)
                self.assertGreater(out['least_in_store'], 15)
            else:                                    # off, and nothing goes out later with settings that weren't meant for it
                self.assertEqual((left.get(send.SWITCH), out['off'], out['back']), (send.OFF, True, False))
                self.assertLessEqual({len(some) for some in adapter.out}, {3})
                self.assertLess(len(adapter.out), 200)
            named = {a for a, *_ in send.SETTINGS} | {send.WAIT, send.JOIN_AT_MOST[0], send.SWITCH}
            self.assertLessEqual(adapter.written, named | {send.STATION + 4 * w for w, *_ in descriptor.station()})
            self.assertEqual(adapter.commands, [descriptor.no_waiting()])

    def test_what_is_refused(self):
        chip, good = send.Vendor(Adapter()), self.frames(60)
        group, maker = (bytearray(good[0][0]) for _ in range(2))
        group[4], maker[4] = 3, 0
        for wrong in (good[:3], [*good[:-1], good[0][:2]], [[bytes(group), *good[0][1:]], *good[1:]],
                      [[bytes(maker), *good[0][1:]], *good[1:]], self.frames(60, (7801, 100))):
            with self.assertRaises(ValueError):
                send.stream(chip, wrong)
        self.assertEqual(chip.port.written, set())

    def test_ctrl_c(self):
        def ready():
            raise KeyboardInterrupt
        adapter = Adapter()
        with self.assertRaises(KeyboardInterrupt):
            send.stream(send.Vendor(adapter), self.frames(60), ready=ready, clock=adapter.clock)
        self.assertEqual((adapter.out, adapter.memory[send.SWITCH]), ([], send.OFF))


if __name__ == '__main__':
    unittest.main()
