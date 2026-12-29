# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Send, receive, send with one adapter, without loading anything in between (docs/receive-and-transmit.md).

iqtx has a receive program inside. `iqtx_receive`, which integrations/birriasdr builds, is BirriaSDR's recorder, and it starts that program instead of
one of its own. Only one of two programs on the computer can have the adapter open, so this side lets go of it and takes it back.

What takes long is done beforehand: the signals are ready in memory, the recorders are started and wait, and after receiving only those settings are
written that receiving changes.
"""
import ctypes
import io
import os
from pathlib import Path
import re
import subprocess
import time

import numpy as np

from . import generator, player, regs, samples, stream

LENT = 0x88009004                                    # bits 24 to 27: the shared memory belongs to the capture block
RATE, SETTLE = 40_000_000, 409_600                   # values received per second, and those that are left out while the receiver settles
MOST, ROUNDS = 5., 10                                # seconds of each play and of each reception, plays
# What receiving leaves different, by bank and address: from two complete readings of the analog chip, one right after receiving and one after a play
# that followed. The names of most of them are not known
_BOTH = (0x190, 0x254, 0xbb0, 0xbb4, 0xbbc, 0xbc0, 0xbc4, 0xbc8, 0xbcc, 0xbd0, 0xbd4, 0xbd8, 0xbe0, 0xbec, 0xbf8, 0xfa0)
CHANGED = (*(('1', a) for a in sorted((*_BOTH, 0xbc, 0xe4, 0xc00, 0xc54, 0xc70, 0xc78, 0xcc8))), *(('0', a) for a in sorted((*_BOTH, 0xd64))))
# What a second reception has to set again: the same, and last what the paths do. No clock changes, and the rest is results or belongs to the frequency
AGAIN = (*CHANGED, *((b, a) for a in (0x240, 0x950, regs.PATH_ASKED) for b in '10'))


def awake(chip):
    """After receiving: does iqtx wait for the next command, and is the shared memory its own again? Raises if not."""
    said = {'lent': chip.read(LENT) >> 24 & 15}
    if not said['lent']:                             # else its mailbox can't be read
        said.update(runs=chip.read(regs.MAILBOX) == regs.BOOT_MAGIC, state=chip.read(regs.MAILBOX + regs.MB_STATE),
                    command=chip.read(regs.MAILBOX + regs.MB_COMMAND))
    if said != {'lent': 0, 'runs': True, 'state': 1, 'command': 0}:
        raise RuntimeError(f'the program does not wait for a command: {said}')
    chip.download(True)                              # the receive program has switched off that direction of the USB engine


def without_values(path):
    """The file for iqtx_receive's short way (integrations/birriasdr/attach.c). The first reception puts the values in."""
    Path(path).write_text('0\n' + ''.join(f'{b} {a:#x} 0\n' for b, a in AGAIN))
    return Path(path)


class Receiver:
    """iqtx_receive for so many seconds. It starts now and waits for go()."""
    def __init__(self, program, out, seconds, mhz, fixed=None, keep=None):
        self.out, self.seconds, self.values = Path(out), seconds, int(seconds * RATE) // 2048 * 2048
        command = [program, '--frequency', mhz * 1_000_000, '--rate', RATE, '--chain', 0, '--discard', SETTLE,
                   *(['--gain', *fixed] if fixed else []), out, self.values]
        self.child = subprocess.Popen(list(map(str, command)), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      env={**os.environ, **({'MT7921TX_KEEP': str(keep)} if keep else {})})
        if self.child.stdout.readline() != 'ready\n':
            self.end()
            raise RuntimeError(f'{program} did not start')

    def go(self):
        said = ''.join(self.child.communicate('\n', timeout=self.seconds + 20))
        size = self.out.stat().st_size // 4 if self.out.exists() else 0
        if self.child.returncode or size != self.values:
            raise RuntimeError(f'received {size} of {self.values} values: {said[-500:]}')
        return {'file': str(self.out), 'values': self.values, 'took_ms': {k.strip(): float(v) for k, v in re.findall(r'^([a-z ]+) ([0-9.]+) ms$', said, re.M)},
                'gain': re.findall(r'^gain ([a-z]+: .*)$', said, re.M)}

    def end(self):
        """If it still waits: without a line it ends, and has opened nothing."""
        if self.child.poll() is None:
            self.child.stdin.close()
            try:
                self.child.wait(5)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        for f in (self.child.stdin, self.child.stdout, self.child.stderr):
            f.close()


