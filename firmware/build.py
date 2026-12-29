#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 unstablerobotgf
# Portions Copyright (c) 2026 Luigi C. (BirriaSDR): PDA checksum, image trailer
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Assemble the program for the Wi-Fi MCU into the image that the boot ROM loads.

    firmware/toolchain.sh                       # once: builds binutils for NDS32 into firmware/toolchain/
    firmware/build.py                           # writes firmware/build/iqtx.bin
    firmware/build.py --check                   # and fails unless it is an image that has run on hardware

The image is the code, zero padding to 16 bytes and a trailer of 16 bytes. The trailer's last word makes the ROM's download
checksum come out to 0. Derived from mediatek/firmware/build_fw.py of snokvist/waybeam-sdr.
"""
from argparse import ArgumentParser
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ENTRY = 0x00915000              # where the ROM loads and starts the vendor's own program on this chip
MOST = 32768                    # bytes of code. The vendor firmware loads 334 KB here, so this is a sanity check and not the RAM's size
PREFIX = 'nds32le-elf-'


def checksum(data):
    """The ROM's word-wise shift register over a download. 0 for a good image."""
    state = 0
    for word, in struct.iter_unpack('<I', data):
        state = state >> 1 ^ ((state & 0x10921111).bit_count() & 1) << 31 ^ word
    return state


def find_tools(folder=None):
    """The folder with nds32le-elf-as and the others: the option, NDS32_TOOLS, firmware/toolchain or the path."""
    for place in (folder, os.environ.get('NDS32_TOOLS'), HERE / 'toolchain' / 'bin'):
        if place and (Path(place) / f'{PREFIX}as').exists():
            return Path(place)
    if found := shutil.which(f'{PREFIX}as'):
        return Path(found).parent
    raise SystemExit(f'{PREFIX}as not found. Run firmware/toolchain.sh, or name its folder with --tools or NDS32_TOOLS')


def assemble(source, tools, elf=None):
    """The image as bytes. elf: also keep the linked program there, for the emulator and for objdump."""
    tool = lambda name: str(Path(tools) / f'{PREFIX}{name}')
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        script, unlinked, linked, plain = (folder / name for name in ('link.ld', 'program.o', 'program.elf', 'program.bin'))
        script.write_text(f'ENTRY(_start)\nSECTIONS {{ .text {ENTRY:#x} : {{ *(.text.entry) *(.text*) }} }}\n')
        # No relaxation: it would move code after the .align directives, and with it the timing
        subprocess.run([tool('as'), '-EL', '-march=v3', '-mreduced-regs', '-mno-all-relax',
                        '-I', str(Path(source).parent / 'include'), '-o', unlinked, source], check=True)
        subprocess.run([tool('ld'), '--no-relax', '-T', script, '-o', linked, unlinked], check=True)
        subprocess.run([tool('objcopy'), '-O', 'binary', '-j', '.text', linked, plain], check=True)
        code = plain.read_bytes()
        if elf:
            shutil.copyfile(linked, elf)
    if not code or len(code) > MOST or len(code) % 2:
        raise SystemExit(f'{len(code)} bytes of code: that is not right')
    image = code + bytes(-len(code) % 16) + bytes(16)
    image = image[:-4] + struct.pack('<I', checksum(image))
    assert checksum(image) == 0
    return image


def known(digest):
    """What images.json says about an image with this SHA-256, or None."""
    images = json.loads((HERE / 'images.json').read_text())['images']
    return next((image for image in images if image['sha256'] == digest), None)


def main():
    p = ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('source', type=Path, nargs='?', default=HERE / 'iqtx.S')
    p.add_argument('-o', '--output', type=Path, default=HERE / 'build' / 'iqtx.bin')
    p.add_argument('--tools', type=Path, help='folder with the NDS32 binutils')
    p.add_argument('--check', action='store_true', help='fail unless images.json lists this very image as run on hardware')
    a = p.parse_args()
    a.output.parent.mkdir(parents=True, exist_ok=True)
    image = assemble(a.source, find_tools(a.tools), a.output.with_suffix('.elf'))
    a.output.write_bytes(image)
    digest = hashlib.sha256(image).hexdigest()
    print(f'{a.output}: {len(image)} bytes, SHA-256 {digest}')
    if found := known(digest):
        print(f"This is {found['name']}, which has run on hardware.")
    else:
        print('No measurement was made with this image. Treat its timing as untested, see firmware/README.md.')
        if a.check:
            sys.exit(1)


if __name__ == '__main__':
    main()
