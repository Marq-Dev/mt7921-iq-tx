# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""From opening the adapter to letting it go, with a pretended one: start, radio settings, plays, and what is left behind after a fault."""
from collections import Counter
from hashlib import sha256
from importlib import resources
import json
import struct
import unittest
from unittest import mock

import numpy as np

import fake
from mt7921tx import analog, boot, generator, player, regs, session, settings


def image(size=4096, seed=1):
    data = np.random.default_rng(seed).integers(0, 256, size - 4, np.uint8).tobytes()
    return data + struct.pack('<I', boot.checksum(data + bytes(4)))


IMAGE = image()


def noise(count, seed=5):
    i, q = np.random.default_rng(seed).integers(-500, 500, (2, count)) & 0xfff
    return player.mark((i | q << 16).astype(np.uint32))


class Pretended(fake.TestCase):
    def open(self, wanted=None, mhz=2437, clock=None, **how):
        self.clock = clock or fake.Clock()
        during = fake.during(self.clock)
        self.enterContext(during)
        self.port, self.said = fake.Port(self.clock, **how), []
        return session.Session(IMAGE, mhz, wanted, port=self.port, real=fake.Real(self.clock), log=self.said.append)

    def writes(self, *addresses):
        """(address, value) of the single registers that were written, in order."""
        single = [(r[1], *struct.unpack('<I', r[2])) for r in self.port.requests if r[0] == regs.WRITE and len(r[2]) == 4]
        return [(a, v) for a, v in single if not addresses or a in addresses]


