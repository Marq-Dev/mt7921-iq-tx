# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Luigi C. (BirriaSDR and hydraSDR, src/chips/mt7921_rf.c): the start-up of the clocks
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Cold start: set the radio up without the vendor firmware.

The vendor firmware leaves its settings in the analog chip, and the reset before the open program doesn't touch them. So after a
warm start (docs/setup.md) there is nothing to do here. After plugging in they are gone, and `load` writes them back: from copies
that were saved from the same adapter, or from the published list, which lacks a few and is untested by itself.

`load` writes volatile registers only, and from copies only values that were the same in every one. The bank that both ports share also
has the controls of the chip's permanent memory (0x130 to 0x148, MT_ADIE_EFUSE_* in Linux). There it writes only registers that
hydraSDR's start-up for this chip sets, and five more.
"""
from importlib import resources
import time

from . import boot, regs
from .analog import tune

VERSION = 0x79728a10                                 # of the analog chip that all the values are from: register 0x02c of the shared bank
COMMON = (0x00c, 0x034, 0x044, 0x048, 0x300, 0x308, 0x320, 0x33c, 0x344, 0x350, 0x36c, 0x374, 0x424, 0x42c, 0xaa0, 0xb04, 0xb08, 0xbb0, 0xbb8)
# These five forget their value when the adapter is unplugged, and the vendor firmware set the same one every time (measured).
# Their purpose isn't known, and it plays without them.
MORE = (0x064, 0xb5c, 0xb60, 0xb74, 0xb78)
CLOCKS = (0x70000100, 0x70000108, 0x70000148, 0x70003000, 0x70003014, 0x70004100, 0x70004110, 0x70005000, 0x70005008, 0x7000500c)
# The rest of what differed in these blocks between a fresh start and the vendor firmware. Purpose not known
REST = (0x70003010, 0x70003100, 0x70004020, 0x70004030, 0x70005050)
# The converters, reached through the bridge: what differed there. Some are results of a calibration and may not take a value
CONVERTERS = (0x7c003004, 0x7c003048, 0x7c003050, 0x7c00305c, 0x7c003060, 0x7c00306c, 0x7c003070, 0x7c003080, 0x7c003088, 0x7c00308c,
              0x7c00309c, 0x7c003108, 0x7c003110, 0x7c00311c, 0x7c003120)
# Fine adjustments that the vendor's calibration finds anew at every start, usually one step apart. Here the last copy counts
TRIMS = {(b, a) for b in '01' for a in (*range(0x9a0, 0xac4, 4), 0xbb8, 0xbf4, 0xbf8)}
# Start a calibration, or are its result. analog.tune does these in the right order
TUNING = {('0', a) for a in (0xc0c, 0xca8, 0xcac, 0xcc4, 0xce0, 0xcf8, 0xd20)}


def snapshot(chip):
    """Every register of the analog chip, the clocks and the converters. Changes nothing. A program has to run."""
    analog = chip.analog
    out = {'interface': [chip.port.interface, chip.port.identity.get('interfaces')],
           'clocks': {hex(a): chip.read(a) for a in CLOCKS + REST},
           'converters': {hex(a): analog.read(a) for a in CONVERTERS}}
    for bank in regs.BANKS:
        out[bank] = [analog.get(bank, a) for a in range(0, 0x1000, 4)]
    return out


def kept(copies):
    """What `load` needs, from at least two copies of the same adapter that were taken after different starts of the vendor firmware.

    What moved from one copy to the next is status or a measurement, and is left out."""
    if len(copies) < 2:
        raise ValueError('one copy does not tell settings from status. Save a second one after another start')
    last = copies[-1]
    if any(c['clocks'] != last['clocks'] for c in copies):
        raise ValueError('the copies have different clocks')
    if any(c['interface'] != last['interface'] for c in copies):
        raise ValueError('copies of different adapters')
    return {'interface': last['interface'], 'version': last['top'][0x02c // 4], 'clocks': {int(a, 16): v for a, v in last['clocks'].items()},
            'converters': {int(a, 16): v for a, v in last['converters'].items() if all(c['converters'][a] == v for c in copies)},
            'analog': {(b, 4 * i): v for b in regs.BANKS for i, v in enumerate(last[b]) if (b, 4 * i) in TRIMS or all(c[b][i] == v for c in copies)}}


def published(mhz):
    """What other projects have published: 728 of the 774 values that played at 2.4 GHz, 732 of 779 at 5 GHz. UNTESTED without the rest."""
    out = {'interface': None, 'version': VERSION, 'clocks': {}, 'converters': {}, 'analog': {}}
    for line in resources.files(__package__).joinpath('data/published_settings.txt').read_text().splitlines():
        if line and not line.startswith('#'):
            part, address, low, high, _ = line.split()
            if (value := high if mhz > 3000 else low) != '.':
                if part in regs.BANKS:
                    out['analog'][part, int(address, 16)] = int(value, 16)
                else:
                    out[part][int(address, 16)] = int(value, 16)
    return out


def set_up(chip):
    """Are the clocks as a vendor firmware leaves them? They are the same ones that `clocks` makes."""
    return all(chip.read(a) == v for a, v in published(2437)['clocks'].items())


def writable(bank, address):
    return address in COMMON + MORE if bank == 'top' else bank in ('0', '1') and (bank, address) not in TUNING


def clocks(chip):
    """hydraSDR's configure_clocks. The order matters, some steps are pulses."""
    analog = chip.analog

    def common(address, clear, set_):
        analog.fix('top', address, clear, set_)

    def wait():
        time.sleep(20e-6)
    for address, value in ((0x044, 0x462e0154), (0x048, 0x062e0154), (0x344, 0x009fe088), (0x374, 0x009fe088), (0x034, 0xc0088de0), (0xbb0, 0x43271421)):
        analog.put('top', address, value)
    for clear, set_ in ((0x100, 0), (0, 0x100), (0x100, 0)):
        common(0xb04, clear, set_)
        wait()
    analog.put('top', 0xbb8, 0xcacccccc)
    analog.put('top', 0xb08, 0x800)
    for address, value in ((0x33c, 0x61), (0x320, 0x62), (0x36c, 0x61), (0x350, 0x62)):
        common(address, 0xfff, value)
    chip.update(0x70000148, 0, 0x10)
    chip.until(0x70000148, 0x80, 0x80, .1)
    for address, clear, set_ in ((0x70000100, 0x3f0, 0), (0x70000108, 0, 0x20), (0x70000108, 0x03000000, 0x01000000), (0x70000148, 0, 1),
                                 (0x70003000, 0, 8), (0x70000148, 0x10, 0)):
        chip.update(address, clear, set_)
    switched = chip.read(0x70011094) & 4
    if switched:
        common(0xb00, 0, 0x10000)
        wait()
    for address, set_ in ((0x70003014, 0x8000), (0x70005000, 0x8000), (0x70005000, 0x800), (0x70005000, 8)):
        chip.update(address, 0, set_)
    strap = chip.read(0x7001000c)
    chip.update(0x7000500c, 0xe000, 0x6000 if strap & 1 << 13 else 0x4000)
    chip.update(0x7000500c, 0xe, 6 if strap & 1 << 14 else 4)
    chip.update(0x70005008, 0xe00, 0x600 if strap & 1 << 10 else 0x400)
    common(0xb04, 0xf000, 0x7000)
    common(0xaa0, 0x30000000, 0x20000000)
    wait()
    for address, clear, set_ in ((0xb04, 0xf000, 0), (0xaa0, 0x80000000, 0), (0x308, 0x3ff, 9), (0x42c, 0x3ff, 9), (0x300, 0x03ff0000, 0x00080000),
                                 (0x424, 0x03ff0000, 0x00080000), (0x00c, 0x30000000, 0)):
        common(address, clear, set_)
    chip.update(0x70004100, 8, 0)
    chip.update(0x70004110, 8, 0)
    common(0x00c, 0xc0000000, 0)
    if switched:
        common(0xb00, 0x10000, 0)
        wait()
        if analog.get('top', 0xb00) & 0x10000:
            raise RuntimeError('the analog chip did not take over its clock')


