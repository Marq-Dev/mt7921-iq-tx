# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The examples from the command line: what one makes, the other reads."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'


class Examples(unittest.TestCase):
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
