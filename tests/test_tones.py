# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Narrow signals out of pieces of tones, and Bluetooth packets made that way, read back from what the generator would send."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / 'examples'))
import ble
import ble_hop
from mt7921tx import player, regs, tones


class Words(unittest.TestCase):
    def test_what_is_allowed(self):
        good = tones.pack([0, 1, -1, 47], [0, 2, 6, 7])
        self.assertEqual([hex(w) for w in good.tolist()], ['0xc0030000', '0xc0230100', '0xc0635f00', '0xc0732f00'])
        self.assertTrue((tones.checked(good) == good).all())
        for bad in (0, tones.SILENT | 1, tones.FIXED | 96 << 8, tones.FIXED ^ 1 << 31):
            with self.assertRaises(ValueError):
                tones.Tones(np.array([bad], np.uint32))
        play = tones.Tones(good)
        self.assertEqual((play.count, set(play.words[4:].tolist())), (player.CHUNK, {tones.SILENT}))
        self.assertEqual(tones.pack([5], [6], 3)[0] >> 20 & 7, tones.OFF)

    def test_the_model_and_the_phase(self):
        rng = np.random.default_rng(1)
        words, lasts = tones.pack(rng.integers(-40, 41, 500), np.zeros(500, int)), rng.integers(28, 41, 500)
        y = tones.model(words, 5, lasts)
        self.assertEqual(len(y), lasts.sum())
        more = tones.model(tones.pack([1], [0]), tones.phase_after(words, 5, lasts))
        self.assertAlmostEqual(abs(more[0] - np.exp(2j * np.pi * tones.phase_after(words, 5, lasts) / tones.TURN)), 0)
        self.assertEqual(tones.phase_after(tones.pack([7, 0, 3], [0] * 3)), 3 * tones.TICKS % tones.TURN)          # step 0 ends all dependence


class Search(unittest.TestCase):
    signal = tones.upsample(np.pad(ble.gfsk(ble.packet(b'hello', 2426)), 60, 'edge'), ble.RATE)

    def test_how_close(self):
        for hz, options, least in ((-39e6, {}, -16), (5e6, {}, -16), (15e6, {'levels': (0, 1, tones.OFF)}, -17), (37e6, {'among': tones.steady(37e6)[0]}, -10)):
            steps, levels = tones.search(self.signal, hz, .7e6, **options)
            off, inside = tones.error(tones.model(tones.pack(steps, levels)), self.signal, hz, .7e6)
            self.assertLess(off, least, (hz, options))
            self.assertGreater(inside, -8)

    def test_c_and_python(self):
        short = self.signal[:30 * 400]
        for options in ({}, {'levels': (0, 2)}, {'phase': 17, 'lasts': np.random.default_rng(1).integers(30, 40, 400)}):
            off = [tones.error(tones.model(tones.pack(*tones.search(short, 5e6, .7e6, fast=fast, **options)), options.get('phase', 0), options.get('lasts')),
                               np.pad(short, (0, 4000))[:int(np.sum(options.get('lasts', 30 * 400)))], 5e6, .7e6)[0] for fast in (True, False)]
            self.assertAlmostEqual(*off, delta=.3)

    def test_limits(self):
        for wrong in ({'hz': 40e6}, {'edge': 2e6}, {'signal': self.signal[:-1]}):
            with self.assertRaises(ValueError):
                tones.search(**{'signal': self.signal, 'hz': 0, 'edge': .7e6, **wrong})

    def test_steady_steps(self):
        for hz in np.linspace(-39e6, 39e6, 50):
            four, inside = tones.steady(hz)
            self.assertEqual(len({int(s) % tones.TURN >> 2 for s in four}), 1)
            self.assertTrue(0 <= inside <= 1.5 or min(four) <= hz / tones.RATE * tones.TURN <= max(four) + 1)


class Late(unittest.TestCase):
    def test_how_long_each_word_lasts(self):
        lasts = tones.ticks(12 * regs.LAP + 5000)
        self.assertEqual((lasts % 2).sum(), 0)
        self.assertLess(abs(lasts.sum() - 30 * len(lasts)), 20)      # the player catches up
        self.assertEqual(set(tones.ticks(3000)[100:].tolist()), {30})
        with self.assertRaises(ValueError):
            tones.ticks(100, step=54)

    def test_loads_are_sent_while_nothing_is_copied(self):
        self.assertIsNotNone(tones.quiet())
        self.assertIsNone(tones.quiet(58))


class Hopping(unittest.TestCase):
    def test_every_channel_without_retuning(self):
        """Two packets on each of the 40 channels, read from what four receivers 20 MHz wide would get."""
        words, rng = ble_hop.words(2), np.random.default_rng(1)
        made, channels = tones.model(words, lasts=tones.ticks(len(words))), {}
        for middle in (2411e6, 2431e6, 2451e6, 2471e6):
            x = tones.heard(made, middle - ble_hop.OSCILLATOR)
            x = (x + .02 * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))) * np.exp(2j * np.pi * 1e-3 * np.arange(len(x)))
            channels |= ble_hop.read(x, middle, ble.RATE)
        self.assertEqual(channels, {mhz: [2, 0] for mhz in ble.CHANNELS})


if __name__ == '__main__':
    unittest.main()
