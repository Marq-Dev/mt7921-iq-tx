# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""An adapter that isn't there: takes the USB requests, keeps a list of them, and answers like the boot ROM and the program.

It knows registers as plain memory and the few that behave in another way. It has no radio: what would have been sent is in `sent`. Time is made up,
too: every request takes 100 us. So the tests are quick, and a busy computer changes nothing."""
from contextlib import ExitStack
import errno
import struct
import time
import unittest
from unittest import mock

import numpy as np

from mt7921tx import analog, boot, chip, engine, player, regs, session, settings, turnaround, usb

MAIL = regs.MAILBOX
# The clocks as the vendor firmware leaves them, and after plugging in (measured)
CLOCKS = {0x70000100: 0x30000, 0x70000108: 0x1808130, 0x70000148: 0x3fc0ac9, 0x70003000: 0x6000a, 0x70003014: 0x8000, 0x70004100: 0x18000,
          0x70004110: 0xfffe7ff7, 0x70005000: 0x8808, 0x70005008: 0x400, 0x7000500c: 0x4006}
FRESH = {**dict.fromkeys(CLOCKS, 0), 0x70000100: 0x30060, 0x70000108: 0x808110, 0x70000148: 0x3fc0ac8, 0x70003000: 0x60002, 0x70004100: 0x18000,
         0x70004110: 0xfffe7fff}


class TestCase(unittest.TestCase):
    """With `enterContext`, which Python 3.10 does not have yet."""
    def enterContext(self, manager):
        value = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        return value


class Clock:
    """In place of the module `time`."""
    def __init__(self):
        self.now = 100.

    def monotonic(self):
        self.now += 1e-6
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def clock_gettime(self, _):
        return self.monotonic()


class Real:
    """In place of realtime.scheduler(). With `slow` the made-up time really passes, for tests in which another process has to keep up."""
    def __init__(self, clock, slow=False):
        self.clock = clock.monotonic
        self._clock, self.slow = clock, slow

    def start(self):
        return True

    def stop(self):
        """Nothing to give back."""

    def wait(self, clock, at):
        if self.slow:
            time.sleep(max(0., at - self._clock.now))
        self._clock.now = max(self._clock.now, at)


def during(clock):
    """While this is open, the package has the time from `clock`."""
    stack = ExitStack()
    for module in (analog, boot, chip, engine, player, session, settings, turnaround, usb):
        if hasattr(module, 'time'):
            stack.enter_context(mock.patch.object(module, 'time', clock))
    return stack


class Laps:
    """In place of usb.Pieces."""
    def __init__(self, port):
        self.port, self.steps = port, None

    def send(self, data, when=None, clock=None):
        if when:
            assert 0 < when[0] - clock() < .01, 'times by another clock'
        self.port.note('lap', len(data), bytes(data[:8]), when and len(when))
        self.port.lap(data)

    def slowest(self):
        return []


class Port:
    """interface, identity, control(), bulk(), pieces(), again() and close() as in usb.Port."""
    interface = 0
    lib = mock.Mock(libusb_init=lambda _: 0)

    def __init__(self, clock=None, clocks_set=True, patched=False, forced=False):
        self.clock, self.requests, self.answers = clock or Clock(), [], []
        self.identity = {'where': '1-1', 'interfaces': 1, 'measured_layout': True}
        self.memory = dict(CLOCKS if clocks_set else FRESH)
        self.memory.update({regs.CHIP_ID: 0x7961, 0x7001000c: 0xce4390, 0x70011094: 4, regs.BUS_CLOCK: 0x2ba09f29, regs.DMA_CONFIG: 0x10200205,
                            regs.TX_ARM: 0x01010101, regs.TX_ARM2: 0x01010101})
        self.usb = {0x74000a20: 1 << 22}
        # The analog chip: every register its own number, except for those that somebody asks something of
        path = (regs.PATH_STANDBY, regs.PATH_HELD, 0x3fbcb) if forced else (0, 0, regs.PATH_STANDBY)
        self.analog = {(n, a): n << 28 | a for n in (0, 1, 5) for a in range(0, 0x1000, 4)}
        for n in (0, 1):
            for address, value in zip((regs.PATH_ASKED, regs.PATH_HOLD, regs.PATH_STATE), path):
                self.analog[n, address] = value
        self.analog[0, 0xd7c], self.analog[0, 0x60c], self.analog[5, 0x02c] = 1 << 21, 96 << 16, settings.VERSION
        self.bridge, self.running, self.patched, self.booted, self.closed = {}, False, patched, 0, False
        self.playing, self.got, self.sent = None, b'', []

    def note(self, *what):
        self.requests.append(what)
        self.clock.now += 1e-4

    # ---- what usb.Port does

    def control(self, kind, address, buffer=None):
        data = bytes(buffer.raw) if buffer else b''
        self.note(kind, address, len(data) if kind[0] & 0x80 else data)
        if kind == regs.POWER_ON:
            self.memory[regs.READY] = 1
            return 0
        words = range(address, address + len(data), 4)
        read, write = {regs.READ: (self.read, None), regs.WRITE: (None, self.write), regs.USB_READ: (lambda a: self.usb.get(a, 0), None),
                       regs.USB_WRITE: (None, self.usb.__setitem__), regs.BRIDGE_READ: (self.bridge_read, None),
                       regs.BRIDGE_WRITE: (None, self.bridge_write)}[kind]
        if read:
            buffer[:] = struct.pack(f'<{len(words)}I', *map(read, words))
        else:
            for a, v in zip(words, struct.unpack(f'<{len(words)}I', data)):
                write(a, v)
        return len(data)

    def bulk(self, endpoint, buffer, ms):
        data = bytes(buffer.raw) if endpoint != regs.IN_EVENT else b''
        if endpoint == regs.OUT_COMMAND:
            self.note('command', data[40], data[68:])
            self.command(data[40], data[43], data[68:])
        elif endpoint == regs.OUT_DATA:
            self.note('data', len(data), data[:8])
            self.got += data[4:-4]
        else:
            if not self.answers:
                self.clock.now += ms / 1e3
                raise OSError(errno.ETIMEDOUT, 'nothing')
            answer = self.answers.pop(0)
            buffer[:len(answer)] = answer
            return len(answer)
        return len(data)

    def pieces(self):
        return Laps(self)

    def is_open(self):
        return not self.closed

    def again(self):
        assert self.closed
        self.closed = False
        return self

    def close(self, attach=True):
        self.note('close', attach)
        self.closed = True

    # ---- the boot ROM

    def command(self, number, sequence, payload):
        def answer(status):
            said = bytearray(40)
            struct.pack_into('<I', said, 0, 7 << 27 | 40)
            said[29], said[32] = sequence, status
            self.answers.append(bytes(said))
        if number == 0x10:
            answer((1 if self.patched else 2) if payload[0] else 3)
        elif number == 1:
            self.got, self.size = b'', struct.unpack_from('<II', payload)[1]
            answer(0)
        elif number == 2:
            image, nonce = self.got[:self.size], self.memory[MAIL + regs.MB_NONCE]
            assert len(image) == self.size and not boot.checksum(image)
            self.running, self.booted = True, self.booted + 1
            self.memory.update({MAIL: regs.BOOT_MAGIC, MAIL + regs.MB_RESPONSE: nonce ^ regs.RESPONSE_XOR, MAIL + regs.MB_STATE: 1, MAIL + regs.MB_DONE: 0})

    # ---- registers, and the program behind the mailbox

    def read(self, a):
        if a == regs.AGENT_STATE:
            return regs.AGENT_DONE
        if a == regs.AGENT_STATE + 12:
            return 0
        if a == regs.TIMER:
            return int(self.clock.now * 1e6) & 0xffffffff
        if a in (regs.COPY + regs.START, regs.FETCHER + regs.START):
            return 0
        if self.playing and self.clock.now >= self.playing:
            self.finish()
        return self.memory.get(a, 0)

    def write(self, a, v):
        self.memory[a] = v
        if a == regs.AGENT_ADDRESS:
            self.got = b''
        if a == MAIL + regs.MB_COMMAND and self.running:
            self.memory[a] = 0                       # the program takes it
            self.do(v)

    def ops(self):
        a = MAIL + regs.MB_OPS
        while address := self.memory.get(a, 0):
            clear, set_ = self.memory.get(a + 4, 0), self.memory.get(a + 8, 0)
            before = self.memory.get(address, 0)
            if clear or set_:
                self.memory[address] = before & ~clear & 0xffffffff | set_
            self.memory[a + 16], self.memory[a + 12] = before, self.memory.get(address, 0)
            a += 20

    def do(self, command):
        box = self.memory
        self.commands = getattr(self, 'commands', []) + [command]
        if command == regs.CMD_REGISTERS:
            self.ops()
        elif command == regs.CMD_ARM:
            box[regs.TX_ARM] = regs.TX_ARM_ON
            box[MAIL + regs.MB_ARM_CYCLE] = box[MAIL + regs.MB_PLACE] + box[MAIL + regs.MB_ARM_OFFSET] - 2
            box[MAIL + regs.MB_ARM_LATE] = 0
        elif command in (regs.CMD_PLAY_IQ, regs.CMD_PLAY_TONES):
            self.count, self.began, self.words = box[MAIL + regs.MB_COUNT], self.clock.now, [self.got]
            self.on = bool(box.get(regs.TONE_CTL, 0) & 1 << 30 and box.get(regs.TONE_PATH, 0) & 1)
            self.until()
            return
        box[MAIL + regs.MB_DONE] += 1

    def until(self):
        """When it will be over, as far as is known now. A play without an end runs until nothing comes any more."""
        count = sum(map(len, self.words)) // 4 if self.count == player.ENDLESS else self.count
        self.playing = self.began + count * self.memory[MAIL + regs.MB_PERIOD] / regs.TICKS

    def lap(self, data):
        self.words.append(bytes(data))
        self.until()

    def finish(self):
        """The end of a play, all of it on time."""
        box, self.playing, endless = self.memory, None, self.count == player.ENDLESS
        words = np.frombuffer(b''.join(self.words), '<u4')
        words = words if endless else words[:self.count]
        assert endless or len(words) == self.count, 'not all of it came'
        marks = words & box[MAIL + regs.MB_MARK] != 0
        assert (marks == (np.arange(len(words)) // regs.LAP % 2 == 1)).all(), 'a wrong mark'
        self.sent.append((self.on, words))
        self.ops()
        box[MAIL + regs.MB_FIRST] = 8 * 1000 + box[MAIL + regs.MB_PLACE] - 1
        total = int((words & np.uint32(~box[MAIL + regs.MB_MARK] & 0xffffffff)).sum(dtype=np.uint64)) & 0xffffffff
        for name, value in (('MB_PLAYED', len(words)), ('MB_ELAPSED_US', round(len(words) * box[MAIL + regs.MB_PERIOD] / regs.TICKS * 1e6)),
                            ('MB_END', 4 if endless else 1), ('MB_LATE', 0), ('MB_WORST', 0), ('MB_SUM', total), ('MB_AGENT_BUSY', 0)):
            box[MAIL + getattr(regs, name)] = value
        box[MAIL + regs.MB_DONE] += 1

    # ---- the analog chip behind its bridge

    def bridge_read(self, a):
        return self.bridge.get(a, 0) if a != regs.BRIDGE else 0

    def bridge_write(self, a, v):
        self.bridge[a] = v
        for _, at, _ in regs.BANKS.values():
            if a == regs.BRIDGE + at + 4:
                command = self.bridge[regs.BRIDGE + at]
                bank, address = command >> 13 & 7, command & 0xfff
                if command & 0x1000:
                    self.bridge[regs.BRIDGE + at + 8] = self.analog[bank, address]
                else:
                    self.analog[bank, address] = v & 0x7fffffff if (bank, address) == (0, 0xca8) else v
