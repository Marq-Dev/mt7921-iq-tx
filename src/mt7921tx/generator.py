# SPDX-License-Identifier: BSD-3-Clause-Clear
# Copyright (c) 2026 unstablerobotgf (waybeam-sdr, mediatek/driver/sdr_tx.c): these registers on the MT7922
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The PHY's tone generator, whose I/Q register is what makes the chip transmit arbitrary samples (docs/direct-iq.md).

The order of the steps is that of waybeam-sdr's driver and of the test tone in mt7921-re's notes, with port 0 on and port 1 off. Every
register is put back afterwards."""
from . import regs

SAVED = (*regs.TX_GAIN_CTL, regs.TX_ARM, regs.TX_ARM2, regs.TX_POWER, *regs.TX_FRONT, *regs.CLOCK_GATES,
         regs.TONE_CFG, regs.TONE_DC, regs.TONE_CTL, regs.TONE_PATH)
ON, OFF, GO = 0xc0830000, 0x80830000, 1 << 30        # TONE_CTL: a constant, which TONE_DC multiplies
CFG_IQ, CFG_TONES = 0x10122, 0x3220                  # TONE_CFG for a constant, and for tones beside the middle
SILENT = 0xc0730000                                  # TONE_CTL: a tone at level 7, which is off
# Without this pulse a weak carrier stays on afterwards (found by waybeam-sdr)
PULSE = (regs.RST_CTRL, 0x38048), (regs.RST_CTRL, 0)
NULL = -1024 + 0j                                    # the generator adds 1024 to I, so this is what "nothing" looks like
# A little of the leak sits behind the power setting. The best null value, measured at power 0 and transmit gain 96: at 2403 to 2481 MHz
# (mean of 7 plays) and at 5180 to 5825 MHz (4 plays, all within 3). After receiving the gain is 79. There NULL was right on some days, and
# -995.4 - 12.2j on another: compare.fit finds the best one for a recording (docs/direct-iq.md)
NULL_2G, NULL_5G = complex(-985.6, -15.9), complex(-1032.2, 9.3)
DB_PER_STEP = .13                                    # of `power`


def word(i, q):
    """A value for TONE_DC: I in bits 11 to 0, Q in bits 27 to 16, both signed."""
    return i & 0xfff | (q & 0xfff) << 16


def null(mhz, power=0, fresh=True):
    """The value at which no carrier is left. `fresh`: the transmit gain is 96, as after plugging in, and not 79 as after receiving."""
    if not fresh:
        return NULL
    return NULL + ((NULL_5G if mhz > 5000 else NULL_2G) - NULL) * 10 ** (-DB_PER_STEP * power / 20)


def power_word(power):
    """0 to 80, about 0.13 dB per step. Digital: it doesn't change the analog gain."""
    if not 0 <= power <= 80:
        raise ValueError('a power from 0 to 80')
    return 0x80008000 | power << 16


def find_idle(chip):
    """The registers as they are now. Raises if the generator is on or the registers don't answer."""
    before = {a: chip.read(a) for a in SAVED}
    if 0xffffffff in before.values() or before[regs.TONE_CTL] & GO or before[regs.TONE_PATH] & 1:
        raise RuntimeError('the generator is on, or its registers do not answer')
    return before


def begin(chip, first, power, arm=None, tones=False):
    """Switch the output on, holding the value `first` (or silent, for tones) until the program begins.

    arm: a function that makes the one write to TX_ARM. Its moment decides whether the start is a clean one (docs/noisy-starts.md)."""
    on, config = (SILENT, CFG_TONES) if tones else (ON, CFG_IQ)
    chip.write(regs.TONE_CTL, on & ~GO)
    for a in regs.TX_GAIN_CTL:
        chip.write(a, 0x00274027)
    if arm:
        arm()
    else:
        chip.write(regs.TX_ARM, regs.TX_ARM_ON)
    chip.write(regs.TX_ARM2, 0x101f1f00)
    chip.write(regs.TX_POWER, power_word(power))
    chip.write(regs.TONE_DC, first)
    chip.write(regs.TONE_CFG, config)
    chip.write(regs.TX_FRONT[0], 0x1dd0)
    chip.write(regs.TX_FRONT[1], 0x1d90)
    for a in regs.CLOCK_GATES:
        chip.write(a, 0xffffff)
    chip.write(regs.TONE_PATH, 1)
    chip.write(regs.TONE_CFG, config | 1)
    chip.write(regs.TONE_CFG, config)
    chip.write(regs.TONE_CTL, on)


def ending(before):
    """What the program writes by itself when a play is over: the generator off first, then everything as it was."""
    return [(regs.TONE_CTL, OFF), *((a, before[a]) for a in reversed(SAVED))]


def restore(chip, before):
    """The same from this side, whatever fails on the way. Returns the errors."""
    errors = []
    for a, v in ((regs.TONE_CTL, OFF), (regs.TONE_PATH, 0), *((a, before[a]) for a in reversed(SAVED))):
        try:
            chip.write(a, v)
        except OSError as e:
            errors.append(f'{a:#x}: {e}')
    return errors


def check(chip, before):
    """Is it off, and which registers are not as they were? Two bits of TONE_CFG clear themselves."""
    after = {a: chip.read(a) for a in SAVED}
    return {'generator_off': not (after[regs.TONE_CTL] & GO or after[regs.TONE_PATH] & 1),
            'not_restored': [f'{a:#x} {before[a]:#x} {after[a]:#x}' for a in SAVED
                             if (before[a] ^ after[a]) & (~0x10002 if a == regs.TONE_CFG else ~0)]}


def stop(chip):
    """Off, whatever state it is in. Safe to repeat. True if it is off."""
    chip.write(regs.TONE_CTL, chip.read(regs.TONE_CTL) & ~GO)
    chip.write(regs.TONE_PATH, 0)
    return not (chip.read(regs.TONE_CTL) & GO or chip.read(regs.TONE_PATH) & 1)
