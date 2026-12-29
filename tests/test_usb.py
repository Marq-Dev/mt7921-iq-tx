# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The USB side with a pretended libusb. Nothing here opens a device."""
import ctypes
import errno
import struct
import unittest
from unittest import mock

import numpy as np

from mt7921tx import regs, usb

OURS, OTHER = usb.IDS, (0x1d50, 0x6089)


def described(before=0, endpoints=(0x84, 0x85, 8, 4, 5, 6, 7, 9, 0x86)):
    """A USB configuration descriptor with `before` Bluetooth interfaces ahead of the Wi-Fi one."""
    raw = b''
    for n in range(before):
        raw += bytes((9, 4, n, 0, 1, 0xe0, 1, 1, 0)) + bytes((7, 5, 0x81 + n, 3, 16, 0, 1)) + bytes((6, 48, 0, 0, 0, 0))
    raw += bytes((9, 4, before, 0, len(endpoints), 0xff, 0xff, 0xff, 0))
    raw += b''.join(bytes((7, 5, e, 2, 0, 4, 0)) + bytes((6, 48, 0, 0, 0, 0)) for e in endpoints)
    return struct.pack('<BBHBBBBB', 9, 2, 9 + len(raw), before + 1, 1, 0, 0x80, 100) + raw


def on(linux):
    return mock.patch.object(usb, 'LINUX', linux)