def load(chip, image, mhz, wanted):
    """Start the program on an adapter that no vendor firmware has set up since it was plugged in, then write `wanted` and tune."""
    if wanted['interface'] and wanted['interface'] != [chip.port.interface, chip.port.identity.get('interfaces')]:
        raise ValueError('these settings were saved from another kind of adapter')
    analog, out = chip.analog, boot.start(chip, image)
    if (version := analog.get('top', 0x02c)) != wanted['version']:
        raise RuntimeError(f"these settings are for version {wanted['version']:#x} of the analog chip, and this one has {version:#x}")
    known = {a: v for a, v in wanted['clocks'].items() if a in CLOCKS}
    if any(chip.read(a) != v for a, v in known.items()):
        clocks(chip)
    for a, v in wanted['clocks'].items():
        if a in REST and chip.read(a) != v:
            chip.write(a, v)
    if off := {hex(a): (hex(now), hex(v)) for a, v in known.items() if (now := chip.read(a)) != v}:
        raise RuntimeError(f'the clocks are not as they should be: {off}')
    for a, v in wanted['converters'].items():
        if a in CONVERTERS and analog.read(a) != v:
            analog.write(a, v)
    written = []
    for bank in ('top', '1', '0'):
        for (b, address), value in sorted(wanted['analog'].items()):
            if b == bank and writable(b, address) and analog.get(b, address) != value:
                analog.put(b, address, value)
                written.append((b, address, value))
    out['settings_written'] = len(written)
    out['not_kept'] = [f'{b} {a:#x}' for b, a, v in written if analog.get(b, a) != v]
    out['tuned'] = tune(analog, mhz)
    return out