class Start(Pretended):
    def test_warm(self):
        s = self.open()
        self.assertEqual(self.port.got[:len(IMAGE)], IMAGE)
        self.assertEqual((self.said, self.port.booted, s.gain()), ([], 1, 96))
        s.close()
        self.assertTrue(self.port.closed)

    def test_warm_without_the_vendor_firmware_before(self):
        self.open(clocks_set=False)
        self.assertIn('nothing will be heard', self.said[0])

    def test_a_patch_that_survived(self):
        with self.assertRaisesRegex(RuntimeError, 'Unplug'):
            self.open(patched=True)
        self.assertTrue(self.port.closed)
        self.assertFalse(self.port.booted)

    def test_not_an_image(self):
        chip = mock.Mock()
        for bad in (b'', IMAGE[:-16], IMAGE[:-1] + bytes([IMAGE[-1] ^ 1]), image(boot.MOST + 48)):
            with self.assertRaises(ValueError):
                boot.program(chip, bad)
        self.assertEqual(chip.mock_calls, [])

    def test_cold_with_the_general_settings(self):
        for mhz in (2437, 5180):
            wanted = settings.general(mhz)
            s = self.open(wanted, mhz, clocks_set=False)
            self.assertTrue(settings.set_up(s.chip))
            for (bank, address), value in wanted['analog'].items():
                if settings.writable(bank, address) and (bank, address) != ('0', 0xcb8):              # tuning changes this one
                    self.assertEqual(self.port.analog[regs.BANKS[bank][0], address], value, (bank, hex(address)))
            for address in settings.REST:
                self.assertEqual(self.port.memory[address], wanted['clocks'][address])
            self.assertEqual({a: s.chip.analog.read(a) for a in wanted['converters']}, wanted['converters'])
            self.assertEqual(s.started['not_kept'], [])

    def test_the_list_of_general_settings(self):
        """Every value has a source, as many as its first lines and the docs say, and none of our own is a fine adjustment that differs from start to start."""
        text = resources.files('mt7921tx').joinpath('data/general_settings.txt').read_text()
        lines = [line.split() for line in text.splitlines() if not line.startswith('#')]
        self.assertEqual(len({(part, address) for part, address, *_ in lines}), len(lines))
        for n, (said, own, left) in enumerate(((728, 46, 35), (732, 47, 30))):
            count = Counter(sources[n] for *_, sources in lines)
            self.assertEqual((sum(count[c] for c in 'UWHC'), count['A'], count['-']), (said, own, left))
            self.assertEqual(sum(count.values()), len(lines))
        for part, address, *_, sources in lines:
            if 'A' in sources and part in '01':
                self.assertNotIn((part, int(address, 16)), settings.TRIMS)
                self.assertTrue(settings.writable(part, int(address, 16)))

    def test_cold_with_another_version_of_the_analog_chip(self):
        with mock.patch.object(settings, 'VERSION', 0x79728a20):
            wanted = settings.general(2437)
        with self.assertRaisesRegex(RuntimeError, '0x79728a20 of the analog chip, and this one has 0x79728a10'):
            self.open(wanted, clocks_set=False)
        self.assertEqual(self.port.memory[0x70005000], fake.FRESH[0x70005000])          # nothing was set yet
        self.assertNotEqual(self.port.analog[0, 0x000], wanted['analog']['1', 0x000])

    def test_cold_with_saved_ones(self):
        s = self.open()
        one = json.loads(json.dumps(settings.snapshot(s.chip)))
        two = json.loads(json.dumps(one))
        two['1'][0x100 // 4] ^= 1                    # a status: moved between the two copies
        two['0'][0x9a0 // 4] ^= 1                    # a fine adjustment: the last copy counts
        s.close()
        kept = settings.kept([one, two])
        s = self.open(kept, clocks_set=False)
        written = {(b, a) for b, a in kept['analog'] if settings.writable(b, a)}
        self.assertNotIn(('1', 0x100), written)
        self.assertEqual(self.port.analog[0, 0x9a0], two['0'][0x9a0 // 4])
        self.assertTrue(settings.set_up(s.chip))

    def test_copies_that_do_not_do(self):
        s = self.open()
        one = json.loads(json.dumps(settings.snapshot(s.chip)))
        clocks, layout = ({**one, k: v} for k, v in (('clocks', {'0x1': 2}), ('interface', [3, 4])))
        for copies in ([one], [one, clocks], [layout, one]):
            with self.assertRaises(ValueError):
                settings.kept(copies)
        with self.assertRaisesRegex(ValueError, 'another kind'):
            settings.load(s.chip, IMAGE, 2437, settings.kept([layout, layout]))

    def test_never_near_the_permanent_memory(self):
        for address in range(0x130, 0x14c, 4):
            self.assertFalse(settings.writable('top', address))
        for mhz in (2437, 5180):
            self.assertFalse([a for b, a in settings.general(mhz)['analog'] if b == 'top' and 0x130 <= a < 0x14c])

    def test_the_synthesizer(self):
        """The words that the vendor firmware writes for these (docs/registers.md)."""
        s = self.open()
        for mhz, word, count in ((2412, 0x80000000 | ((2412 * 2 << 20) + 30) // 60, 2412 * 8 - 2), (5180, 0x80000000 | ((5180 << 20) + 25) // 50, 24862)):
            self.assertEqual(int(analog.tune(s.chip.analog, mhz)['word'], 16), word)
            self.assertEqual(self.port.analog[0, 0xcac], count)
        with self.assertRaises(ValueError):
            analog.tune(s.chip.analog, 5200)


class Play(Pretended):
    def play(self, chunks=20, power=0, **more):
        s, words = self.open(**more), noise(chunks * player.CHUNK)
        self.port.requests.clear()
        before = dict(self.port.memory)
        got = s.play(player.Words(words), power=power)
        return s, words, got, before

    def test_a_play(self):
        _, words, got, before = self.play()
        self.assertEqual((got['fault'], got['armed_at'], got['forced_paths']), (None, player.MOMENT, False))
        (on, sent), = self.port.sent
        self.assertTrue(on and np.array_equal(sent, words))
        for a in (*generator.SAVED, regs.MAC_CTRL, regs.BUS_CLOCK):
            self.assertEqual(self.port.memory.get(a, 0), before.get(a, 0) | 0x3840 * (a in regs.CLOCK_GATES), hex(a))      # these stay open

    def test_without_power_it_stays_off(self):
        self.play(power=None)
        self.assertEqual([on for on, _ in self.port.sent], [False])
        self.assertNotIn(regs.TONE_PATH, [a for a, v in self.writes() if v & 1])
        self.assertEqual([v for a, v in self.writes(regs.TONE_CTL) if v & generator.GO], [])

    def test_off_before_anything_else(self):
        """When a play is over, the generator goes off first, and only then the registers go back."""
        self.play()
        written = self.writes(*generator.SAVED)
        self.assertEqual(written[written.index((regs.TONE_CTL, generator.ON)) + 1], (regs.TONE_CTL, generator.OFF))
        self.assertEqual(generator.ending(dict.fromkeys(generator.SAVED, 7))[0], (regs.TONE_CTL, generator.OFF))           # and by the program itself

    def test_paths_that_a_receiver_left_forced(self):
        _, _, got, _ = self.play(forced=True)
        self.assertEqual((got['fault'], got['forced_paths']), (None, True))
        self.assertEqual([self.port.analog[n, regs.PATH_ASKED] for n in (0, 1)], [regs.PATH_STANDBY] * 2)

    def test_the_generator_goes_off_whatever_fails(self):
        for what in ('lap', 'bulk', 'end'):
            with self.subTest(what):
                s, signal = self.open(), player.Words(noise(8 * 40 * player.CHUNK))
                if what == 'lap':
                    self.port.lap = mock.Mock(side_effect=OSError('gone'))
                elif what == 'bulk':
                    self.port.bulk = mock.Mock(side_effect=OSError('gone'))
                else:                                # the program doesn't come back
                    self.port.finish = lambda: setattr(self.port, 'playing', None)
                with self.assertRaises((OSError, RuntimeError, AssertionError)) if what != 'lap' else mock.patch.object(self.port, 'finish', self.half):
                    got = s.play(signal, power=0, pace=1.)
                    self.assertIn('ended early', got['fault'])
                self.assertFalse(self.port.memory[regs.TONE_CTL] & generator.GO)
                self.assertFalse(self.port.memory[regs.TONE_PATH] & 1)

    def half(self):
        """In place of finish(): the ring ran empty."""
        self.port.playing = None
        self.port.memory[fake.MAIL + regs.MB_END] = 4
        self.port.memory[fake.MAIL + regs.MB_DONE] += 1

    def test_a_wrong_sum_is_a_fault(self):
        s = self.open()
        words = noise(10 * player.CHUNK)
        signal = player.Words(words)
        signal.sum += 1
        self.assertEqual(s.play(signal)['fault'], 'not every word arrived as it was sent')

    def test_practice(self):
        s = self.open()
        got = s.practise()
        self.assertEqual((got['fault'], self.port.booted, [on for on, _ in self.port.sent]), (None, 1, [False]))
        self.assertAlmostEqual(s.pace, 1, delta=1e-5)

    def test_a_stuck_practice_is_tried_once_more(self):
        s, first = self.open(), [True]
        finish = self.port.finish

        def stuck():
            if first.pop() if first else False:
                self.half()
            else:
                finish()
        self.port.finish = stuck
        self.assertIsNone(s.practise()['fault'])
        self.assertEqual((self.port.booted, len(self.said)), (2, 1))
        self.port.finish = self.half
        with self.assertRaisesRegex(RuntimeError, 'failed twice'):
            s.practise()

    def test_what_is_refused(self):
        s = self.open()
        for bad in (np.array([1025] * player.CHUNK, np.uint32), noise(player.CHUNK)[:-1], noise(10 * player.CHUNK) ^ regs.MARK_IQ, np.empty(0, np.uint32)):
            with self.assertRaises(ValueError):
                player.Words(bad)
        for wrong in ({'period': 5000}, {'laps': 4}, {'spread': True}, {'place': 0}):
            with self.assertRaises(ValueError):
                s.play(player.Words(noise(player.CHUNK)), **wrong)
        for power in (-1, 81):
            with self.assertRaises(ValueError):
                generator.power_word(power)
        self.assertEqual(self.port.sent, [])

    def test_a_generator_that_is_on(self):
        s = self.open()
        self.port.memory[regs.TONE_PATH] = 1
        with self.assertRaisesRegex(RuntimeError, 'generator is on'):
            s.play(player.Words(noise(player.CHUNK)))
        s.close()
        self.assertEqual((self.port.memory[regs.TONE_PATH], self.said), (0, []))

    def test_it_says_if_the_transmitter_may_still_be_on(self):
        s = self.open()
        self.port.control = mock.Mock(side_effect=OSError('gone'))
        s.close()
        self.assertIn('UNPLUG THE ADAPTER', self.said[-1])
        self.assertTrue(self.port.closed)


class Values(unittest.TestCase):
    def test_the_null(self):
        self.assertEqual([generator.null(2437), generator.null(5180), generator.null(2437, 40, fresh=False)],
                         [generator.NULL_2G, generator.NULL_5G, generator.NULL])
        # More power moves it towards the generator's own (measured at 2416 MHz)
        for power, measured in ((16, complex(-996.8, -12.8)), (32, complex(-1001.6, -10.5))):
            self.assertLess(abs(generator.null(2416, power) - measured), 4)

    def test_words(self):
        self.assertEqual([generator.word(*v) for v in ((0, 0), (-1024, 0), (-1, -1), (5, 6))], [0, 0xc00, 0x0fff0fff, 0x60005])

    def test_the_sequence_of_a_play(self):
        """Every request of a start and a short play. They were compared once, one by one, with those of the code that made the measurements.
        So a change here is a change on the chip."""
        clock = fake.Clock()
        with fake.during(clock), mock.patch.object(boot.os, 'urandom', lambda n: bytes(range(n))):
            port = fake.Port(clock)
            s = session.Session(IMAGE, 2437, port=port, real=fake.Real(clock), log=lambda text: None)
            s.play(player.Words(noise(12 * player.CHUNK)), power=0)
            s.close()
        said = sha256(repr(port.requests).encode()).hexdigest()
        self.assertEqual((len(port.requests), said[:16]), GOLDEN)


GOLDEN = (652, 'b32b12dab1f145cb')

if __name__ == '__main__':
    unittest.main()
