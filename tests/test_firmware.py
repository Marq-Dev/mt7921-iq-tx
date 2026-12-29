# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""firmware/iqtx.S, instruction by instruction in firmware/emulator.py, with the real host side. Needs the NDS32 binutils (firmware/toolchain.sh)."""
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / 'firmware'))
import build
import emulator as emu
from mt7921tx import player, regs, stream, tones

try:
    TOOLS = build.find_tools()
except SystemExit:
    TOOLS = None
LAP, USUAL = regs.LAP, player.USUAL


class Images(unittest.TestCase):
    def test_the_list(self):
        images = json.loads((build.HERE / 'images.json').read_text())['images']
        self.assertEqual(images[0]['name'], 'current')
        self.assertEqual(len({i['sha256'] for i in images}), len(images))
        self.assertTrue(set(stream.TIMED) <= {i['sha256'] for i in images})
        self.assertIsNone(build.known('0' * 64))

    def test_the_sum_over_a_download(self):
        data = bytes(range(256))
        image = data + build.checksum(data + bytes(4)).to_bytes(4, 'little')
        self.assertEqual(build.checksum(image), 0)
        self.assertNotEqual(build.checksum(image[:-1] + bytes([image[-1] ^ 1])), 0)


@unittest.skipUnless(TOOLS, 'needs the NDS32 binutils: firmware/toolchain.sh')
class Program(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.program = emu.assemble(build.HERE / 'iqtx.S', TOOLS)

    def play(self, laps, period=USUAL, tone=False, chip=None, **options):
        """Plays noise, or tones. What the host says, how late each value was, and the chip."""
        chip = chip or emu.Chip(self.program)
        words = emu.noise(laps)
        if tone:
            steps = np.random.default_rng(2).integers(-30, 31, len(words))
            signal = tones.Tones(tones.pack(steps, np.full(len(words), 2)))
            sent, options = signal.words & ~np.uint32(signal.bit), {'tones': True, 'step': tones.COPY, 'quiet': tones.quiet(), **options}
        else:
            signal, sent = player.Words(words), words & ~np.uint32(regs.MARK_IQ)
        got = emu.play(chip, signal, period, **options)
        self.assertEqual((got['fault'], got['played'], chip.out[:got['played']]), (None, len(sent), sent.tolist()))
        return got, emu.lateness(chip, period)[:got['played']], chip

    def test_it_is_the_program_that_was_measured(self):
        image = build.assemble(build.HERE / 'iqtx.S', TOOLS)
        self.assertEqual(build.known(sha256(image).hexdigest())['name'], 'current')

    def test_every_value_in_order_and_on_time(self):
        for period, most in ((USUAL, 9), (23 * 256, 10), (player.FASTEST, 17)):
            _, late, chip = self.play(6.25, period)
            self.assertLess(late[100:].max(), most, period)
            self.assertGreater(late[100:].min(), -9, period)
            self.assertGreater(chip.margin, 1000)          # the copy engine stays behind the player

    def test_slower_would_hang_the_chip(self):
        """The host sends a lap before the program has aimed the agent for it. So player.play refuses."""
        with self.assertRaises(ValueError):
            self.play(2, player.SLOWEST + 1)
        with emu.mock.patch.object(player, 'SLOWEST', 26 * 256), self.assertRaises(Exception) as caught:
            self.play(6.25, 26 * 256)
        first = caught.exception
        while first.__context__:
            first = first.__context__
        self.assertIn('not aimed', str(first))

    def test_all_lengths(self):
        for chunks in (1, 7, 8, 9, 25, 33):
            self.play(chunks / 8)

    def test_the_moment_of_the_first_value(self):
        """The transmit path is switched on at the chosen CPU cycle, modulo 8, before the first value."""
        for moment in range(8):
            chip = emu.Chip(self.program)
            chip.memory[emu.MAIL + regs.MB_PLACE], chip.memory[emu.MAIL + regs.MB_ARM_OFFSET] = 1, moment + 1
            with emu.mock.patch.object(emu.chip_, 'time', chip):
                chip.run(regs.CMD_ARM, 1)
            self.assertEqual(chip.memory[emu.MAIL + regs.MB_ARM_LATE], 0)
            self.assertEqual(chip.memory[emu.MAIL + regs.MB_ARM_CYCLE] % 8, moment)
            self.assertEqual(chip.memory[regs.TX_ARM], regs.TX_ARM_ON)

    def test_a_host_that_pauses(self):
        """12 ms are no problem with five laps in store. After 60 ms the ring is empty, and the program ends by itself."""
        self.play(10.25, chip=emu.Chip(self.program, away=[(.02, .012)]))
        chip = emu.Chip(self.program, away=[(.02, .06)])
        got = emu.play(chip, player.Words(emu.noise(20)), USUAL)
        self.assertIn('ended early', got['fault'])
        self.assertIn('fell behind', got['feed_error'])
        self.assertTrue(got['generator_off'])

    def test_the_bus_clock_goes_back(self):
        _, _, chip = self.play(1.25)
        self.assertEqual(chip.memory[regs.BUS_CLOCK], emu.BUS_FOUND)

    def test_tones(self):
        _, late, _ = self.play(6.25, tone=True)
        self.assertLess(late[LAP:].max(), 14)

    def test_a_source_without_an_end(self):
        """Laps that are missing are played as silence, and the program ends when no more come."""
        for spread in (False, True):
            store = stream.Store(20)
            self.addCleanup(store.close)
            words = emu.noise(14).reshape(-1, LAP) & ~np.uint32(regs.MARK_IQ)
            for n, lap in enumerate(words):
                store.words[n], store.sums[n] = lap, lap.sum(dtype=np.uint64)
            store.put(stream.WRITTEN, len(words))
            store.put(stream.OVER, 1)
            source = stream.Source(store, 0xc00, 3, 128e6 / 24)
            chip = emu.Chip(self.program)
            got = emu.play(chip, source, USUAL, pace=1., lag=stream.Behind(0.), spread=spread)
            self.assertEqual((got['fault'], got['end']), (None, 'ring empty'))
            self.assertEqual(chip.out[:len(words) * LAP], words.ravel().tolist())
            self.assertEqual(set(chip.out[len(words) * LAP:got['played']]), {0xc00})


if __name__ == '__main__':
    unittest.main()
