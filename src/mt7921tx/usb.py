# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The adapter's Wi-Fi interface through libusb, by ctypes, on Linux and macOS."""
import ctypes
import ctypes.util
import errno
import mmap
import os
import struct
import sys
import time

import numpy as np

from . import regs
from .realtime import Notes, lock_memory

IDS = 0x0e8d, 0x7961                                 # MediaTek MT7921AU and MT7921AUN
WIFI = {4, 5, 6, 7, 8, 9, 0x84, 0x85, 0x86}          # endpoints of the Wi-Fi interface
MEASURED = 0, 1                                      # the layout of the adapter that was measured: Wi-Fi is interface 0 of 1
PIECE = 12288                                        # bytes of data in one bulk transfer
TIMED_OUT = -7                                       # LIBUSB_ERROR_TIMEOUT
LINUX = sys.platform.startswith('linux')             # its kernel driver may hold the adapter. macOS has no driver for it
PLACES = '/opt/homebrew/lib/libusb-1.0.dylib', '/usr/local/lib/libusb-1.0.dylib', '/opt/local/lib/libusb-1.0.dylib', 'libusb-1.0.so.0'


def library(path=None):
    """libusb 1.0: from `path`, the environment variable LIBUSB, or where it usually is."""
    p, i = ctypes.c_void_p, ctypes.c_int
    for name in filter(None, (path or os.environ.get('LIBUSB') or ctypes.util.find_library('usb-1.0'), *PLACES)):
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    else:
        raise OSError('libusb 1.0 is not installed (Debian and Ubuntu: libusb-1.0-0, Homebrew: libusb). LIBUSB can name the file')
    for name, result, *arguments in (
            ('init', i, p), ('exit', None, p),
            ('get_device_list', ctypes.c_ssize_t, p, p), ('free_device_list', None, p, i),
            ('get_device_descriptor', i, p, p), ('get_bus_number', ctypes.c_uint8, p), ('get_port_numbers', i, p, p, i),
            ('open', i, p, p), ('close', None, p), ('set_auto_detach_kernel_driver', i, p, i),
            ('claim_interface', i, p, i), ('release_interface', i, p, i),
            ('control_transfer', i, p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint16, p, ctypes.c_uint16, ctypes.c_uint),
            ('bulk_transfer', i, p, ctypes.c_ubyte, p, i, p, ctypes.c_uint),
            ('kernel_driver_active', i, p, i),
            ('alloc_transfer', p, i), ('free_transfer', None, p), ('submit_transfer', i, p), ('cancel_transfer', i, p),
            ('handle_events_timeout_completed', i, p, p, p)):
        f = getattr(lib, 'libusb_' + name)
        f.restype, f.argtypes = result, arguments
    return lib


def wifi_interface(raw):
    """From a USB configuration descriptor: the number of the Wi-Fi interface, and how many interfaces there are.

    It is found by its endpoints. On adapters with Bluetooth other interfaces come first."""
    found, everything, i = {}, set(), 0
    now = set()
    while i + 2 <= len(raw) and raw[i] >= 2:
        if raw[i + 1] == 4:
            now = found.setdefault(raw[i + 2], set()) if raw[i + 5] == 0xff else set()
            everything.add(raw[i + 2])
        elif raw[i + 1] == 5:
            now.add(raw[i + 2])
        i += raw[i]
    right = [n for n, endpoints in found.items() if endpoints == WIFI]
    if len(right) != 1:
        raise OSError(f'no Wi-Fi interface with the endpoints of an MT7921AU: {found}')
    return right[0], len(everything)


def _found(lib, listed, count):
    """(device, what is known without opening it) for every adapter in libusb's list."""
    about, ports, out = (ctypes.c_uint8 * 18)(), (ctypes.c_uint8 * 7)(), []
    for device in (ctypes.c_void_p * count).from_address(listed.value) if count else ():
        if not lib.libusb_get_device_descriptor(device, about) and struct.unpack_from('<HH', about, 8) == IDS:
            n = max(0, lib.libusb_get_port_numbers(device, ports, 7))
            place = f"{lib.libusb_get_bus_number(device)}-{'.'.join(map(str, ports[:n]))}"
            out.append((device, {'where': place, 'version': f"{struct.unpack_from('<H', about, 12)[0]:04x}"}))
    return out


def adapters(lib=None):
    """Which ones are plugged in, and where. Opens nothing."""
    lib, context, listed = lib or library(), ctypes.c_void_p(), ctypes.c_void_p()
    if lib.libusb_init(ctypes.byref(context)):
        raise OSError('libusb did not start')
    try:
        count = lib.libusb_get_device_list(context, ctypes.byref(listed))
        if count < 0:
            raise OSError(f'libusb error {count}')
        try:
            return [about for _, about in _found(lib, listed, count)]
        finally:
            lib.libusb_free_device_list(listed, 1)
    finally:
        lib.libusb_exit(context)


