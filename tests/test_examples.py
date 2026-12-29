# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The examples from the command line: what one makes, the other reads. And the loopback with a pretended adapter and a pretended HackRF."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

from mt7921tx import compare, player, regs, samples
import test_cli

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
sys.path.append(str(EXAMPLES))
import loopback  # noqa: E402

# In place of hackrf_transfer: notes what it is asked for, and "records" what lies ready. Ends when it is told to, as the real one does
HACKRF = """
import pathlib, shutil, signal, sys
ready, said = map(pathlib.Path, sys.argv[1:3])
said.write_text(' '.join(sys.argv[3:]))
shutil.copy(ready, sys.argv[sys.argv.index('-r') + 1])
signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
signal.pause()
"""


class Packets(unittest.TestCase):
    def run_(self, name, *arguments):
        got = subprocess.run([sys.executable, EXAMPLES / name, *map(str, arguments)], capture_output=True, text=True, check=False)
        self.assertEqual(got.returncode, 0, got.stderr)
        return got.stdout

    def test_packets_as_samples(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'packets.cs16'
            self.run_('ble.py', file, '--mhz', 2426, '--count', 5)
            self.assertEqual(file.stat().st_size, 5 * 4000 * 4)
            self.assertEqual(self.run_('ble_hop.py', 'read', file, '--mhz', 2426, '--rate', 4e6), '2426 MHz: 5 right, 0 damaged\n')


class Loopback(test_cli.Commands):
    def setUp(self):
        super().setUp()
        self.ready, self.asked = self.folder / 'ready.cs8', self.folder / 'asked'
        self.enterContext(mock.patch.object(loopback, 'HACKRF', [sys.executable, '-c', HACKRF, str(self.ready), str(self.asked)]))

    def recording(self, x):
        """`x` as the HackRF gets it, 3 MHz lower and with its own steady offset, after 0.4 s of its noise."""
        quiet = int(.4 * loopback.RATE)
        noise = np.random.default_rng(1).normal(size=(quiet + len(x), 2)) @ [1, 1j] * .002
        noise[quiet:] += samples.turn(x.astype(np.complex64), loopback.BESIDE * 1e6, loopback.RATE)
        y = np.stack((noise.real, noise.imag), 1) * 128 + 2
        np.clip(np.rint(y), -128, 127).astype(np.int8).tofile(self.ready)

    def loopback(self, *arguments):
        out, said = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(said), mock.patch.object(sys, 'argv', ['loopback.py', *map(str, arguments)]):
            self.assertEqual(loopback.main(), 0, said.getvalue())
        return json.loads(out.getvalue())

    def test_a_tone(self):
        n = np.arange(int(.8 * loopback.RATE))
        self.recording(.05 * np.exp(2j * np.pi * (loopback.TONE - 8e3) * n / loopback.RATE) + .002 * np.exp(-2j * np.pi * 8e3 * n / loopback.RATE))
        one, = self.loopback('--tone', '--mhz', 2442, '--transmit', '--store', .1)
        self.assertEqual((one['fault'], one['line_at_mhz'], one['expected_at_mhz'], one['adapter']['play']['power']), (None, 2442.242, 2442.25, 0))
        self.assertAlmostEqual(one['recorded_dbfs'], -26, delta=.5)
        self.assertAlmostEqual(one['carrier_db'], -28, delta=1)
        self.assertEqual(one['more_gain_for_the_noise_db'], 0)
        asked = self.asked.read_text().split()
        self.assertEqual([asked[asked.index(k) + 1] for k in ('-f', '-s', '-a', '-p', '-l', '-g')], ['2439000000', '12800000', '0', '0', '16', '20'])

    def test_noise(self):
        """The first 150 ms of it, as they would arrive."""
        self.enterContext(mock.patch.object(loopback, 'PIECE', .15))
        x, rate = loopback.noise(1), regs.TICKS / player.USUAL
        y, = compare.played(x.tobytes(), 'cs16', loopback.SENT, [(0, int(.15 * rate))], .9 * 32768 / abs(x.astype(int)).max())
        self.recording(.1 * compare.on_air(y, rate, loopback.RATE, ppm=3., start=.01, carrier_db=-20, noise_db=-90))
        one, = self.loopback('--seconds', 1, '--gain', 24, 22, '--moment', 6, '--transmit', '--store', .1)
        self.assertEqual((one['moment'], one['gain'], one['fault'], one['adapter']['play']['armed_at']), (6, [24, 22], None, 6))
        self.assertAlmostEqual(one['error_db_each_second'][0], -32, delta=2)          # from the noise and the steps of 8 bits above
        self.assertAlmostEqual(one['ppm'], 3, delta=.2)
        self.assertEqual(one['start'], 'clean')
        self.assertAlmostEqual(complex(*one['best_null']), complex(*one['adapter']['null']) - .1 * np.sqrt(np.mean(abs(y) ** 2)), delta=1)
        self.assertFalse(list(self.folder.glob('recording*')))

    def test_nothing_arrives(self):
        self.recording(np.zeros(loopback.RATE // 2))
        one, = self.loopback('--seconds', 1, '--store', .1)
        self.assertEqual((one['heard'], one['fault'], self.heard()), (False, None, []))         # and nothing was sent without --transmit

    def test_without_a_hackrf(self):
        with mock.patch.object(loopback, 'HACKRF', ['no-such-program']), self.assertRaisesRegex(SystemExit, 'missing'):
            self.loopback('--transmit')
        self.assertEqual(self.ports, [])


if __name__ == '__main__':
    unittest.main()
