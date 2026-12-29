# SPDX-License-Identifier: BSD-3-Clause-Clear AND MIT
# Copyright (C) 2020 MediaTek Inc. (Linux mt76): the order of the driver's commands
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Hands frames to the vendor firmware over USB, one by one or joined without a gap.

The driver has loaded the firmware, set channel, width, port and power, and is gone, while the firmware goes on. How to get there is the hard part,
see docs/wifi-frames.md. Then this asks the firmware for its power table and sends nothing if a rate that could go out is above the limit.

What stops the chip from joining frames is in our own hands. A descriptor with a fixed rate, "no block ack" or "no acknowledgement" forbids it, the
station table says "never join", and the driver asks the chip to request permission before long transmissions. The agreement between two stations
is only made by the driver, the chip never checks it. `stream` changes those settings, and puts the old values back at the end. It touches nothing
but the registers named here, and the station table's entry of the monitor interface.

The chip joins whatever is there, so it must never run dry: where the frames of one transmission are cut in two, all later ones are cut wrongly."""
import ctypes
import gc
import mmap
import time

import numpy as np

from .. import regs
from ..realtime import lock_memory
from ..usb import Registers, _Time, _Transfer
from . import descriptor

MOST_DBM = -14.                                      # as the chip reports it, for the strongest rate that could go out
IN_LINE = 32                                         # transfers on their way, 16 ms
PAGES = 2544                                         # what the chip holds, 128 bytes each
FAST, LEAST = .35e-3, 6                              # seconds in which a transmission has to reach the chip, and how many it must always have in store

GROUP, STATION = 0x820d4200, 0x820d8000 | descriptor.STATION_ENTRY << 8          # chooses entries 0 to 127, and where this one lies
SWITCH, OFF = regs.MAC_CTRL, 1 << 8                  # the transmitter, MT_ARB_SCR_TX_DISABLE
EMPTY, MINE = 0x820c0540, 1 << descriptor.STATION_ENTRY                          # one bit for each station, 1 for "nothing waits"
HELD = 0x820c0388                                    # [27:16] pages that the host's frames hold
VECTOR = 0x8308a830                                  # what the radio took over for the last transmission, twelve words
COUNTED = 0x820ed7dc, 8                              # transmissions by the number of their frames, 16 bits each. Reading clears them
SETTINGS = [(0x820e2044, 0xffffffff, 0x3f7fffff),    # no request to send by size
            (0x820e20e0, 0x3ff, 0x3ff),              # and none by duration
            (0x820e2068, 0xf << 12, 0),              # no block ack request after a miss
            (0x820c0284, 1 << 22, 1 << 22)]          # DIS_AUTORATE_TXP_REQ: fetch the next frame before the last one has ended
JOIN_AT_MOST = 0x820e2028, 0xff << 8                 # frames in one transmission, for our queue
WAIT = 0x820e40cc                                    # [31:16] microseconds to wait for the answer that never comes


class Vendor(Registers):
    """The chip while the vendor firmware runs. `port`: from usb.Port(detach=False)."""
    def __init__(self, port):
        super().__init__(port)
        if self.read(regs.USB_DMA) & regs.USB_DOWNLOAD:
            raise RuntimeError('the chip waits for firmware, so nothing would read the frames')

    def bulk(self, endpoint, data, ms=500):
        if self.port.bulk(endpoint, ctypes.create_string_buffer(data, len(data)), ms) != len(data):
            raise OSError('short bulk transfer')

    def power(self, number=9):
        """(channel, dBm by rate) from the firmware itself. The driver has it send answers where received frames arrive. Those are dropped here at once."""
        self.bulk(regs.OUT_COMMAND, descriptor.power_question(number))
        end, buffer = time.monotonic() + 3, ctypes.create_string_buffer(32768)
        while time.monotonic() < end:
            try:
                size = self.port.bulk(regs.IN_EVENT, buffer, 1000)
            except TimeoutError:
                break
            if got := descriptor.power_answer(buffer.raw[:size], number):
                return got
        raise RuntimeError('the vendor firmware did not answer')

    def checked(self, channel, mhz, most_dbm=MOST_DBM):
        """The power table, if this is the channel and no rate up to this width is above the limit."""
        got, dbm = self.power()
        if got != channel or max(descriptor.that_count(got, dbm, mhz)) > most_dbm:
            raise RuntimeError(f'not as wanted: channel {got}, {dbm} dBm')
        return dbm

    def told(self):
        return descriptor.told(self.read_block(VECTOR, 12))

    def change(self, address, mask, value):
        """Returns the old value. Raises if the chip doesn't take the new one."""
        old = self.read(address)
        self.write(address, old & ~mask | value & mask)
        if ((now := self.read(address)) ^ value) & mask:
            raise RuntimeError(f'{address:#x} did not take {value:#x}: {now:#x}')
        return old


