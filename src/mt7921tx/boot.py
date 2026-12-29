# SPDX-License-Identifier: BSD-3-Clause-Clear
# Copyright (c) 2026 Luigi C. (BirriaSDR, src/chips/mt7921_boot.c): the order of the steps and every register
# Copyright (c) 2026 unstablerobotgf (waybeam-sdr, mediatek/driver/sdr_mcu.c): mailbox and start check of the program
# Copyright (C) 2020, 2021, 2022, 2023 MediaTek Inc., 2018 Lorenzo Bianconi, 2016 Felix Fietkau, 2026 Primatech Paper Co LLC (retained, see NOTICE)
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Start the open program in place of the vendor firmware.

The chip goes back to its boot ROM, which loads the program into instruction RAM and starts it. No patch and no signature are
involved. Everything is in RAM: after unplugging, the adapter is as it was.
"""
import os
import struct
import time

from . import regs

MOST = 32768                                         # bytes of code, as in firmware/build.py


def reset(chip):
    """Stop whatever runs and hand the chip to its boot ROM."""
    chip.update(0x74000018, 0, 1 << 19)
    try:
        chip.until(0x74000018, 0xc0000000, 0, 1)
    except RuntimeError:
        pass                                         # BirriaSDR goes on here too
    chip.usb.update(0x74011890, 0x007003f0, 0)
    chip.usb.update(0x70002600, 0, 1)
    time.sleep(.001)
    chip.usb.update(0x70002600, 1, 0)
    chip.usb.write(0x74000a24, 0)
    chip.usb.until(0x74000a20, 1 << 22, 1 << 22, .2)


def transport(chip):
    """USB and DMA as the ROM's commands need them."""
    chip.power_on()
    chip.until(regs.READY, 1, 1, .5)
    for ring, base in zip((0, 1, 2, 3, 4, 16, 17), (0x80, 0xc0, 0x100, 0x140, 0x180, 0x280, 0x2c0)):
        chip.update(0x7c024600 + 4 * ring, 0xffff00ff, base << 16 | 4)
    chip.update(0x7c024208, 1 << 27, 0)
    chip.update(0x7c024208, 0, 0x10200205)
    chip.update(0x7c026010, 0xffff0000, 0xffe00000)
    chip.update(0x7c02600c, 1 << 16, 0)
    chip.update(0x7c02601c, 0x0fff0fff, 1)
    for i in range(16):
        chip.write(0x7c026020 + 4 * i, 0x0fff0003 if i < 5 else 0)
    for i, v in enumerate((0x32013201, 0x32013201, 0x55555444, 0x55555444, 0x76540132, 0xfedcba98)):
        chip.write(0x7c026060 + 4 * i, v)
    chip.update(0x54000120, 0, 2)
    chip.update(0x74000018, 1 << 19, 0)
    chip.update(0x74000018, 0, 0x00d40000)
    chip.update(0x7400000c, 0x0fffff00, 50000 << 8)
    chip.update(0x74000018, 0, 1 << 16)
    chip.update(0x74000018, 0xffff, 0)
    chip.update(0x7400000c, 0xff, 0)
    chip.until(0x7c024208, 8, 0, 1)
    chip.update(0x7c024208, 4, 0)
    chip.update(0x7c027030, 0, 0x40)
    chip.update(0x7c024208, 0, 4)
    chip.usb.update(0x74011890, 0x007003f0, 0)
    chip.write(0x0041f23c, 0)
    chip.download(True)
    end = time.monotonic() + .25                     # old messages
    while chip.listen(10) is not None:
        if time.monotonic() > end:
            raise RuntimeError('the chip keeps sending')
    chip.rom_command(4, bytes((1, 0, 0, 0)), answer=False)
    chip.until(regs.READY, 7, 1, 1)


def patched(chip):
    """Is the vendor's ROM patch still active? The ROM's semaphore tells: 2 means that it can be taken, so there is none."""
    if chip.rom_command(0x10, bytes((1, 0, 0, 0))) != 2:
        return True
    if chip.rom_command(0x10, bytes(4)) != 3:
        raise RuntimeError('the ROM did not release its semaphore')
    return False


def checksum(data):
    """The ROM's own sum over a download. 0 for a good image (firmware/build.py)."""
    state = 0
    for word, in struct.iter_unpack('<I', data):
        state = state >> 1 ^ ((state & 0x10921111).bit_count() & 1) << 31 ^ word
    return state


def program(chip, image):
    """Load and start the program, and check that it is this one that answers."""
    if not image or len(image) % 16 or len(image) > MOST + 32 or checksum(image):
        raise ValueError('not a program image')
    nonce, box = int.from_bytes(os.urandom(4), 'little'), [0] * 64
    for at, value in ((regs.MB_NONCE, nonce), (regs.MB_POWER_ON, 0xa5a5a5a5), (regs.MB_CANARY, regs.CANARY)):
        box[at // 4] = value
    chip.write_block(regs.MAILBOX, box)
    if chip.read_block(regs.MAILBOX, len(box)) != box:
        raise RuntimeError('the mailbox did not read back')
    chip.write(regs.AGENT_STATE, 0x80000000)
    if chip.rom_command(1, struct.pack('<III', regs.ENTRY, len(image), 0x80000000)):
        raise RuntimeError('the ROM refused the download')
    for i in range(0, len(image), 4080):
        chip.send(image[i:i + 4080])
    time.sleep(.01)
    state, error = chip.read(regs.AGENT_STATE), chip.read(regs.AGENT_STATE + 12)
    if state != regs.AGENT_DONE or error:
        raise RuntimeError(f'the download failed: {state:#x} {error:#x}')
    chip.rom_command(2, struct.pack('<II', 1, regs.ENTRY), answer=False)
    chip.until(regs.MAILBOX, 0xffffffff, regs.BOOT_MAGIC, 3)
    if chip.read(regs.MAILBOX + regs.MB_RESPONSE) != nonce ^ regs.RESPONSE_XOR or chip.read(regs.MAILBOX + regs.MB_STATE) != 1:
        raise RuntimeError('something else is running')


def start(chip, image):
    """Reset, load, start. The analog chip keeps its settings meanwhile (docs/setup.md, warm and cold start)."""
    reset(chip)
    transport(chip)
    found = chip.read(regs.CHIP_ID)
    if patched(chip):
        raise RuntimeError('the vendor patch survived the reset. Unplug the adapter once and plug it in again')
    program(chip, image)
    chip.download(True)
    return {'chip': hex(found)}