class Port:
    """The Wi-Fi interface of one adapter. `where`: its place, such as '2-1.4', if several are plugged in.

    On Linux the kernel driver is detached while it is open, and attached again afterwards. `detach`: False if that must not happen, because
    the driver takes the vendor firmware down when it lets go."""
    def __init__(self, lib=None, where=None, detach=True):
        self.lib, self.context, self.device, self.identity = lib or library(), ctypes.c_void_p(), None, {}
        self.detach, self.where = detach, where
        if self.lib.libusb_init(ctypes.byref(self.context)):
            raise OSError('libusb did not start')
        try:
            self._open(where)
        except BaseException:
            if self.device:
                self.lib.libusb_close(self.device)
                self.device = None
            self.lib.libusb_exit(self.context)
            raise

    def _open(self, where):
        lib, listed, handle = self.lib, ctypes.c_void_p(), ctypes.c_void_p()
        count = lib.libusb_get_device_list(self.context, ctypes.byref(listed))
        if count < 0:
            raise OSError(f'libusb error {count}')
        try:
            found = _found(lib, listed, count)
            if where:
                found = [f for f in found if f[1]['where'] == where]
            if len(found) != 1:
                raise OSError('no adapter with 0e8d:7961 found' if not found else
                              f"several adapters found, please name one: {', '.join(i['where'] for _, i in found)}")
            (device, self.identity), = found
            if code := lib.libusb_open(device, ctypes.byref(handle)):
                raise OSError(f'the adapter cannot be opened, libusb error {code}. On Linux see docs/setup.md for the udev rule')
        finally:
            lib.libusb_free_device_list(listed, 1)
        self.device, raw = handle.value, ctypes.create_string_buffer(1024)
        got = lib.libusb_control_transfer(self.device, 0x80, 6, 0x0200, 0, ctypes.addressof(raw), len(raw), 500)
        if got < 9 or got != struct.unpack_from('<H', raw, 2)[0]:
            raise OSError(f'no USB description of the adapter: {got}')
        self.interface, interfaces = wifi_interface(raw.raw[:got])
        self.identity.update(interface=self.interface, interfaces=interfaces, measured_layout=(self.interface, interfaces) == MEASURED)
        if LINUX and self.detach:
            lib.libusb_set_auto_detach_kernel_driver(self.device, 1)
        elif LINUX and lib.libusb_kernel_driver_active(self.device, self.interface) == 1:
            raise OSError('the kernel driver holds the adapter, and would take the vendor firmware down with it. See docs/wifi-frames.md')
        if code := lib.libusb_claim_interface(self.device, self.interface):
            raise OSError(f'something else uses the adapter, libusb error {code}')

    def is_open(self):
        return bool(self.device)

    def again(self):
        """The same adapter, opened once more."""
        return Port(self.lib, self.where, self.detach)

    def close(self, attach=True):
        """attach: on Linux, give the adapter back to the kernel driver, if that is loaded. It then loads the vendor firmware again."""
        if self.device:
            if LINUX and not attach:
                self.lib.libusb_set_auto_detach_kernel_driver(self.device, 0)
            self.lib.libusb_release_interface(self.device, self.interface)
            self.lib.libusb_close(self.device)
            self.device = None
            self.lib.libusb_exit(self.context)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @staticmethod
    def _checked(got):
        if got < 0:
            raise OSError(errno.ETIMEDOUT if got == TIMED_OUT else errno.EIO, f'libusb error {got}')
        return got

    def control(self, kind, address, buffer=None):
        """One vendor request, with the address split over its two fields. `buffer` is sent or filled. Returns the bytes moved."""
        size, at = (len(buffer), ctypes.addressof(buffer)) if buffer else (0, 0)
        return self._checked(self.lib.libusb_control_transfer(self.device, *kind, address >> 16, address & 0xffff, at, size, regs.TIMEOUT_MS))

    def bulk(self, endpoint, buffer, ms):
        """One bulk transfer. Returns the bytes moved."""
        moved = ctypes.c_int()
        code = self.lib.libusb_bulk_transfer(self.device, endpoint, ctypes.addressof(buffer), len(buffer), ctypes.byref(moved), ms)
        return self._checked(code or moved.value)

    def pieces(self):
        return Pieces(self)