def one_by_one(chip, frames, mhz=20, short=True, mcs=11, ldpc=True, port=1, pause=2e-3):
    """Each frame is a transmission of its own. Ask `chip.checked` first. Returns what the radio was told for the last one."""
    packets = [descriptor.packet(descriptor.single(f, mhz, short, mcs, ldpc, port), f) for f in frames]
    for p in packets:
        chip.bulk(regs.OUT_DATA, p)
        if pause:
            time.sleep(pause)
    time.sleep(.01)
    return chip.told()


class Line:
    """Bulk transfers that wait in line at libusb, at most `most` at a time. All their memory is set aside, filled and locked beforehand."""
    def __init__(self, chip, blocks, most=IN_LINE, clock=time):
        self.port, self.lib, self.most, self.clock = chip.port, chip.port.lib, most, clock
        self.arrived, self.waiting, self.last, self.longest = [], {}, None, 0.
        self.note = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(self.arrived.append)
        sizes = [len(b) for b in blocks]
        if any(n % 1024 == 0 for n in sizes):
            raise ValueError('a transfer of whole USB packets would not end')
        begins = np.cumsum([0] + [-(-n // 64) * 64 for n in sizes])
        self.view, self.transfers = np.frombuffer(mmap.mmap(-1, int(begins[-1])), np.uint8), []
        for a, b in zip(begins, blocks):
            self.view[a:a + len(b)] = np.frombuffer(b, np.uint8)
            at = self.lib.libusb_alloc_transfer(0)
            t = _Transfer.from_address(at)
            t.device, t.endpoint, t.type, t.timeout, t.size = self.port.device, regs.OUT_DATA, 2, 1000, len(b)
            t.callback, t.buffer = ctypes.cast(self.note, ctypes.c_void_p), self.view.ctypes.data + int(a)
            self.transfers.append((at, t))
        self.locked = lock_memory(self.view)

    def over(self, i):
        """Is there no transfer number `i` any more?"""
        return i >= len(self.transfers)

    def put(self, i):
        """Hands over the transfer number `i`, when there is room for it."""
        if len(self.waiting) >= self.most:
            self.take(self.most - 1)
        at, t = self.transfers[i]
        if code := self.lib.libusb_submit_transfer(at):
            raise OSError(f'transfer not accepted, libusb error {code}')
        self.waiting[at] = t

    def _events(self):
        self.lib.libusb_handle_events_timeout_completed(self.port.context, ctypes.byref(_Time(0, 20000)), None)

    def _reap(self):
        """Takes note of the transfers that have arrived. How many."""
        count, now = 0, self.clock.monotonic()
        while self.arrived:
            t, count = self.waiting.pop(self.arrived.pop(0)), count + 1
            if t.status or t.sent != t.size:
                raise OSError(f'short transfer, status {t.status}')
            self.longest = max(self.longest, now - (self.last or now))
            self.last = now
        return count

    def take(self, left, limit=.1):
        """Waits until only `left` transfers are on their way. An error if none ends for `limit` seconds: the chip takes nothing any more."""
        begin = self.clock.monotonic()
        while len(self.waiting) > left:
            self._events()
            if self._reap():
                begin = self.last
            elif self.clock.monotonic() - begin > limit:
                raise OSError('the chip takes no more frames')

    def drop(self):
        """Takes back what is still on its way."""
        for at in list(self.waiting):
            self.lib.libusb_cancel_transfer(at)
        end = self.clock.monotonic() + 1
        while self.waiting and self.clock.monotonic() < end:
            self._events()
            while self.arrived:
                self.waiting.pop(self.arrived.pop(0), None)
        if self.waiting:
            raise OSError('transfers did not end')   # libusb may still use the memory, so it is kept


def _again(step, times=5, clock=time):
    """Some steps have to work, even if one USB request fails."""
    for k in range(times):
        try:
            return step()
        except OSError:
            if k == times - 1:
                raise
            clock.sleep(.02)


def switch_off(chip, clock=time):
    """The transmitter goes off. OSError if that could not be confirmed: then the adapter has to be unplugged."""
    def step():
        chip.write(SWITCH, chip.read(SWITCH) | OFF)
        if not chip.read(SWITCH) & OFF:
            raise OSError('the transmitter is still on')
        return True
    return _again(step, clock=clock)


def _put_back(chip, kept, clock):
    """Every register gets its old value. Those that did not take it."""
    wrong = []
    for address, value in reversed(kept.items()):
        def step(address=address, value=value):
            chip.write(address, value)
            if chip.read(address) != value:
                raise OSError('not taken')
        try:
            _again(step, 3, clock)
        except OSError:
            wrong.append(hex(address))
    return wrong


def blocks_of(transmissions):
    """The frames of each transmission as one transfer."""
    return [descriptor.together([descriptor.packet(descriptor.joinable(f), f) for f in frames]) for frames in transmissions]


def stream(chip, transmissions, mhz=20, short=True, port=1, wait=8, most_dbm=MOST_DBM, line=None, ready=lambda: None, clock=time):
    """Sends `transmissions`, a list of lists of frames, all of the same sizes. The chip joins each list into one transmission, one follows the other.

    Ask `chip.checked` first. It changes the settings, fills the chip's memory while the transmitter is off, lets it go and keeps the memory full. If
    anything is not as it should be, the transmitter goes off and stays off: rate, width or power, too few transmissions in store, a transfer that
    is not taken within 0.1 s, or frames that are left at the end. Then the settings are put back, unless frames are left that were made for them.
    Those only go away with a new firmware load.

    `wait`: microseconds for the answer that never comes. `ready`: called when all is prepared. Returns a dict: `error` (None if all went well), `off`
    (False: unplug the adapter), `back` (are all settings as before?), and what was seen on the way."""
    each, count = len(transmissions[0]), len(transmissions)
    if any([len(f) for f in some] != [len(f) for f in transmissions[0]] for some in transmissions):
        raise ValueError('all transmissions must have frames of the same sizes')
    if not all(60 <= len(f) <= descriptor.LARGEST and f[:2] == b'\x88\0' and all(f[a] & 3 == 2 for a in (4, 10, 16)) for some in transmissions for f in some):
        raise ValueError('only QoS data between made-up addresses: each one a single station, not from a maker')
    fit = PAGES // sum(-(-(len(f) + 64) // 128) for f in transmissions[0])       # transmissions in the chip's memory
    ahead = min(fit - (2 if fit > 5 else 1), 200 // each)
    if not 2 < ahead < count:
        raise ValueError(f'a stream needs more than {max(ahead, 2)} transmissions, and at least 3 in the chip')
    feed = (line or Line)(chip, blocks_of(transmissions), clock=clock)
    stopped, kept, loaded, out = None, {}, False, {'error': None, 'off': None, 'ahead': ahead}
    on_air = count * descriptor.seconds(1 + 8 * sum(len(f) + 12 for f in transmissions[0]) // {20: 1950, 40: 3900, 80: 8166}[mhz], short)

    def change(address, mask, value):
        kept.setdefault(address, chip.read(address))                             # noted before anything is changed
        chip.change(address, mask, value)

    def right():
        """What the radio was told for the last transmission. A single odd reading is looked at again."""
        for _ in range(3):
            got = chip.told()
            if (got['mode'], got['width'], got['rate'], got['ldpc'], got['guard']) == (
                    descriptor.HE_SU, descriptor.WIDTHS[mhz], 11, 1, descriptor.SHORT_GUARD * bool(short)) and got['dbm'] <= most_dbm:
                return got
            clock.sleep(2e-3)
        raise RuntimeError(f'not at the wanted rate, width or power: {got}')

    def held():
        return chip.read(HELD) >> 16 & 0xfff
    try:
        if chip.read(GROUP) or not chip.read(EMPTY) & MINE or chip.read(STATION + 4 * 3) >> 29:
            raise RuntimeError('the station table is not as expected, or frames are waiting already')
        for word, mask, value in descriptor.station(mhz, short, port):
            change(STATION + 4 * word, mask, value)
        for address, mask, value in (*SETTINGS, (WAIT, 0xffffffff, wait << 16 | 16), (*JOIN_AT_MOST, each << 8)):
            change(address, mask, value)
        chip.bulk(regs.OUT_COMMAND, descriptor.no_waiting())
        clock.sleep(.01)
        chip.read_block(*COUNTED)
        idle = held()
        gc.collect()
        gc.disable()                                 # no tidying up while it counts
        ready()
        change(SWITCH, OFF, OFF)
        loaded, begin = True, clock.monotonic()
        for i in range(ahead):
            feed.put(i)
        feed.take(0)
        took = clock.monotonic() - begin
        out['fill_ms'], out['pages'] = round(took * 1e3, 2), held() - idle
        per = out['pages'] / ahead                   # what one transmission holds there: at least a page for each frame, and all the same
        if took > ahead * FAST * max(1, each / 4) or per < each or per % 1:
            raise RuntimeError('the frames went in too slowly, or not all of them')
        begin = clock.monotonic()
        chip.change(SWITCH, OFF, 0)
        least, i = ahead, ahead
        while not feed.over(i):
            feed.put(i)
            if i % 25 == 0:
                waiting = (held() - idle) / per
                least = min(least, waiting)
                if waiting < min(LEAST, ahead - 2):
                    raise RuntimeError(f'the supply falters: only {waiting:.1f} transmissions in store at {i}')
            if i == ahead + 2 or i % 1000 == 0:
                right()
            i += 1
        feed.take(0)
        while not chip.read(EMPTY) & MINE:
            if clock.monotonic() > begin + 1.5 * on_air + .5:
                raise RuntimeError('frames are still waiting')
            clock.sleep(1e-3)
        loaded = False
        out['seconds'], out['told'], out['least_in_store'] = round(clock.monotonic() - begin, 4), right(), round(least, 1)
        out['counted'] = sum((v & 0xffff) + (v >> 16) for v in chip.read_block(*COUNTED))
        if out['counted'] % (1 << 16) != count % (1 << 16):
            raise RuntimeError(f'{out["counted"]} transmissions instead of {count}')
    except BaseException as e:                       # whatever it is, the transmitter goes off first
        out['error'], stopped = repr(e), None if isinstance(e, Exception) else e
        try:
            out['off'] = switch_off(chip, clock)
        except OSError:
            out['off'] = False
    finally:
        out['longest_wait_ms'] = round(feed.longest * 1e3, 2)
        try:
            feed.drop()
        except OSError as e:
            out['drop'] = repr(e)
        if loaded:
            out['back'] = False                      # what is left in the chip was made for these settings
        else:
            if out['error']:
                kept.pop(SWITCH, None)               # off it stays
            out['not_back'] = _put_back(chip, kept, clock)
            out['back'] = not out['not_back']
        gc.enable()
    if stopped:                                      # Ctrl-C
        raise stopped
    return out