def ready(data, kind, rate, seconds, mhz, image, shift=0., offset=generator.NULL, level=0., warm=1.):
    """One play, made completely beforehand: a stream.Source that never has to wait, and what goes with it."""
    period = player.USUAL
    new, exact = regs.TICKS / period, stream.is_timed(image, period)
    late, switches = stream.timing() if exact else (None, None)
    laps = int(seconds * new / regs.LAP) + 2
    convert = stream.Converter(rate, period, shift, mhz, 0., offset, level, warm, late)
    data = data[:int((laps - 1) * regs.LAP / new * rate) * 2 * np.dtype(samples.KINDS[kind]).itemsize]     # so that all of it fits
    store = stream.Store(laps + 1)
    stream.fill(store, io.BytesIO(data).read, kind, convert, None, stream.Switches(switches, period) if exact else None)
    store.put(stream.OVER, 1)
    return stream.Source(store, convert.silent, seconds, new), stream.Behind(warm) if exact else None


def run(session, data, kind, rate, program, folder, rounds=3, send=1., listen=1., listen_mhz=2424, power=None, shift=0., level=0., fixed=None, short=True):
    """So many plays of the same samples, with a reception after each but the last. `power` as in player.play: None keeps the generator off.

    short: the second reception and those after it only set what sending has changed. fixed: the receive gain (LNA, filter, digital). Without it the chip
    chooses. Returns the notes of every play and reception, and when each step was over, in seconds."""
    if not 1 <= rounds <= ROUNDS or not .1 <= send <= MOST or not .1 <= listen <= MOST:
        raise ValueError(f'1 to {ROUNDS} plays, and 0.1 to {MOST} s for each and for listening')
    folder, plays, receivers, zero = Path(folder), [], [], time.monotonic()
    result = {'plays': [], 'received': [], 'steps': []}

    def over(what):
        result['steps'].append((round(time.monotonic() - zero, 4), what))
    # One session of libusb stays open the whole time. Ended and begun again within a program, it once did not start (macOS)
    lib, kept = session.port.lib, ctypes.c_void_p()
    if lib.libusb_init(ctypes.byref(kept)):
        raise OSError('libusb did not start')
    try:
        folder.mkdir(parents=True, exist_ok=True)
        session.practise()
        session.remember()
        # After receiving the transmit gain is 79, and there the generator's own null was right with the lab's version of this
        nulls = [session.null(power or 0)] + [generator.NULL] * (rounds - 1)
        plays = [ready(data, kind, rate, send, session.mhz, session.image, shift, null, level) for null in nulls]
        keep = without_values(folder / 'receive_again.txt') if short else None
        receivers = [Receiver(program, folder / f'received{n + 1}.cs16', listen, listen_mhz, fixed, keep) for n in range(rounds - 1)]
        for n, (source, lag) in enumerate(plays):
            if n:
                session.take_back()
                over('adapter open and tuned')
            got = session.play(source, power=power, lag=lag, spread=bool(lag))
            over('play over')
            result['plays'].append({**got, 'transmit_gain': session.gain(), 'source': source.report()})
            if got['fault']:
                raise RuntimeError(got['fault'])
            if n < rounds - 1:
                session.lend()
                over('adapter free')
                result['received'].append(receivers[n].go())
                over('received')
    finally:
        for r in receivers:
            r.end()
        for source, _ in plays:
            store, source.store, source.bytes = source.store, None, None
            store.close()
        lib.libusb_exit(kept)
    return result
