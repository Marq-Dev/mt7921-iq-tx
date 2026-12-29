# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Every command as a user types it, with pretended adapters."""
from contextlib import contextmanager, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import signal
import socket
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

import fake
from mt7921tx import cli, compare, player, regs, samples, session, stream, tones, usb
from mt7921tx.frames import cli as frames_cli
from mt7921tx.frames import he, joined
import test_session
import vendor


class Commands(fake.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clock = fake.Clock()
        self.enterContext(fake.during(self.clock))
        self.how, self.ports, self.finish = {}, [], None
        (self.folder / 'iqtx.bin').write_bytes(test_session.IMAGE)
        self.enterContext(mock.patch.dict(cli.os.environ, MT7921TX_IMAGE=str(self.folder / 'iqtx.bin')))
        self.enterContext(mock.patch.object(usb, 'Port', self.port))
        self.enterContext(mock.patch.object(session.realtime, 'scheduler', lambda: fake.Real(self.clock)))

    def port(self, where=None):
        self.ports.append(fake.Port(self.clock, **self.how))
        return self.ports[-1]

    def run_(self, *arguments, code=0):
        """The command's answer as JSON if it is that, and what it says beside it."""
        out, said = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(said):
            try:
                got = cli.main([str(a) for a in arguments])
            except SystemExit as e:
                got, _ = 1, said.write(str(e))
        self.assertEqual(got, code, said.getvalue())
        text = out.getvalue()
        return json.loads(text) if text.startswith('{') else text, said.getvalue()

    def heard(self):
        """What was sent with the generator on, without the marks."""
        return [w & ~np.uint32(regs.MARK_IQ) for on, w in self.ports[-1].sent if on]

    def signal(self, name='x.cs16'):
        x = (np.random.default_rng(1).normal(size=(200_000, 2)) * 4000).astype('<i2')
        x.tofile(self.folder / name)
        return self.folder / name


class Radio(Commands):
    def test_check_never_transmits(self):
        got, _ = self.run_('check')
        self.assertEqual((got['start'], got['practice']['fault'], got['transmit_gain'], self.heard()), ('warm', None, 96, []))
        self.assertNotIn('where', got['usb'])
        self.assertTrue(self.ports[0].closed)

    def test_play_needs_the_word_transmit(self):
        path = self.signal()
        got, said = self.run_('play', path, '--rate', 2e6, '--store', .1)
        self.assertEqual((got['play']['fault'], self.heard()), (None, []))
        self.assertIn('Add --transmit', said)
        got, _ = self.run_('play', path, '--rate', 2e6, '--transmit', '--power', 3, '--shift', 1e5, '--store', .1, '--moment', 6)
        self.assertEqual((got['play']['fault'], got['play']['power'], got['play']['armed_at'], got['source']['laps_missed']), (None, 3, 6, 0))
        sent, = self.heard()
        self.assertGreater(len(sent), .1 * regs.TICKS / player.USUAL)
        self.assertTrue(player.Words.allowed(sent))

    def test_a_tone_from_this_program(self):
        got, _ = self.run_('play', 'tone:250000', '--seconds', 1, '--transmit', '--store', .1, '--warm', 0, '--null', -1000, -12.5)
        self.assertEqual((got['source']['ended'], got['null']), ('the time is up', [-1000, -12.5]))
        x = self.heard()[0][:1 << 16]
        i, q = (((x >> s & 0xfff).astype(int) ^ 0x800) - 0x800 for s in (0, 16))
        self.assertAlmostEqual(i[4096:].mean() + 1j * q[4096:].mean(), -1000 - 12.5j, delta=1)
        f = np.fft.fft(i - i.mean() + 1j * q)
        self.assertAlmostEqual(abs(np.fft.fftfreq(len(f), player.USUAL / regs.TICKS)[abs(f).argmax()]), 250e3, delta=1)

    def test_saved_settings_and_a_cold_start(self):
        for name in 'ab':
            self.run_('save', self.folder / name)
        self.assertIn('Name a new file', self.run_('save', self.folder / 'a', code=1)[1])
        self.how = {'clocks_set': False}
        for how in (['--copies', self.folder / 'a', self.folder / 'b'], ['--cold']):
            got, _ = self.run_('check', *how)
            self.assertEqual((got['start'], got['clocks_as_expected']), ('cold', True))
        self.assertIn('Name a new file', self.run_('save', self.folder / 'c', '--cold', code=1)[1])
        self.assertIn('nothing to save', self.run_('save', self.folder / 'c', code=1)[1])

    def test_a_fault_is_said_and_is_the_exit_code(self):
        finish, count = fake.Port.finish, []

        def late(port):
            count.append(1)
            finish(port)
            if len(count) > 1:                       # not in the practice run
                port.memory[fake.MAIL + regs.MB_END] = 3
        with mock.patch.object(fake.Port, 'finish', late):
            got, _ = self.run_('play', self.signal(), '--rate', 2e6, '--transmit', '--store', .1, code=1)
        self.assertIn('too late', got['play']['fault'])
        self.assertTrue(got['play']['generator_off'])

    def test_what_is_missing(self):
        with mock.patch.dict(cli.os.environ, MT7921TX_IMAGE=str(self.folder / 'none')):
            self.assertIn('Build it with firmware/build.py', self.run_('check', code=1)[1])
        with mock.patch.object(usb, 'Port', side_effect=OSError('no adapter with 0e8d:7961 found')):
            self.assertIn('no adapter', self.run_('check', code=1)[1])
        self.assertIn('--rate', self.run_('play', '-', code=1)[1])
        self.assertEqual(self.ports, [])

    def test_tones(self):
        words = tones.pack(np.random.default_rng(1).integers(-30, 30, 50_000), np.full(50_000, 2))
        words.tofile(self.folder / 'x.u32')
        got, _ = self.run_('tones', self.folder / 'x.u32', '--mhz', 2441, '--transmit')
        self.assertIsNone(got['play']['fault'])
        self.assertTrue(((self.ports[0].sent[-1][1] & ~np.uint32(regs.MARK_TONES))[:50_000] == words).all())

    def test_serve(self):
        self.enterContext(mock.patch.object(session.realtime, 'scheduler', lambda: fake.Real(self.clock, slow=True)))
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        x = (np.random.default_rng(1).normal(size=(100_000, 2)) * .2).astype(np.float32)
        said = []

        def program():
            for _ in range(300):
                try:
                    link = socket.create_connection(('127.0.0.1', port), 30)
                    break
                except ConnectionRefusedError:
                    time.sleep(.01)
            with link, link.makefile('rb') as answers:
                link.sendall(b'send rate=1e6 hz=2437e6 gain=0 kind=cf32\n')
                said.append(answers.readline())
                link.sendall(x.tobytes())
                link.shutdown(socket.SHUT_WR)
                said.append(answers.readline())
        thread = threading.Thread(target=program)
        thread.start()
        got, _ = self.run_('serve', '--port', port, '--seconds', 1, '--transmit', '--store', .05)
        thread.join(10)
        self.assertIsNone(got['play']['fault'])
        self.assertEqual(said[0].split()[0], b'ok')
        self.assertIn(b'cut=0 ended=the source has ended', said[1])
        self.assertGreater(max(np.unique(some).size for some in self.heard()), 1000)

    def test_turns_needs_one_adapter_and_no_driver(self):
        path = self.signal()
        for found, there, words in (([], False, 'exactly one'), ([{}, {}], False, 'exactly one'), ([{}], True, 'modprobe -r')):
            with mock.patch.object(usb, 'adapters', lambda found=found: found), mock.patch.object(Path, 'exists', lambda _, there=there: there):
                self.assertIn(words, self.run_('turns', path, self.folder / 'out', '--rate', 5e5, '--receiver', 'x', code=1)[1])

    def test_ctrl_c_ends_a_play_in_order(self):
        lap, count = stream.Source.lap, []

        def later(source):
            count.append(1)
            if len(count) == 40:
                signal.raise_signal(signal.SIGINT)
            return lap(source)
        with mock.patch.object(stream.Source, 'lap', later):
            got, _ = self.run_('play', 'tone:1e5', '--seconds', 5, '--transmit', '--store', .3)
        self.assertEqual((got['source']['ended'], got['play']['fault']), ('stopped', None))
        self.assertLess(got['source']['laps_sent'], 60)


class Recordings(Commands):
    def test_compare(self):
        """A calculated recording: the receiver tuned 1 MHz lower, the adapter 13.1 ppm too low."""
        rng, n = np.random.default_rng(3), 30_000
        x = np.fft.ifft(np.fft.fft(rng.normal(size=(n, 2)) @ [1, 1j]) * (abs(np.fft.fftfreq(n, 1e-6)) < 3e5))
        x = (x / abs(x).max()).astype(np.complex64)
        x.tofile(self.folder / 'sent.cf32')
        values, = compare.played(x.tobytes(), 'cf32', 1e6, [(0, 1 << 20)], .9 / max(abs(x.real).max(), abs(x.imag).max()))
        y = compare.on_air(values, regs.TICKS / player.USUAL, ppm=13.1, start=.1, noise_db=-30)
        z = samples.turn(y, 1e6, 8e6)
        np.clip(np.rint(np.stack((z.real, z.imag), 1) * 25), -127, 127).astype(np.int8).tofile(self.folder / 'got.cs8')
        how = ('--rate', 1e6, '--recorded-rate', 8e6, '--recorded-mhz', 2436)
        got, _ = self.run_('compare', self.folder / 'sent.cf32', self.folder / 'got.cs8', *how, '--null', -1024, 0)
        self.assertAlmostEqual(complex(*got['best_null']), -1024 - np.sqrt(np.mean(abs(values) ** 2)), delta=8)       # the carrier is as strong as the signal
        self.assertAlmostEqual(got['pulse_steps'], 0, delta=1)
        for name, want, by in (('error_db', -38, 3), ('mirror_db', -30, 1), ('carrier_db', 0, 1), ('ppm', 13.1, .2), ('starts_at_s', .1, .001)):
            self.assertAlmostEqual(got[name], want, delta=by, msg=name)
        x[::-1].tofile(self.folder / 'other.cf32')
        self.assertIn('not in the recording', self.run_('compare', self.folder / 'other.cf32', self.folder / 'got.cs8', *how, code=1)[1])
        self.assertEqual(self.ports, [])

    def test_a_recording_that_began_long_before(self):
        """The receiver 3 MHz lower, as in docs/setup.md. The signal is then beside the band that the comparison looks at, before it is moved there."""
        rng, n = np.random.default_rng(3), 60_000
        x = np.fft.ifft(np.fft.fft(rng.normal(size=(n, 2)) @ [1, 1j]) * (abs(np.fft.fftfreq(n, 1e-6)) < 3e5))
        x = (x / abs(x).max()).astype(np.complex64)
        x.tofile(self.folder / 'sent.cf32')
        values, = compare.played(x.tobytes(), 'cf32', 1e6, [(0, 1 << 20)])
        y = compare.on_air(values, regs.TICKS / player.USUAL, ppm=-4., start=1.8, noise_db=-30)
        y[4_000_000:4_160_000] += 5                  # a burst of 20 ms from somebody else, before
        z = samples.turn(y, 3e6, 8e6)
        np.clip(np.rint(np.stack((z.real, z.imag), 1) * 25), -127, 127).astype(np.int8).tofile(self.folder / 'got.cs8')
        got, _ = self.run_('compare', self.folder / 'sent.cf32', self.folder / 'got.cs8', '--rate', 1e6, '--recorded-rate', 8e6, '--recorded-mhz', 2434)
        for name, want, by in (('ppm', -4, .2), ('starts_at_s', 1.8, .001), ('carrier_db', 0, 1), ('error_db', -38, 3)):
            self.assertAlmostEqual(got[name], want, delta=by, msg=name)


class Frames(fake.TestCase):
    def run_(self, *arguments, code=0):
        out, said = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(said):
            try:
                got = frames_cli.main([str(a) for a in arguments])
            except SystemExit as e:
                got, _ = 1, said.write(str(e))
        self.assertEqual(int(got or 0), code, said.getvalue())
        return out.getvalue(), said.getvalue()

    def test_make_and_send(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rng, n = np.random.default_rng(1), 450_000
        x = np.fft.fft(rng.normal(size=(n, 2)) @ [1, 1j]) * (abs(np.fft.fftfreq(n, 1 / 20e6) - 5.4e6) < .4e6)
        (np.fft.ifft(x) / abs(np.fft.ifft(x)).max()).astype(np.complex64).tofile(folder / 'x.cf32')
        out, _ = self.run_('make', folder / 'x.cf32', folder / 'x.frames', '--bands', '5.4:1', '--rate', 20e6)
        about = json.loads(out)
        self.assertLess(max(about['calculated_error_db']), -17)
        self.assertIn('is there already', self.run_('make', folder / 'x.cf32', folder / 'x.frames', '--bands', '5.4:1', '--rate', 20e6, code=1)[1])
        adapter = self.enterContext(self.adapter())
        self.assertEqual(json.loads(self.run_('ask')[0])['dbm']['20 MHz'], [-14.5] * 12)
        self.assertIn('not as wanted', self.run_('send', folder / 'x.frames', '--channel', 5, '--transmit', code=1)[1])
        self.assertIn('Add --transmit', self.run_('send', folder / 'x.frames', '--channel', 4)[1])
        self.assertEqual((adapter.out, adapter.written), ([], set()))
        got = json.loads(self.run_('send', folder / 'x.frames', '--channel', 4, '--transmit')[0])
        self.assertEqual((got['error'], got['counted'], got['back']), (None, about['count'], True))
        self.assertEqual(adapter.out, frames_cli.stored(folder / 'x.frames')[1])

    @contextmanager
    def adapter(self):
        """In place of the real one. Its clock is the command's, too."""
        there = vendor.Adapter()
        real = SimpleNamespace(clock=there.clock.monotonic, start=lambda: None, stop=lambda: None)
        with mock.patch.object(usb, 'Port', lambda **_: there), mock.patch.object(frames_cli, 'time', there.clock), \
                mock.patch.object(frames_cli.realtime, 'scheduler', lambda: real):
            yield there

    def test_read_tells_ours_from_others(self):
        folder, rng = Path(self.enterContext(tempfile.TemporaryDirectory())), np.random.default_rng(3)
        ours, other = joined.header(5) + rng.bytes(300), b'\x88\0' + rng.bytes(300)
        x = np.concatenate([np.concatenate((np.zeros(900), he.modulate(body, 4, 77))) for body in (ours, other)] + [np.zeros(900)])
        x = x / abs(x).max() * 100 + rng.normal(size=(len(x), 2)) @ [1, 1j]
        np.stack((x.real, x.imag), 1).round().astype(np.int8).tofile(folder / 'x.cs8')
        got = json.loads(self.run_('read', folder / 'x.cs8')[0])
        self.assertEqual(([f['start'] for f in got['ours']], got['others']), ([77], 1))


if __name__ == '__main__':
    sys.exit(unittest.main())
