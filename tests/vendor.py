# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""A pretended adapter that runs the vendor firmware and sends joined frames, and a pretended libusb in front of it. No hardware, no firmware."""
import ctypes
import struct
from types import SimpleNamespace

from mt7921tx import regs
from mt7921tx.frames import descriptor, send
from mt7921tx.usb import _Transfer


class Clock:
    """Runs only when somebody looks at it or waits."""
    now = 0.

    def monotonic(self):
        self.now += 1e-6
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Adapter:
    """Registers that keep what is written, pages of memory for frames, and a transmitter that sends what waits, up to the limit in its register, every
    half millisecond. `bad`: what goes wrong, see `test_frames.py`."""
    def __init__(self, bad=None, clock=None):
        self.bad, self.clock = bad, clock or Clock()
        self.memory = {send.STATION + 4 * w: v for w, v in ((6, 0xffffffff), (5, 0x30000000), (7, 0), (10, 0x4b004b))}
        self.memory.update({send.WAIT: 56 << 16 | 16, send.JOIN_AT_MOST[0]: 64 << 8})
        self.written, self.commands, self.inside, self.out, self.line, self.most = set(), [], [], [], [], 0
        self.next, self.busy, self.sums, self.failed, self.cancelled, self.last = 0., 0., [0, 0], False, set(), [0] * 16
        self.device, self.context, self.lib, self.alive, self.answers, self.closed = 1, 2, SimpleNamespace(), [], [b'\0' * 100], False
        self.lib.libusb_alloc_transfer, self.lib.libusb_submit_transfer = self._alloc, self._submit
        self.lib.libusb_cancel_transfer, self.lib.libusb_handle_events_timeout_completed = self._cancel, self._events

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    # ---- libusb

    def _alloc(self, _):
        self.alive.append(_Transfer())
        return ctypes.addressof(self.alive[-1])

    def _submit(self, at):
        self.line.append(at)
        self.most = max(self.most, len(self.line))
        return 0

    def _cancel(self, at):
        self.cancelled.add(at)
        return 0

    def _end(self, at, status, sent):
        self.line.remove(at)
        t = _Transfer.from_address(at)
        t.status, t.sent = status, sent
        ctypes.CFUNCTYPE(None, ctypes.c_void_p)(t.callback)(at)

    def _events(self, *_):
        self.go()
        for at in [a for a in self.line if a in self.cancelled]:
            self._end(at, 3, 0)
        if not self.line or self.pages() > send.PAGES - 200 or (self.bad == 'deaf' and len(self.out) > 50) or self.clock.now < self.busy:
            self.clock.now += 1e-4
            return 0
        t = _Transfer.from_address(self.line[0])
        self.take(ctypes.string_at(t.buffer, t.size))
        self.busy = self.clock.now + (2e-3 if self.bad == 'slow' and self.out else 1e-4)
        self._end(self.line[0], 0, t.size)
        return 0

    def bulk(self, endpoint, buffer, ms):
        """Not one of libusb's, but as usb.Port has it."""
        if endpoint == regs.OUT_COMMAND:
            self.commands.append(buffer.raw)
            if buffer.raw == descriptor.power_question():        # channel 4, -14.5 dBm for every rate
                self.answers.append(struct.pack('<I', 7 << 27) + bytes(25) + b'\x09' + bytes(10) + b'\x04\0\0\0' + bytes([256 - 29]) * 3 * 162)
        elif endpoint == regs.IN_EVENT and self.answers:         # the first is not the answer
            buffer[:len(self.answers[0])] = self.answers[0]
            return len(self.answers.pop(0))
        elif endpoint == regs.OUT_DATA:
            self.take(buffer.raw)
        else:
            raise TimeoutError
        return len(buffer)

    # ---- the chip

    def pages(self):
        return sum(-(-(len(f) + 64) // 128) for f in self.inside)

    def take(self, data):
        k = 0
        while size := int.from_bytes(data[k:k + 4], 'little'):   # one frame after the other, until the empty word
            self.last = struct.unpack_from('<16I', data, k + 4)
            self.inside.append(data[k + 68:k + 4 + size])
            k += 4 + (size + 3 & ~3)
        assert k == len(data) - 4

    def go(self):
        each = self.memory[send.JOIN_AT_MOST[0]] >> 8 & 0xff
        if self.inside and not self.memory.get(send.SWITCH, 0) & send.OFF and self.bad != 'waits' and self.clock.now > self.next:
            self.out.append(self.inside[:each])
            del self.inside[:each]
            self.sums[len(self.out[-1]) > 1] += 1
            self.next = self.clock.now + 5e-4

    def vector(self):
        """What the radio is told: by the descriptor, or by the station table."""
        w, entry = self.last, lambda word: self.memory.get(send.STATION + 4 * word, 0)
        if w[2] >> 31:
            code, guard, ldpc, width = w[6] >> 16 & 0x3fff, w[6] >> 14 & 3, w[6] >> 11 & 1, w[6] & 3
        else:
            code, ldpc, width = entry(10) & 0x3fff, entry(4) >> 27 & 1, entry(9) >> 21 & 3
            guard = entry(7) >> 24 + 2 * width & 3
        out = [0] * 12
        out[0], out[3] = 1 << 24 | (0x10 if self.bad == 'power' else 0xe3) << 16 | (code >> 6) << 12 | width << 8, guard << 26
        out[8] = ldpc << 7 | (code & 63) ^ (self.bad == 'rate')
        return out

    def word(self, address):
        if address in (send.EMPTY, send.HELD):
            self.go()
            return (0 if self.inside else send.MINE) if address == send.EMPTY else self.pages() << 16
        if send.VECTOR <= address < send.VECTOR + 48:
            return self.vector()[(address - send.VECTOR) // 4]
        if address == send.COUNTED[0]:
            value, self.sums = self.sums[0] | self.sums[1] << 16, [0, 0]
            return value
        return self.memory.get(address, 0)

    def control(self, kind, address, buffer=None):
        words = range(address, address + len(buffer), 4)
        if kind == regs.READ:
            buffer.raw = struct.pack(f'<{len(words)}I', *map(self.word, words))
        elif kind == regs.WRITE:
            if self.bad == 'flaky' and len(self.out) > 60 and address == send.SWITCH and not self.failed:
                self.failed = True
                raise OSError('a request that got lost')
            for a, v in zip(words, struct.unpack(f'<{len(words)}I', buffer.raw)):
                self.memory[a] = v | (1 << 29 if a == send.STATION + 20 else 0)          # the chip keeps this bit itself (measured)
                self.written.add(a)
        else:
            raise AssertionError(kind)
        return len(buffer)
