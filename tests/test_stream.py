# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Samples on their way to the adapter: files, the change of rate, the store between two processes, and what ordinary radio programs ask for."""
import json
from multiprocessing import shared_memory
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

from mt7921tx import compare, generator, player, regs, samples, server, stream

RATE, OFFSET = regs.TICKS / player.USUAL, complex(-1000, 5)


def signal(rate, seconds, share=.9, seed=3):
    """Noise in the middle `share` of the band, mostly below 1."""
    n = int(rate * seconds)
    f = np.fft.fft(np.random.default_rng(seed).standard_normal((n, 2)) @ [1, 1j])
    f[abs(np.fft.fftfreq(n)) > share / 2] = 0
    x = np.fft.ifft(f)
    return (x * .2 / np.sqrt(np.mean(abs(x) ** 2))).astype(np.complex64)


def values(words):
    i, q = (((words >> s & 0xfff).astype(int) ^ 0x800) - 0x800 for s in (0, 16))
    return i + 1j * q


class Files(unittest.TestCase):
    def test_kinds(self):
        x = signal(1e6, .004)
        pairs = np.stack((x.real, x.imag), 1).ravel()
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            np.rint(pairs * 127).astype('i1').tofile(d / 'a.cs8')
            np.rint(pairs * 127.5 + 127.5).astype('u1').tofile(d / 'a.cu8')
            np.rint(pairs * 32767).astype('<i2').tofile(d / 'a.cs16')
            np.rint(pairs * 32767).astype('<i2').tofile(d / 'b.C16')
            (d / 'b.TXT').write_text('sample_rate=1000000\ncenter_frequency=2437000000\n')
            x.tofile(d / 'a.cf32')
            x.tofile(d / 'c.sigmf-data')
            about = {'global': {'core:datatype': 'cf32_le', 'core:sample_rate': 1e6}, 'captures': [{'core:frequency': 5e9}]}
            (d / 'c.sigmf-meta').write_text(json.dumps(about))
            for name, rate, middle in (('a.cs8', 1e6, None), ('a.cu8', 1e6, None), ('a.cs16', 1e6, None), ('b.C16', None, 2437e6), ('a.cf32', 1e6, None),
                                       ('c.sigmf-meta', None, 5e9)):
                path, kind, got, found = samples.about(d / name, rate, None)
                self.assertEqual((got, found), (1e6, middle), name)
                self.assertLess(abs(samples.numbers(path.read_bytes(), kind) - x).max(), .012, name)
                self.assertAlmostEqual(samples.loudest(path, kind), max(abs(x.real).max(), abs(x.imag).max()), delta=.012)
            with self.assertRaises(ValueError):
                samples.about(d / 'a.cs8', None, None)     # nobody says the rate


