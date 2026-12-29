# SPDX-License-Identifier: BSD-3-Clause-Clear AND MIT
# Copyright (c) 2026 Luigi C. (BirriaSDR, src/chips/mt7921_boot.c): ROM commands
# Copyright (c) 2026 unstablerobotgf (waybeam-sdr): mailbox commands, how the download agent is aimed at sample memory
# Copyright (C) 2020, 2021, 2022, 2023 MediaTek Inc., 2018 Lorenzo Bianconi, 2016 Felix Fietkau, 2026 Primatech Paper Co LLC (retained, see NOTICE)
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Registers and memory of the chip, the boot ROM's commands, the download agent, and the program's mailbox."""
import ctypes
import errno
import struct
import time

from . import regs
from .analog import Analog, Paths
from .usb import PIECE, Registers


class Chip(Registers):
    """One adapter, through its open port."""
    def __init__(self, port):
        super().__init__(port)
        self.usb = Registers(port, regs.USB_READ, regs.USB_WRITE)    # the USB block's own registers
        self.analog = Analog(port)
        self.paths = Paths(self.analog)
        self.laps = port.pieces()                                    # sends whole laps while a play runs
        self.sequence, self.agent_ready, self.area = 0, False, (0, 0)

    # ---- the boot ROM

    def power_on(self):
        self.port.control(regs.POWER_ON, 1)

    def listen(self, ms):
        """One message from the chip, or None."""
        buffer = ctypes.create_string_buffer(65536)
        try:
            size = self.port.bulk(regs.IN_EVENT, buffer, ms)
        except OSError as e:
            if e.errno == errno.ETIMEDOUT:
                return None
            raise
        return buffer.raw[:size]

    def rom_command(self, number, payload, answer=True):
        """Returns the status byte of the answer, if one is expected."""
        self.sequence = self.sequence % 15 + 1
        size = len(payload) + 64
        head = bytearray(64)
        struct.pack_into('<II', head, 0, size | 0x41000000, 0x80010000)
        struct.pack_into('<HHBBBB', head, 32, size - 32, 0x8000, number, 0xa0, 3, self.sequence)
        frame = struct.pack('<I', size) + head + payload
        frame += bytes(-len(frame) % 4 + 4)
        if self.port.bulk(regs.OUT_COMMAND, ctypes.create_string_buffer(bytes(frame), len(frame)), 3000) != len(frame):
            raise OSError('short command')
        end = time.monotonic() + 3
        while answer and time.monotonic() < end:
            got = self.listen(500)
            if got and len(got) >= 36 and struct.unpack_from('<I', got)[0] >> 27 == 7 and got[29] == self.sequence:
                return got[32]
        if answer:
            raise RuntimeError(f'the ROM did not answer command {number:#x}')

    # ---- the download agent. The ROM and the vendor firmware load code with it. It can also write to sample memory during a play

    def download(self, on):
        config = self.read(regs.DMA_CONFIG)
        if on and not config & regs.DMA_RECEIVE:                     # a receive program leaves it off
            if config & regs.DMA_BUSY:
                raise RuntimeError(f'that DMA is off but busy: {config:#x}')
            self.write(regs.DMA_CONFIG, config | regs.DMA_RECEIVE)
        value = self.read(regs.USB_DMA)
        self.write(regs.USB_DMA, value | regs.USB_DOWNLOAD if on else value & ~regs.USB_DOWNLOAD)

    def send(self, part):
        """One bulk transfer for the agent: length, data, four zero bytes."""
        data = struct.pack('<I', len(part)) + part + bytes(4)
        if self.port.bulk(regs.OUT_DATA, ctypes.create_string_buffer(data, len(data)), 500) != len(data):
            raise OSError('short bulk transfer')

    def load(self, address, data):
        """Aim the agent, send the data, wait until it is done. Whole blocks of 128 bytes, within `area`.

        An agent that is aimed again before it is done takes the chip down with it."""
        if address % 4 or not data or len(data) % 128 or not self.area[0] <= address <= self.area[1] - len(data):
            raise ValueError('outside the sample memory, or not blocks of 128 bytes')
        if not self.agent_ready and (self.read(regs.AGENT_STATE) & 0xff != regs.AGENT_DONE or not self.read(regs.DMA_CONFIG) & regs.DMA_RECEIVE
                                     or not self.read(regs.USB_DMA) & regs.USB_DOWNLOAD):
            raise RuntimeError('the download agent is not ready')
        self.agent_ready = False
        self.write_block(regs.AGENT_ADDRESS, [address, len(data)])
        for i in range(0, len(data), PIECE):
            self.send(data[i:i + PIECE])
        end = time.monotonic() + .5
        while (state := self.read(regs.AGENT_STATE)) != regs.AGENT_DONE:
            if time.monotonic() > end:
                raise RuntimeError(f'the download agent did not finish: {state:#x}')
        self.agent_ready = True

    # ---- the program that boot.py has started

    def running(self):
        """Has boot.py started the program, and does it take commands?"""
        return self.read(regs.MAILBOX) == regs.BOOT_MAGIC and self.read(regs.MAILBOX + regs.MB_STATE) == 1

    def run(self, command, seconds, rest=0.):
        """One command, until the program says that it has ended.

        rest: so long nothing is asked. Every register request over USB stops the program for about 32 us (measured)."""
        done = self.read(regs.MAILBOX + regs.MB_DONE)
        self.write(regs.MAILBOX + regs.MB_COMMAND, command)
        end = time.monotonic() + seconds
        if rest:
            time.sleep(rest)
        while self.read(regs.MAILBOX + regs.MB_DONE) != done + 1 or self.read(regs.MAILBOX + regs.MB_CANARY) != regs.CANARY:
            if time.monotonic() > end:
                raise RuntimeError(f'command {command} did not end, step {self.read(regs.MAILBOX + regs.MB_PHASE):#x}')

    def registers(self, entries):
        """Up to 20 (address, clear, set), done by the program itself. Returns (before, after) of each.

        For registers that do not answer over USB, or not while their clock is off."""
        if not 0 < len(entries) <= 20:
            raise ValueError('1 to 20 at a time')
        words = [w for address, clear, set_ in entries for w in (address, clear, set_, 0, 0)] + [0]
        self.write_block(regs.MAILBOX + regs.MB_OPS, words)
        self.run(regs.CMD_REGISTERS, 1)
        got = self.read_block(regs.MAILBOX + regs.MB_OPS, len(words))
        return [(got[5 * i + 4], got[5 * i + 3]) for i in range(len(entries))]

    def at_the_end(self, entries):
        """(address, value) that the program writes by itself when a play is over, however it ended."""
        if len(entries) > 20:
            raise ValueError('at most 20')
        self.write_block(regs.MAILBOX + regs.MB_OPS, [w for a, v in entries for w in (a, 0xffffffff, v, 0, 0)] + [0])
