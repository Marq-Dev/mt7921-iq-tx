# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The copy engine, which carries laps from the shared memory into the ring.

The chip's boot ROM has the only trace of it. Its registers match MediaTek's published driver for the MT6582 (mt_dma.c, GDMA).
Bit 20 of CON has to stay clear: with it the target address runs away."""
import time

from . import regs

KEPT = regs.INT_FLAG, regs.CON, regs.SRC, regs.DST, regs.LEN, regs.WRAP, regs.JUMP


class Channel:
    def __init__(self, chip, base):
        self.chip, self.base = chip, base

    def read(self, offset):
        return self.chip.read(self.base + offset)

    def write(self, offset, value):
        self.chip.write(self.base + offset, value)

    def busy(self):
        return self.read(regs.START) & 1

    def halt(self):
        """Stop. True when it is idle."""
        if self.busy():
            self.write(regs.STOP, 1)
            self.write(regs.FLUSH, 1)
            for _ in range(200):
                if not self.busy():
                    break
            self.write(regs.FLUSH, 0)
            self.write(regs.STOP, 0)
        return not self.busy()

    def copy(self, control, words):
        """One copy, set up from this side: source, target, bytes, and where to go on once these are out (for how many more bytes)."""
        self.write(regs.INT_FLAG, 0)
        self.write(regs.CON, regs.CON_WORDS | control)
        self.chip.write_block(self.base + regs.SRC, words)
        self.write(regs.START, 1)
        end = time.monotonic() + .5
        while self.busy():
            if time.monotonic() > end:
                self.halt()
                raise RuntimeError('the copy engine did not finish')


def halt(chip):
    off = [Channel(chip, base).halt() for base in (regs.COPY, regs.FETCHER)]           # both, whatever the first one says
    return all(off)


def limiter(period, bus_mhz, step=None):
    """The engine's pace, about 10 % faster than the player: one word in (limiter + 1) half cycles of the bus clock.

    With 5 % the ring ran empty in some runs at 4 million values per second.
    step: exactly so many half cycles. The engine and the player meet on the bus again and again, and then a value goes out 12.5 ns late.
    How often depends on what the two numbers have in common: with 54 to the player's 60 it is every ninth value (measured)."""
    word = round(period / regs.TICKS / (.5e-6 / bus_mhz), 6)         # half cycles for one value of the player
    if step is None:
        return min(1023, int(word * .9) - 1)
    if not (regs.LAP - regs.BLOCK) / regs.LAP <= step / word <= .95 or step > 1024:
        raise ValueError(f'the copy would be too fast or too slow with {step} to {word:g}')
    return step - 1


class Carrier:
    """While this is open, the engine belongs to the player. Called once, it copies the first lap. The program starts all others.

    A second channel fetches the last word of a lap, so that the program can see whether the lap has arrived."""
    def __init__(self, chip, pace):
        self.chip, self.pace = chip, pace
        self.channel, self.fetcher = self.channels = Channel(chip, regs.COPY), Channel(chip, regs.FETCHER)

    def __enter__(self):
        self.kept = [{o: c.read(o) for o in KEPT} for c in self.channels]
        if any(c.busy() or c.read(regs.INT_EN) for c in self.channels):
            raise RuntimeError('the copy engine is in use')
        return self

    def __call__(self):
        last = regs.SHARED + 4 * regs.LAP - 4
        self.channel.copy(regs.CON_SOURCE_LOOPS | self.pace << 5 | regs.CON_SLOW, [regs.SHARED, regs.RING, 4 * regs.LAP - 8, 8, last - 4])
        self.fetcher.copy(0, [last, regs.FETCHED, 4])
        if len({self.chip.read(a) for a in (last, regs.RING + 4 * regs.LAP - 4, regs.FETCHED)}) > 1:
            raise RuntimeError('the copy engine did not copy')

    def __exit__(self, *_):
        for channel, kept in zip(self.channels, self.kept):
            channel.halt()
            for o, v in kept.items():
                channel.write(o, v)
