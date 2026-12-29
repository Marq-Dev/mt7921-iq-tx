# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Sending, receiving and sending again with a pretended adapter and a pretended recorder."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

import fake
from mt7921tx import generator, regs, samples, session
from mt7921tx import turnaround as turn

RECEIVER = '''#!{python}
import os, sys
print('ready', flush=True)
if not sys.stdin.readline():
    sys.exit(1)
print('program 1.5 ms', file=sys.stderr)
print('gain before:', len(open(os.environ['MT7921TX_KEEP']).readlines()), *sys.argv[sys.argv.index('--gain') + 1:][:3], file=sys.stderr)
open(sys.argv[-2], 'wb').write(bytes({part} * int(sys.argv[-1])))
'''


class Turns(unittest.TestCase):
    def go(self, part=4, answer=True, **more):
        """Three plays of 0.1 s, with a reception after the first two."""
        clock = fake.Clock()
        port = fake.Port(clock)
        rng = np.random.default_rng(1)
        x = (rng.normal(size=(60_000, 2)) * 5000).astype('<i2')

        class Receiver(turn.Receiver):
            def go(self):
                assert port.closed and not port.memory[regs.TONE_CTL] >> 30 & 1
                port.note('receives')
                for b, a in turn.CHANGED:            # what receiving does to the chip
                    port.analog[int(b), a] = 0x5a5a5a5a
                for n in (0, 1):
                    port.analog[n, regs.PATH_ASKED], port.analog[n, regs.PATH_HOLD], port.analog[n, regs.PATH_STATE] = 0x3fb0b, regs.PATH_HELD, 0x3fbcb
                port.analog[0, 0x60c] = 79 << 16
                port.memory[regs.DMA_CONFIG] &= ~regs.DMA_RECEIVE
                if not answer:
                    port.memory[turn.LENT] = 0x0f000000
                return super().go()
        with tempfile.TemporaryDirectory() as d, fake.during(clock), mock.patch.object(turn, 'Receiver', Receiver), \
                mock.patch.object(session.boot, 'checksum', lambda _: 0):
            program = Path(d) / 'iqtx_receive'
            program.write_text(RECEIVER.format(python=sys.executable, part=part))
            program.chmod(0o755)
            said = []
            before = dict(port.analog)
            error = got = None
            with session.Session(bytes(4096), 2476, port=port, real=fake.Real(clock), log=said.append) as s:
                try:
                    got = turn.run(s, x.tobytes(), 'cs16', 5e5, program, Path(d) / 'out', 3, .1, .1, 2424, 0, fixed=(5, 7, 0), **more)
                except RuntimeError as e:
                    error = e
        return port, got, error, said, before

    def test_sends_receives_and_sends(self):
        port, got, error, said, before = self.go()
        self.assertIsNone(error)
        self.assertEqual(said, [])
        self.assertEqual([p['fault'] for p in got['plays']], [None] * 3)
        self.assertEqual([on for on, _ in port.sent], [False, True, True, True])        # the practice run has the generator off
        self.assertEqual(port.booted, 1)                                                  # and nothing is loaded again
        self.assertEqual([r['values'] for r in got['received']], [turn.RATE // 10 // 2048 * 2048] * 2)
        self.assertEqual(got['received'][0]['gain'], [f'before: {len(turn.AGAIN) + 1} 5 7 0'])
        self.assertEqual([p['forced_paths'] for p in got['plays']], [False, True, True])
        self.assertEqual([p['transmit_gain'] for p in got['plays']], [96, 79, 79])
        for b, a in turn.CHANGED:
            self.assertEqual(port.analog[int(b), a], before[int(b), a])
        # The kernel driver gets the adapter back only at the very end
        self.assertEqual([r[1] for r in port.requests if r[0] == 'close'], [False, False, True])
        self.assertFalse(port.memory[regs.TONE_CTL] >> 30 & 1)
        self.assertEqual({v for (n, a), v in port.analog.items() if n < 2 and a == regs.PATH_ASKED}, {regs.PATH_STANDBY})

    def test_the_same_samples_every_time(self):
        port, *_ = self.go()
        parts = [np.stack([((w >> s & 0xfff).astype(np.int32) ^ 0x800) - 0x800 for s in (0, 16)], 1) for _, w in port.sent[1:]]
        means = [p.mean(0) for p in parts]
        first = generator.NULL_2G
        self.assertLess(abs(complex(*means[0]) - first), 2)        # as after plugging in
        self.assertLess(abs(complex(*means[1]) - generator.NULL), 2)
        self.assertTrue((parts[1] == parts[2]).all())
        self.assertGreater(np.corrcoef(parts[0][:, 1], parts[1][:, 1])[0, 1], .999)
        self.assertLess(max(p[:, 0].max() for p in parts), samples.room(generator.NULL) - 1024 + 1)

    def test_a_reception_that_fails(self):
        port, _, error, said, _ = self.go(part=2)
        self.assertIn('received', str(error))
        self.assertEqual([on for on, _ in port.sent], [False, True])
        self.assertTrue(port.closed)
        self.assertEqual(said, [])                                                         # it was off before the adapter was lent

    def test_a_program_that_does_not_come_back(self):
        port, _, error, *_ = self.go(answer=False)
        self.assertIn('does not wait', str(error))
        self.assertEqual([on for on, _ in port.sent], [False, True])

    def test_awake(self):
        good = {turn.LENT: 0x123456, regs.MAILBOX: regs.BOOT_MAGIC, regs.MAILBOX + regs.MB_STATE: 1, regs.MAILBOX + regs.MB_COMMAND: 0}
        chip = mock.Mock(read=good.__getitem__)
        turn.awake(chip)
        chip.download.assert_called_once_with(True)
        for a, v in ((regs.MAILBOX, 0), (regs.MAILBOX + regs.MB_STATE, 0x10), (regs.MAILBOX + regs.MB_COMMAND, 9)):
            with self.assertRaisesRegex(RuntimeError, 'does not wait'):
                turn.awake(mock.Mock(read=(good | {a: v}).__getitem__))
        with self.assertRaisesRegex(RuntimeError, 'does not wait'):
            turn.awake(mock.Mock(read={turn.LENT: 0x0f123456}.__getitem__))              # and does not touch the mailbox


if __name__ == '__main__':
    unittest.main()