class Converter(unittest.TestCase):
    def convert(self, x, rate, cuts=(), **more):
        c = stream.Converter(rate, player.USUAL, offset=OFFSET, **more)
        return np.concatenate([c(p) for p in np.split(x, list(cuts))] + [c.rest()]), c

    def test_the_same_as_a_whole_file(self):
        """The C code, piece by piece, against samples.resample with whole FFTs."""
        for rate, share in ((48e3, .9), (2e6, .9), (40e6 / 7, .8), (RATE, .9), (8e6, .6)):
            x = signal(rate, .05, share)
            words, c = self.convert(x, rate, [1, 7, len(x) // 3], mhz=2416, shift=1e4, ppm=13)
            want = samples.turn(samples.resample(x, rate, RATE, True), 1e4 + 2416 * 13, RATE) * samples.room(OFFSET)
            self.assertLess(abs(len(words) - len(want)), 3)
            inner = slice(int(.01 * RATE), int(.04 * RATE))
            got = values(words)[inner] - OFFSET
            self.assertLess(10 * np.log10(np.mean(abs(got - want[inner]) ** 2) / np.mean(abs(want[inner]) ** 2)), -45, rate)
            self.assertEqual(c.cut.value, 0)

    def test_any_pieces(self):
        x = signal(3e6, .02)
        cuts = np.sort(np.random.default_rng(1).integers(0, len(x), 200))
        self.assertTrue(np.array_equal(self.convert(x, 3e6)[0], self.convert(x, 3e6, cuts)[0]))

    def test_limits(self):
        x = signal(2e6, .02) * 20
        x[1000], x[2000], x[3000] = np.nan, np.inf, 1e30
        words, c = self.convert(x, 2e6)
        self.assertGreater(c.cut.value, 1000)
        self.assertTrue(player.Words.allowed(words))
        for wrong in ({'level': 1}, {'level': -50}, {'offset': complex(-1000, 1024)}, {'old': 20e6}):
            with self.assertRaises(ValueError):
                stream.Converter(**{'old': 2e6, 'period': player.USUAL, **wrong})

    def test_level(self):
        x = signal(2e6, .02)
        full, half = (values(self.convert(x, 2e6, level=v)[0]) - OFFSET for v in (0., -6.0206))
        self.assertAlmostEqual(np.std(half) / np.std(full), .5, delta=.001)

    def test_values_for_the_moments_at_which_they_leave(self):
        late, hz = np.zeros(regs.LAP), 1.3e6
        late[100:400], late[4000:4010] = 40, -45           # ns
        x = .5 * np.exp(2j * np.pi * hz * np.arange(60000) / 9e6)
        words, _ = self.convert(x, 9e6, [1, 5000, 5001], late=late)
        n = np.arange(len(words))
        turned = np.angle((values(words) - OFFSET) * np.exp(-2j * np.pi * hz * n / RATE))
        self.assertLess(np.abs(turned - 2 * np.pi * hz * late[n % regs.LAP] * 1e-9)[50:30000].max(), .01)

    def test_the_drift_while_warming_up_is_taken_off(self):
        words, _ = self.convert(np.full(100000, .5, np.complex64), 2e4, [7, 50000], mhz=2416, warm=1.)       # five seconds
        x = values(words) - OFFSET
        for t, more in ((1, 0), (4, .56)):
            part = x[int(t * RATE):int((t + .05) * RATE)]
            hz = np.angle(np.mean(part[100:] * np.conj(part[:-100]))) / 2 / np.pi / 100 * RATE
            self.assertAlmostEqual(hz, more * 2416, delta=30)
        self.assertLess(np.abs(np.diff(x[int(2 * RATE):int(2.2 * RATE)])).max(), 5)        # and the phase never jumps

    def test_late_switches_are_cancelled(self):
        """Some values come late. Within the band the changed words give what the original ones would give on time."""
        over, late = 64, np.zeros(regs.LAP)
        late[[0, 1, 5, 4100, 4101, 9000, regs.LAP - 3]] = 40, 25, -20, 50, 12, 30, 35
        rng, n = np.random.default_rng(4), 3 * regs.LAP + 5000
        x = np.fft.ifft(np.fft.fft(rng.normal(size=(n, 2)).view(complex)[:, 0]) * (abs(np.fft.fftfreq(n)) * RATE < 2.25e6))
        words = samples.words(np.rint(x / np.abs(x).max() * 1000 + generator.NULL))
        whole, parts = (stream.Switches(late, player.USUAL) for _ in range(2))
        sent = np.concatenate((whole(words), whole.rest()))
        self.assertEqual(len(sent), n)
        self.assertTrue(np.array_equal(sent, np.concatenate([parts(p) for p in np.split(words, [1, 50, 20480, 20481, 41100])] + [parts.rest()])))

        def played(words, late, at):                       # what the converter holds, in 64ths of a value, around one place, within the band
            v = values(words[at - 100:at + 100])
            y = np.repeat(v, over)
            for k in range(1, 200):
                if by := late[(at - 100 + k) % regs.LAP]:
                    m = round(abs(by) * 1e-9 * RATE * over)
                    y[k * over - m * (by < 0):k * over + m * (by > 0)] = v[k - 1] if by > 0 else v[k]
            return np.fft.ifft(np.fft.fft(y) * (abs(np.fft.fftfreq(len(y), 1 / RATE / over)) < 2.25e6))[60 * over:-60 * over]
        for at in (regs.LAP + 3, 4100, regs.LAP + 9000):
            want = played(words, 0 * late, at)
            before, after = (np.mean(abs(played(w, late, at) - want) ** 2) for w in (words, sent))
            self.assertLess(after, before / 8)

    def test_the_measured_times(self):
        late, switches = stream.timing()
        self.assertEqual((late.shape, switches.shape), ((regs.LAP,), (regs.LAP,)))
        self.assertLess(max(np.abs(late).max(), np.abs(switches).max()), 125)              # ns
        self.assertFalse(stream.is_timed(b'another program', player.USUAL))
        behind = stream.Behind()
        t = np.linspace(0, 40, 40001)
        self.assertAlmostEqual(behind(40), np.interp(t, *zip(*stream.WARMING)).mean() * 40e-6, delta=2e-6)
        self.assertEqual(stream.Behind(0.)(30), 0)


class Laps(unittest.TestCase):
    """The feeder's side of the store."""
    def source(self, laps, seconds=30.):
        store = stream.Store(10)
        self.addCleanup(store.close)
        for n in range(laps):
            store.words[n], store.sums[n] = n + 1, (n + 1) * regs.LAP
        store.put(stream.WRITTEN, laps)
        return stream.Source(store, 0xc00, seconds, RATE), store

    def test_in_order_then_silence_then_the_end(self):
        source, store = self.source(3)
        store.put(stream.OVER, 1)
        got = np.frombuffer(source.first(3) + b''.join(iter(lambda: bytes(source.lap() or b''), b'')), '<u4').reshape(-1, regs.LAP)
        self.assertEqual([int(v) for v in got[:, 0] & ~np.uint32(regs.MARK_IQ)], [1, 2, 3, 0xc00, 0xc00])
        self.assertEqual([bool(v & regs.MARK_IQ) for v in got[:, 0]], [False, True, False, True, False])
        self.assertEqual(source.total(4 * regs.LAP + 5), (6 * regs.LAP + 0xc00 * (regs.LAP + 5)) & 0xffffffff)
        self.assertEqual(source.report()['ended'], 'the source has ended')

    def test_an_empty_store_is_silence_and_is_counted(self):
        source, store = self.source(1)
        source.lap()
        self.assertEqual(np.frombuffer(source.lap(), '<u4')[0] & 0xfff, 0xc00)
        store.words[1], store.sums[1] = 7, 7 * regs.LAP
        store.put(stream.WRITTEN, 2)
        self.assertEqual(np.frombuffer(source.lap(), '<u4')[0] & 0xfff, 7)
        self.assertEqual((source.report()['laps_missed'], source.report()['gaps']), (1, 1))
        self.assertTrue(all(source.lap() is not None for _ in range(source.idle)))
        self.assertIn('nothing came', source.why)

    def test_time_and_stop(self):
        source, _ = self.source(5, 8 * regs.LAP / RATE)
        self.assertEqual(sum(1 for _ in iter(source.lap, None)), 8)
        source, _ = self.source(5)
        source.stop()
        self.assertEqual(sum(1 for _ in iter(source.lap, None)), stream.TAIL)


class Process(unittest.TestCase):
    """The converter as the process of its own that it is."""
    def test_a_file(self):
        x = signal(2e6, .05)
        with tempfile.TemporaryDirectory() as d:
            x.tofile(Path(d) / 'x.cf32')
            with stream.Live(str(Path(d) / 'x.cf32'), 'cf32', 2e6, b'', 1., offset=OFFSET, warm=0.) as live:
                live.wait()
                got = np.concatenate([np.frombuffer(p, '<u4').copy() for p in iter(live.source.lap, None)]) & ~np.uint32(regs.MARK_IQ)
        c = stream.Converter(2e6, player.USUAL, offset=OFFSET)
        want = np.concatenate((c(x), c.rest()))
        self.assertTrue(np.array_equal(got[:len(want)], want))
        self.assertEqual(set(got[len(want):].tolist()), {c.silent})

    def test_nothing_comes(self):
        with stream.Live('/dev/null', 'cf32', 2e6, b'', 1.) as live, self.assertRaisesRegex(RuntimeError, 'sent nothing'):
            live.wait()

    def test_a_converter_that_ends_at_once(self):
        with mock.patch.object(stream.sys, 'executable', shutil.which('false')), stream.Live('tone:1e5', 'cf32', 1e6, b'', 1.) as live, \
                self.assertRaisesRegex(RuntimeError, 'before it began'):
            live.wait()

    def test_a_converter_that_cannot_start_leaves_no_memory_behind(self):
        made, shared = [], stream._shared
        with mock.patch.object(stream.sys, 'executable', '/no/such/python'), self.assertRaises(FileNotFoundError), \
                mock.patch.object(stream, '_shared', lambda *a: made.append(shared(*a)) or made[-1]):
            stream.Live('tone:1e5', 'cf32', 1e6, b'', 1.)
        with self.assertRaises(FileNotFoundError):
            shared_memory.SharedMemory(made[0].name)


class Server(unittest.TestCase):
    def test_what_a_program_may_ask_for(self):
        self.assertEqual(server.wanted('send rate=2e6 hz=2437.5e6 gain=-3 kind=cs16', 2437, 0), {'rate': 2e6, 'shift': 5e5, 'level': -3, 'kind': 'cs16'})
        for line in ('send', 'about it', 'send rate=2e6 hz=2437e6 gain=1 kind=cs16', 'send rate=9e6 hz=2437e6 gain=0 kind=cs16',
                     'send rate=2e6 hz=2440e6 gain=0 kind=cs16', 'send rate=nan hz=2437e6 gain=0 kind=cs16', 'send rate=2e6 hz=2437e6 gain=0 kind=words'):
            with self.assertRaises(ValueError):
                server.wanted(line, 2437, 0)

    def test_a_conversation(self):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        got = []
        thread = threading.Thread(target=lambda: got.append(server.meet(port, 2437, 0., 30., True)))
        with mock.patch('sys.stderr'):
            thread.start()
            said = []
            for line in ('about', 'send rate=1 hz=2 gain=3 kind=4', 'send rate=1e6 hz=2437e6 gain=0 kind=cf32'):
                for _ in range(200):
                    try:
                        link = socket.create_connection(('127.0.0.1', port), 5)
                        break
                    except ConnectionRefusedError:
                        threading.Event().wait(.01)
                self.addCleanup(link.close)
                link.sendall(line.encode() + b'\n')
                said.append(link.makefile().readline().split()[0])
            thread.join(5)
        self.assertEqual(said, ['ok', 'no', 'ok'])
        self.assertEqual(got[0][1]['rate'], 1e6)
        got[0][0].close()


class Compare(unittest.TestCase):
    def test_a_recording_follows_the_file(self):
        """A calculated recording: the error, the mirror image, the carrier and the frequency come out as they were put in."""
        rate = 1e6                                         # lower than on the adapter, so that this is quick
        y, other = (signal(rate, .06, .5, seed) * 2000 for seed in (3, 9))
        for ppm, mhz in ((13.4, 2437), (-9.1, 5785)):
            got = compare.on_air(y, rate, rate, ppm=ppm, mhz=mhz, start=.2) + .3            # .3: the receiver's own offset
            out = compare.fit(y, got, rate, mhz, first=.25)
            self.assertLess(out['error_db'], -23)
            self.assertAlmostEqual(out['receiver_noise_db'], -25 + 10 * np.log10(.5), delta=1)
            self.assertAlmostEqual(out['carrier_db'], 0, delta=.5)
            self.assertAlmostEqual(out['mirror_db'], -30, delta=1.5)
            self.assertAlmostEqual(out['ppm'], ppm, delta=.1)
            self.assertAlmostEqual(out['starts_at_s'], .2, delta=1e-3)
        self.assertIsNone(compare.fit(other, got, rate, mhz, first=.25))

    def test_what_the_player_makes_of_a_file(self):
        """The same values as the live path, down to the phase of the warm-up drift, apart from the corrections for values that leave late."""
        x, rate = signal(2e6, .9), regs.TICKS / player.USUAL
        x = np.rint(np.stack((x.real, x.imag), 1) * 20000).astype('<i2')
        with tempfile.TemporaryDirectory() as d, mock.patch.object(stream, 'is_timed', lambda *_: True):
            x.tofile(Path(d) / 'x.cs16')
            with stream.Live(str(Path(d) / 'x.cs16'), 'cs16', 2e6, b'', 1., 1., offset=OFFSET) as live:
                live.wait()
                got = values(np.concatenate([np.frombuffer(p, '<u4').copy() for p in iter(live.source.lap, None)])) - OFFSET
        parts = [(0, 30000), (int(.8 * rate), 30000)]
        for (at, many), want in zip(parts, compare.played(x.tobytes(), 'cs16', 2e6, parts)):
            here = got[at:at + many]
            self.assertLess(np.mean(abs(here - want) ** 2) / np.mean(abs(want) ** 2), 1e-3)
        steady = compare.played(x.tobytes(), 'cs16', 2e6, parts[1:], warm=0.)[0]
        self.assertGreater(np.mean(abs(here - steady) ** 2) / np.mean(abs(here) ** 2), .1)        # another phase, without the drift

    def test_a_noisy_start_and_the_null_value(self):
        """Pulses where I passes the generator's zero, a filter in the receiver and a wrong null value, all found again."""
        rate, null, rng = 1e6, complex(-985, -16), np.random.default_rng(4)
        y = np.rint(signal(rate, .2, .6).view(np.float32) * 1000).view(np.complex64)
        up = np.concatenate(([False], (y.real[1:] >= -39) & (y.real[:-1] < -39)))
        strength = np.sqrt(np.mean(abs(y) ** 2))
        for share in (0, .3):
            hit = up & (rng.random(len(y)) < share)
            on_air = compare.on_air(y + 45 * hit, rate, rate, ppm=5., start=.1, carrier_db=20 * np.log10(20 / strength), noise_db=-28, fine=2)
            on_air = on_air + .1 * np.concatenate((np.zeros(2), on_air[:-2]))         # an echo stands for the filter
            out = compare.fit(y, on_air.astype(np.complex64), rate, first=.12, null=null)
            self.assertAlmostEqual(out['pulse_steps'], 45 * share, delta=1.5)
            self.assertAlmostEqual(out['best_null'][0], null.real - 20 - 45 * hit.mean(), delta=2)
            self.assertAlmostEqual(out['best_null'][1], null.imag, delta=2)
            self.assertLess(out['equalized_error_db'], out['error_db'] - 3)


class Module(unittest.TestCase):
    def test_what_it_starts_with(self):
        """The command line needs neither an adapter nor libusb for its help."""
        out = subprocess.run([sys.executable, '-m', 'mt7921tx', '--help'], capture_output=True, text=True, check=True).stdout
        self.assertIn('Nothing is transmitted without --transmit', out)


if __name__ == '__main__':
    unittest.main()