class Lib:
    """What the adapter would get. `fail` = (which transfer, status). `there`: the USB ids of what is plugged in."""
    def __init__(self, fail=None, refuse=None, silent=False, there=(OTHER, OURS), config=None, driver=0):
        self.there, self.config, self.claimed, self.closed, self.driver, self.attach = there, config or described(), None, 0, driver, []
        self.table = (ctypes.c_void_p * (len(there) + 1))(*range(1, len(there) + 1))
        self.got, self.queue, self.kept = [], [], []
        self.fail, self.refuse, self.silent = fail, refuse, silent

    def __getattr__(self, name):
        if name.removeprefix('libusb_') in ('init', 'exit', 'free_device_list'):
            return lambda *a: 0
        raise AttributeError(name)

    def libusb_get_device_list(self, context, out):
        out._obj.value = ctypes.addressof(self.table)
        return len(self.there)

    def libusb_get_device_descriptor(self, device, out):
        ctypes.memmove(out, struct.pack('<BBHBBBBHHHBBBB', 18, 1, 0x320, 0, 0, 0, 9, *self.there[device - 1], 0x100, 1, 2, 3, 1), 18)
        return 0

    def libusb_get_bus_number(self, device):
        return 2

    def libusb_get_port_numbers(self, device, out, most):
        out[0], out[1] = 1, device
        return 2

    def libusb_open(self, device, out):
        out._obj.value = 77
        return 0

    def libusb_close(self, device):
        self.closed += 1

    def libusb_set_auto_detach_kernel_driver(self, device, on):
        self.attach.append(on)
        return 0

    def libusb_kernel_driver_active(self, device, number):
        return self.driver

    def libusb_release_interface(self, device, number):
        self.claimed = None

    def libusb_claim_interface(self, device, number):
        self.claimed = number
        return 0

    def libusb_control_transfer(self, device, kind, request, value, index, at, size, ms):
        if (kind, request, value) == (0x80, 6, 0x0200):
            ctypes.memmove(at, self.config, len(self.config))
            return len(self.config)
        if kind & 0x80:
            ctypes.memmove(at, struct.pack('<I', value << 16 | index) * (size // 4), size)
        else:
            self.got.append((kind, request, value << 16 | index, ctypes.string_at(at, size)))
        return size

    def libusb_bulk_transfer(self, device, endpoint, at, size, sent, ms):
        if endpoint & 0x80:
            return usb.TIMED_OUT
        self.got.append((endpoint, ctypes.string_at(at, size)))
        sent._obj.value = size
        return 0

    def libusb_alloc_transfer(self, packets):
        self.kept.append(usb._Transfer())
        return ctypes.addressof(self.kept[-1])

    def libusb_submit_transfer(self, at):
        if self.refuse == len(self.queue):
            return -1
        self.queue.append(at)
        return 0

    def libusb_handle_events_timeout_completed(self, context, limit, done):
        if self.silent:
            return 0
        for n, at in enumerate(self.queue):
            t = usb._Transfer.from_address(at)
            self.got.append((t.endpoint, ctypes.string_at(t.buffer, t.size)))
            t.status = self.fail[1] if self.fail and self.fail[0] == n else 0
            t.sent = 0 if t.status else t.size
            ctypes.CFUNCTYPE(None, ctypes.c_void_p)(t.callback)(at)
        self.queue.clear()
        return 0


class Finding(unittest.TestCase):
    def test_among_other_devices(self):
        port = usb.Port(lib := Lib())
        self.assertEqual((lib.claimed, port.identity), (0, {'where': '2-1.2', 'version': '0100', 'interface': 0, 'interfaces': 1, 'measured_layout': True}))
        port.close()
        self.assertEqual((lib.claimed, lib.closed, port.is_open()), (None, 1, False))
        port.close()
        self.assertEqual(lib.closed, 1)

    def test_behind_bluetooth(self):
        port = usb.Port(lib := Lib(config=described(3)))
        self.assertEqual((lib.claimed, port.identity['interfaces'], port.identity['measured_layout']), (3, 4, False))

    def test_none_several_or_an_unknown_one(self):
        for how, words in (({'there': (OTHER,)}, 'no adapter'), ({'there': (OURS, OURS)}, 'several'),
                           ({'config': described(3, (0x84, 8, 4))}, 'no Wi-Fi interface')):
            with self.assertRaisesRegex(OSError, words):
                usb.Port(lib := Lib(**how))
            self.assertEqual((lib.claimed, lib.got), (None, []))
        self.assertEqual(usb.Port(Lib(there=(OURS, OTHER, OURS)), where='2-1.3').identity['where'], '2-1.3')
        self.assertEqual([a['where'] for a in usb.adapters(Lib(there=(OURS, OTHER, OURS)))], ['2-1.1', '2-1.3'])

    def test_the_kernel_driver(self):
        """The Wi-Fi frame route needs the vendor firmware, which goes down with the driver. And it is not given back while the adapter is lent."""
        with on(linux=True), self.assertRaisesRegex(OSError, 'vendor firmware'):
            usb.Port(lib := Lib(driver=1), detach=False)
        self.assertEqual((lib.claimed, lib.closed), (None, 1))
        with on(linux=True):
            port = usb.Port(lib := Lib(driver=1))
            port.close(attach=False)
            self.assertEqual(lib.attach, [1, 0])
            self.assertTrue(port.again().is_open())

    def test_no_kernel_driver_on_macos(self):
        """There libusb would take the whole device instead, and that needs more rights."""
        with on(linux=False):
            for detach in (True, False):
                usb.Port(lib := Lib(driver=1), detach=detach).close(attach=False)
                self.assertEqual((lib.attach, lib.closed), ([], 1))


class Requests(unittest.TestCase):
    def test_registers(self):
        r = usb.Registers(usb.Port(lib := Lib()))
        self.assertEqual(r.read(0x820e3000), 0x820e3000)
        self.assertEqual(len(r.read_block(0x407fc0, 40)), 40)
        r.write_block(0x407d00, range(200))
        self.assertEqual([(a, len(d)) for *_, a, d in lib.got], [(0x407d00, 512), (0x407f00, 288)])
        for wrong in (lambda: r.read(2), lambda: r.read_block(0x40fff0, 0) or r._request(regs.READ, 0x40fffc, bytes(8), 64)):
            with self.assertRaises(ValueError):
                wrong()

    def test_nothing_to_read(self):
        with self.assertRaises(OSError) as e:
            usb.Port(Lib()).bulk(regs.IN_EVENT, ctypes.create_string_buffer(64), 1)
        self.assertEqual(e.exception.errno, errno.ETIMEDOUT)


class Laps(unittest.TestCase):
    """The way of a whole lap: all of its transfers are handed over at once."""
    DATA = np.random.default_rng(1).integers(0, 256, 4 * regs.LAP, np.uint8).tobytes()

    def test_all_of_it_in_order(self):
        for when in (None, [0.] * 20):
            pieces = usb.Port(lib := Lib()).pieces()
            pieces.steps = usb.Notes(4, 4)
            pieces.send(self.DATA, when)
            self.assertEqual({e for e, _ in lib.got}, {regs.OUT_DATA})
            for _, d in lib.got:
                self.assertEqual((struct.unpack_from('<I', d)[0], d[-4:]), (len(d) - 8, bytes(4)))
            self.assertEqual(b''.join(d[4:-4] for _, d in lib.got), self.DATA)
            self.assertEqual(len(lib.got), 20 if when else -(-len(self.DATA) // usb.PIECE))
            count = len(lib.kept)
            pieces.send(self.DATA, when)                  # the same memory again
            self.assertEqual(len(lib.kept), count)

    def test_pieces_at_their_times(self):
        """By the clock that the times are from. On Linux the player's is another one than time.monotonic()."""
        now, sent = [5.], []

        def clock():
            now[0] += 1e-5
            return now[0]
        when, port = [5.001 + 1e-3 * k for k in range(20)], usb.Port(lib := Lib())
        submit = lib.libusb_submit_transfer
        lib.libusb_submit_transfer = lambda at: sent.append(now[0]) or submit(at)
        port.pieces().send(self.DATA, when, clock)
        self.assertTrue(all(0 <= b - a < 2e-5 for a, b in zip(when, sent, strict=True)), sent)

    def test_failures(self):
        for how, words in (({'fail': (2, 1)}, 'status 1'), ({'refuse': 3}, 'not accepted')):
            with self.assertRaisesRegex(OSError, words):
                usb.Port(Lib(**how)).pieces().send(self.DATA)
        now = iter(np.arange(0, 1e4, .5))
        pieces = usb.Port(Lib(silent=True)).pieces()
        with mock.patch.object(usb.time, 'monotonic', lambda: float(next(now))), self.assertRaisesRegex(OSError, 'did not end'):
            pieces.send(self.DATA)
        self.assertEqual((len(pieces.stuck), pieces.slots), (1, []))     # libusb may still use that memory


if __name__ == '__main__':
    unittest.main()