class Registers:
    """32-bit words over vendor requests. Several neighbours go in one request."""
    def __init__(self, port, read=regs.READ, write=regs.WRITE):
        self.port, self.kinds = port, (read, write)

    def _request(self, kind, address, data, most):
        if address % 4 or len(data) % 4 or not 0 < len(data) <= most or address % 0x10000 + len(data) > 0x10000:
            raise ValueError('unsupported transfer')
        buffer = ctypes.create_string_buffer(bytes(data), len(data))
        if self.port.control(kind, address, buffer) != len(data):
            raise OSError(f'short transfer at {address:#x}')
        return buffer.raw

    def read_block(self, address, count):
        out = []
        while len(out) < count:
            at = address + 4 * len(out)
            size = min(4 * (count - len(out)), regs.READ_BLOCK, 0x10000 - at % 0x10000)
            out += struct.unpack(f'<{size // 4}I', self._request(self.kinds[0], at, bytes(size), regs.READ_BLOCK))
        return out

    def write_block(self, address, words):
        for i in range(0, len(words), regs.WRITE_BLOCK // 4):
            part = words[i:i + regs.WRITE_BLOCK // 4]
            self._request(self.kinds[1], address + 4 * i, struct.pack(f'<{len(part)}I', *part), regs.WRITE_BLOCK)

    def read(self, address):
        return self.read_block(address, 1)[0]

    def write(self, address, value):
        self.write_block(address, [value])

    def update(self, address, clear, set_):
        self.write(address, self.read(address) & ~clear | set_)

    def until(self, address, mask, value, seconds):
        """Wait for these bits. Raises if they don't come."""
        end = time.monotonic() + seconds
        while (got := self.read(address)) & mask != value:
            if time.monotonic() > end:
                raise RuntimeError(f'{address:#x} stays {got:#x}')
            time.sleep(.001)


class _Transfer(ctypes.Structure):
    """libusb_transfer, without the packets of isochronous ones."""
    _fields_ = [('device', ctypes.c_void_p), ('flags', ctypes.c_uint8), ('endpoint', ctypes.c_ubyte), ('type', ctypes.c_ubyte),
                ('timeout', ctypes.c_uint), ('status', ctypes.c_int), ('size', ctypes.c_int), ('sent', ctypes.c_int),
                ('callback', ctypes.c_void_p), ('context', ctypes.c_void_p), ('buffer', ctypes.c_void_p), ('packets', ctypes.c_int)]


class _Time(ctypes.Structure):
    _fields_ = [('s', ctypes.c_long), ('us', ctypes.c_int if sys.platform == 'darwin' else ctypes.c_long)]


class Pieces:
    """Sends a lap of data to the download agent in several bulk transfers that libusb gets all at once.

    Then it doesn't matter if this program is late between two of them. Each transfer has memory of its own, which is locked and
    used again and again, because asking for memory can take milliseconds in the middle of a play."""
    def __init__(self, port, endpoint=regs.OUT_DATA):
        self.port, self.endpoint = port, endpoint
        self.ended, self.stuck, self.slots, self.steps = [], [], [], Notes(100, 4)
        self.note = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(self.ended.append)

    def _slot(self):
        memory = mmap.mmap(-1, PIECE + 8)
        view, at = np.frombuffer(memory, np.uint8), self.port.lib.libusb_alloc_transfer(0)
        lock_memory(view)
        t = _Transfer.from_address(at)
        t.device, t.endpoint, t.type, t.timeout = self.port.device, self.endpoint, 2, 500
        t.callback, t.buffer = ctypes.cast(self.note, ctypes.c_void_p), view.ctypes.data
        return at, t, view

    def send(self, data, when=None, clock=time.monotonic):
        """All of `data`. when: as many smaller pieces, each at its time by `clock`."""
        lib, waiting, error, begin = self.port.lib, {}, None, time.monotonic()
        data = np.frombuffer(data, np.uint8)
        size = -(-len(data) // len(when) // 4) * 4 if when else PIECE
        while len(self.slots) * size < len(data):
            self.slots.append(self._slot())
        self.ended.clear()
        for (at, t, view), i in zip(self.slots, range(0, len(data), size)):
            part = data[i:i + size]
            view[:4], view[4:4 + len(part)], view[4 + len(part):] = np.frombuffer(struct.pack('<I', len(part)), np.uint8), part, 0
            t.size = len(part) + 8
            waiting[at] = t
        copied = time.monotonic()
        for k, at in enumerate(list(waiting)):
            while when and clock() < when[k]:
                pass
            if error or (code := lib.libusb_submit_transfer(at)):
                error = error or f'not accepted, libusb error {code}'
                del waiting[at]
        sent = time.monotonic()                      # each one has half a second of its own
        while waiting:
            lib.libusb_handle_events_timeout_completed(self.port.context, ctypes.byref(_Time(0, 100000)), None)
            while self.ended:
                t = waiting.pop(self.ended.pop())
                if t.status or t.sent != t.size:
                    error = error or f'short bulk transfer, status {t.status}'
            if waiting and time.monotonic() > sent + 2:
                self.stuck.append((waiting, self.slots))        # libusb may still use the memory
                self.slots = []
                raise OSError(error or 'bulk transfers did not end')
        self.steps.add(begin, copied - begin, sent - copied, time.monotonic() - sent)
        if error:
            raise OSError(error)

    def slowest(self, count=3):
        """The laps that took longest, in milliseconds: copying, handing over, and until the last piece had arrived."""
        return [[round(1e3 * x, 2) for x in row[1:]] for row in sorted(self.steps.rows(), key=lambda row: -sum(row[1:]))[:count]]
