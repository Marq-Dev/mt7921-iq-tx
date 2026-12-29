# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Luigi C. (BirriaSDR, src/chips/mt7921_rf.c and mt7921_tune.c)
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The analog chip (MT7972) behind its SPI bridge: single registers, the synthesizer, and what the two radio paths do."""
import time

from . import regs
from .usb import Registers


class Analog(Registers):
    """Its registers come in three banks: '0' and '1' for the two antenna ports, 'top' for what they share."""
    def __init__(self, port):
        super().__init__(port, regs.BRIDGE_READ, regs.BRIDGE_WRITE)

    def _idle(self, busy):
        for _ in range(200):
            if not self.read(regs.BRIDGE) & busy:
                return
        raise RuntimeError('the bridge stays busy')

    def get(self, bank, address):
        number, at, busy = regs.BANKS[bank]
        self._idle(busy)
        kept = self.read(regs.BRIDGE + at) & 0xffff0000
        self.write(regs.BRIDGE + at, kept | number << 13 | 0x1000 | address)
        self.write(regs.BRIDGE + at + 4, 0)
        self._idle(busy)
        return self.read(regs.BRIDGE + at + 8)

    def put(self, bank, address, value):
        number, at, busy = regs.BANKS[bank]
        self._idle(busy)
        kept = self.read(regs.BRIDGE + at) & 0xffff0000
        self.write(regs.BRIDGE + at, kept | number << 13 | address)
        self.write(regs.BRIDGE + at + 4, value)
        self._idle(busy)

    def fix(self, bank, address, clear, set_):
        self.put(bank, address, self.get(bank, address) & ~clear | set_)


def tune(analog, mhz):
    """Set and calibrate the synthesizer that both ports use to transmit. BirriaSDR's mt_set_frequency, step by step."""
    if mhz not in regs.FREQUENCIES:
        raise ValueError(f'{mhz} MHz is not one of the frequencies that were tried')
    get, put, fix, high = analog.get, analog.put, analog.fix, mhz > 5000
    word = 0x80000000 | (((mhz << 20) + 25) // 50 if high else ((mhz * 2 << 20) + 30) // 60)
    count = (mhz * 6 * 1000000 // 1250000 if high else mhz * 8) - 2
    fix('0', 0xc00, 0x0010003c, 0x38 if high else 0x28)
    fix('1', 0x160, 1 << 29, high << 29)
    if not high:
        fix('0', 0xc94, 0xff, 0x14)
    routing = get('0', 0x240) & 0xf0000000
    try:
        fix('0', 0x240, 0, 0xf0000000)
        fix('0', 0x204, 0x00c00000, 3 << 22)
        fix('0', 0x21c, 0x00060000, 3 << 17)
        fix('0', 0x160, 1 << 29, high << 29)
        if high:
            fix('0', 0xc94, 0xff, 0x15)
        put('0', 0xcf8, 0x90)
        put('0', 0xca8, word)
        put('0', 0xcac, count)
        fix('0', 0xcb8, 0x000ffff0, 0x14 * 0x1010)
        try:
            fix('0', 0xd20, 4, 0)
            fix('0', 0xcc4, 0, 1 << 30)
            put('0', 0xce0, 0x42956473)
            fix('0', 0xcc8, 0, 1)
            fix('0', 0xcc4, 0, 1 << 29)
            end = time.monotonic() + .1
            while not get('0', 0xd7c) & 1 << 21:
                if time.monotonic() > end:
                    raise RuntimeError('the synthesizer calibration does not end')
            fix('0', 0xcc4, 1 << 29, 0)
            fix('0', 0xcc4, 1 << 30, 0)
            fix('0', 0xc0c, 7 << 22, (get('0', 0xd78) & 7) << 22)
        finally:
            fix('0', 0xcc4, 3 << 29, 0)
            fix('0', 0xcc8, 1, 0)
            fix('0', 0xd20, 0, 4)
            put('0', 0xce0, 0)
        if get('0', 0xca8) != word & 0x7fffffff:
            raise RuntimeError('the synthesizer did not take the frequency')
    finally:
        fix('0', 0x240, 0xf0000000, routing)
    if get('0', 0xd74) in (0xfffff400, 0x00000400):
        raise RuntimeError('no synthesizer range fits this frequency')
    return {'word': hex(word), 'status': [hex(get('0', a)) for a in (0xd70, 0xd74, 0xd78, 0xd7c)]}


def transmit_gain(analog):
    """The gain index that port 0 has now: 96 after plugging in, 79 after receiving, about 8 dB apart (measured). Read only."""
    return analog.get('0', 0x60c) >> 16 & 0xff


class Paths:
    """What the two radio paths do: standby, receive or send.

    After plugging in they follow the generator by themselves. BirriaSDR's receive set-up forces them (PATH_ASKED, with bit 31 of
    PATH_HOLD) and leaves them like that, and then nothing comes out of the port although every register of the transmit side reads
    as usual. `forced` is the way out without unplugging: forced here too, to standby, to sending during a play, and back."""
    def __init__(self, analog):
        self.analog = analog

    def state(self):
        """For each port: (mode asked for, hold, what the path really does)."""
        return {b: tuple(self.analog.get(b, a) for a in (regs.PATH_ASKED, regs.PATH_HOLD, regs.PATH_STATE)) for b in '10'}

    def free(self):
        """Do both follow the generator by themselves?"""
        return all(hold == 0 and does in (regs.PATH_STANDBY, 0x2301) for _, hold, does in self.state().values())

    def ask(self, mode):
        for bank in '01':
            self.analog.put(bank, regs.PATH_ASKED, mode)

    def hold(self):
        """Both in standby, whatever was asked for before. First the value, then the hold."""
        self.ask(regs.PATH_STANDBY)
        for bank in '01':
            self.analog.put(bank, regs.PATH_HOLD, regs.PATH_HELD)
            for route in regs.PATH_ROUTES:
                self.analog.put(bank, route, 0)
