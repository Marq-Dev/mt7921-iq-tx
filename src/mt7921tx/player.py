# SPDX-License-Identifier: BSD-3-Clause-Clear
# Copyright (c) 2026 unstablerobotgf (waybeam-sdr, mediatek/driver/sdr_stream.c): the ring, its marks, the limits and the mailbox
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Play words with the program on the chip and keep it fed over USB (docs/direct-iq.md).

A ring of 20,480 words, one lap, lies in the chip's data RAM. The program writes them to the PHY on the CPU's own clock. The next laps
wait in shared memory, and the program copies each one into the ring at the right moment. This side only sends laps to the
download agent, which the program has aimed by then.

Every register request over USB stops the program for about 32 us, bulk data does not (measured). So nothing is asked during a play:
where it is follows from the time, and both clocks are compared beforehand.

The program ends by itself: when everything is played, when the ring runs empty (17 ms at most after this side stops), or when it falls
behind. It then switches the generator off and puts the registers back that are listed for it.
"""
from contextlib import contextmanager
import gc
import math
import time

import numpy as np

from . import engine, generator, regs
from .realtime import Notes, lock_memory

CHUNK = 2560                                         # words. A play has a multiple of these
LAPS = 3, 5                                          # laps in shared memory. Odd, so that an old one never looks like a new one
HEAD = 160                                           # words from a block's start until the program has aimed the agent, with AIMED on top
AIMED = .0003                                        # seconds
CLEAR, APART = 60e-6, 130e-6                         # seconds after and before a block's start in which no piece is sent
EACH, PIECES = 8e-5, 20                              # seconds from piece to piece, at least. Pieces of a lap if they are spread
DRIFT, COMPARED = 50e-6, 10e-6                       # how far the two clocks may differ: not compared, and compared
LONG, LONGEST = 5., 65.                              # seconds. From LONG on they have to be compared. More than LONGEST wasn't tried
OVER = .005                                          # seconds after the end before anything is asked
BEHIND = .1                                          # seconds that the program may be behind before it gives up
ENDLESS, UNSET = 1 << 30, 0xffffffff
USUAL = 24 * 256                                     # 5.33 million values per second. The timing tables are for this one
# Shortest period with the bus at 160 MHz, and the longest at which iqtx aims the download agent before a lap can arrive. From 25 cycles on it comes
# too early (seen in firmware/emulator.py), and data for an agent that is not aimed hangs the chip
FASTEST, SLOWEST = 5462, USUAL
ENDS = {1: 'everything played', 3: 'too late', 4: 'ring empty', 5: 'refused'}
# When the program switches the transmit path on: this many CPU cycles, modulo 8, after the place of the values. The wrong moment makes
# a start noisy (found by waybeam-sdr, 1e2fdf4). Measured here at 24 cycles per value: 4 was clean in 10 of 10 starts, 0 noisy in 14 of 14
MOMENT = 4


def mark(words, bit=regs.MARK_IQ):
    """Words with the bit that tells the laps apart, in place."""
    words &= ~np.uint32(bit)
    words |= (np.arange(len(words)) // regs.LAP % 2 * bit).astype(np.uint32)
    return words


class Words:
    """A play whose words are all there before it starts: whole chunks, already marked."""
    endless, bit = False, regs.MARK_IQ

    def __init__(self, words):
        self.words = np.ascontiguousarray(words, '<u4')
        if not len(self.words) or len(self.words) % CHUNK:
            raise ValueError('not whole chunks')
        self.sum, piece = 0, 100 * regs.LAP
        for a in range(0, len(self.words), piece):
            w = self.words[a:a + piece]
            if not self.allowed(w) or ((w & self.bit != 0) != (np.arange(len(w)) // regs.LAP % 2 == 1)).any():
                raise ValueError('outside the limits, or a wrong mark')
            self.sum += int((w & ~np.uint32(self.bit)).sum(dtype=np.uint64))
        self.count, self.bytes = len(self.words), memoryview(self.words).cast('B')
        self.most, self.at = -(-self.count // regs.LAP), 0
        self.last = bytes(self.bytes[4 * (self.count // regs.LAP * regs.LAP):]).ljust(4 * regs.LAP, b'\0')

    @staticmethod
    def allowed(words):
        """The generator adds 1024 to I. So with I from -2048 to 1024 it never gets beyond 2048."""
        i, q = words & 0xfff, words >> 16
        return not ((words & 0xf000b000).any() or ((i > 1024) & (i < 2048)).any() or ((q > 1024) & (q < 3072)).any())

    def first(self, laps):
        self.at = min(self.most, laps)
        return bytes(self.bytes[:4 * laps * regs.LAP])

    def lap(self):
        if self.at == self.most:
            return None
        self.at += 1
        return self.bytes[4 * regs.LAP * (self.at - 1):4 * regs.LAP * self.at] if self.at * regs.LAP <= self.count else self.last

    def total(self, _):
        return self.sum & 0xffffffff

    def memory(self):
        return [self.words]


def compare(chip, clock, seconds=5., reads=400):
    """How fast the chip's clock runs, seen from this one: 1 if they are the same. Good to a few tenths of a millionth.

    The chip's timer was read somewhere between question and answer, so every read narrows down how far the clocks are apart."""
    def both():
        least, most, begin = -math.inf, math.inf, clock()
        first = chip.read(regs.TIMER)
        for _ in range(reads):
            a = clock()
            ticks = (chip.read(regs.TIMER) - first & 0xffffffff) / 1e6
            least, most = max(least, ticks - (clock() - begin)), min(most, ticks + 1e-6 - (a - begin))
        middle = (clock() - begin) / 2
        return begin + middle, first, middle + (least + most) / 2    # this clock, and the chip's at that time: first and so many seconds
    a, first, more = both()
    time.sleep(seconds)
    b, last, later = both()
    ratio = ((last - first & 0xffffffff) / 1e6 + later - more) / (b - a)
    if abs(ratio - 1) > 2 * DRIFT:
        raise RuntimeError(f"the two clocks don't belong together: {ratio}")
    return ratio


def moments(at, block, near):
    """When to send the pieces of a lap: from `at` on, but not while a block (of so many seconds) starts, or just before.

    near(t): the chip's time then. They end before the block that aims for the next lap, the fourth after the one in which they begin."""
    room = 4 * block - AIMED - 1.5e-4 - 5 * CLEAR
    apart = min(APART, (room - PIECES * EACH) / 5)
    out, every = [], (room - 5 * apart) / PIECES
    for _ in range(PIECES):
        while not CLEAR <= near(at) % block <= block - apart:
            at += 5e-6
        out.append(at)
        at += every
    return out


def _feed(chip, signal, data, period, real, carry, laps, pace, check, tones, place, lag, spread, quiet):
    """Fill the shared memory with `data`, start, keep it full. See `play` for the options."""
    box, rate, lap_size = regs.MAILBOX, regs.TICKS / period, regs.LAP
    count = laps * lap_size if signal.endless else signal.count
    limit = signal.most * lap_size * period / regs.TICKS + .1
    if not FASTEST <= period <= SLOWEST or limit > LONGEST or laps not in LAPS:
        raise ValueError('outside the limits')
    if (signal.endless or count / rate > LONG) and not pace:
        raise ValueError('a long play needs the clocks compared')
    chip.write_block(box + regs.MB_PLAYED, [0] * 12)
    chip.write_block(box + regs.MB_REARM, [0, 0, 0, 0, period, ENDLESS if signal.endless else count, round(BEHIND * 1e6),
                                           regs.BLOCK if signal.endless else 0])
    chip.write(box + regs.MB_MARK, regs.MARK_TONES if tones else regs.MARK_IQ)
    chip.write_block(box + regs.MB_BUS_NOTES, [UNSET] * 8 + [place, UNSET])
    chip.write(box + regs.MB_MORE_CYCLES, regs.BLOCK * period // 256)
    # All memory is asked for before the start, see Notes
    times, done, first = Notes(signal.most + 1, 3), chip.read(box + regs.MB_DONE), min(count, laps * lap_size)
    pace, drift = (pace, COMPARED) if pace else (1., DRIFT)
    chip.write_block(box + regs.MB_SHARED_END, [regs.SHARED + 4 * laps * lap_size, ENDLESS if signal.endless else -(-(count - first) // lap_size),
                                                regs.AGENT_STATE if check else 0, UNSET])
    chip.load(regs.SHARED, data)
    carry()
    clock, block = real.clock, regs.BLOCK
    chip.write(box + regs.MB_COMMAND, regs.CMD_PLAY_TONES if tones else regs.CMD_PLAY_IQ)
    start, error, lowest, ended, crossed, at_lap = clock(), None, first, 0., 0, first
    try:
        while (part := signal.lap()) is not None:
            # The program aims the agent in the first block that starts after the place in shared memory is free and the load before
            # has ended. The data comes a little later, by the clock. The times here are the chip's, in seconds since the start
            count = max(count, at_lap + lap_size) if signal.endless else count
            free = (at_lap - laps * lap_size) // block + 1
            n = max(free, int((ended * (1 + drift) + AIMED) * rate / block) + 1)
            at = ((n * block + HEAD) / rate * (1 + drift) + AIMED) / pace
            if spread:                               # less time is left over than drift adds in a minute, but lag is known
                n, at = max(free, int((ended - lag(ended) + AIMED) * rate / block) + 1), 0.
            if lag:
                middle = (n + 1) * block / rate
                at = max(at, (middle + lag(middle) + CLEAR) / pace)
            if quiet is not None:
                at = (math.ceil((at * pace * rate - quiet) / lap_size) * lap_size + quiet) / rate / pace
            real.wait(clock, start + at)
            now = (clock() - start) * pace
            if now * rate > at_lap - lap_size + block:                # its copy has begun. Soon the ring is empty and the program ends,
                raise RuntimeError(f'fell behind after {now:.3f} s')  # and data that comes after that hangs the chip
            when = [start + t / pace for t in moments((clock() - start) * pace, block / rate, lambda t: t - lag(t))] if spread else None
            chip.laps.send(part, when, clock)
            ended = (clock() - start) * pace
            times.add(at, now - at, ended - now)
            if lag and not spread:
                crossed += int((now - lag(now)) * rate / block) != int((ended - lag(ended)) * rate / block)
            lowest = min(lowest, at_lap - lap_size + block - ended * rate)
            at_lap += lap_size
    except (OSError, RuntimeError) as e:             # the ring runs empty, which ends it
        error = repr(e)
    over = clock() - start + 2 * laps * lap_size / rate if error else count / rate * (1 + drift) / pace + OVER
    while (left := start + over - clock()) > 0:
        time.sleep(min(left, .01))
    try:
        chip.read(box + regs.MB_DONE)
    except OSError as e:
        raise OSError(f'no answer after the play: {e!r}. Fed until {ended:.3f} s, at least {lowest / rate * 1e3:.1f} ms ahead, {error}') from e
    while chip.read(box + regs.MB_DONE) != done + 1 or chip.read(box + regs.MB_CANARY) != regs.CANARY:
        if clock() - start > limit + 1:
            raise RuntimeError(f'the program did not end, step {chip.read(box + regs.MB_PHASE):#x}, {error}')
    if signal.endless and not error and chip.read(regs.AGENT_STATE) & 0xff != regs.AGENT_DONE:
        # The program had aimed the agent for one more lap. An agent like that must not be aimed again, so it gets one
        chip.laps.send(signal.bytes)
        end = clock() + .1
        while chip.read(regs.AGENT_STATE) & 0xff != regs.AGENT_DONE:
            if clock() > end:
                raise RuntimeError('the download agent did not finish')
    got = {k: chip.read(box + a) for k, a in (('played', regs.MB_PLAYED), ('elapsed_us', regs.MB_ELAPSED_US), ('end', regs.MB_END),
                                              ('late', regs.MB_LATE), ('worst', regs.MB_WORST), ('sum', regs.MB_SUM))}
    got['end'] = ENDS.get(got['end'], got['end'])
    *notes, _, first_cycle = chip.read_block(box + regs.MB_BUS_NOTES, 10)
    got['bus_read_cycles'] = [round(a / b, 2) if b else None for a, b in zip(notes[::2], notes[1::2])]
    got.update(count=count, agent_not_done=chip.read(box + regs.MB_AGENT_BUSY), first_cycle=first_cycle, feed_error=error,
               least_ahead_ms=round(lowest / rate * 1e3, 2), clock_ppm=round((pace - 1) * 1e6, 1))
    if lag:
        got['loads_over_a_block_start'] = crossed
    got['latest_ms'], got['longest_load_ms'] = ([[round(t[0], 3), round(t[k] * 1e3, 2)] for t in sorted(times.rows(), key=lambda t: -t[k])[:4]] for k in (1, 2))
    return got


@contextmanager
def _fast_bus(chip):
    """The CPU's bus at 160 MHz instead of 80, as on an MT7922 under its vendor firmware. The program puts it back itself, this side makes sure."""
    def now():
        return chip.registers([(regs.BUS_CLOCK, 0, 0)])[0][0]
    found, fast = now(), regs.BUS_MHZ[160] << 2
    if found & regs.BUS_FIELD != regs.BUS_MHZ[80] << 2:
        raise RuntimeError(f'not the usual bus clock: {found:#x}')
    chip.registers([(regs.BUS_CLOCK, regs.BUS_FIELD, fast)])
    try:
        if (got := now()) != found & ~regs.BUS_FIELD | fast:
            raise RuntimeError(f'the bus clock did not take the setting: {got:#x}')
        yield found
    finally:
        if now() != found:
            chip.registers([(regs.BUS_CLOCK, regs.BUS_FIELD, found & regs.BUS_FIELD)])


def play(chip, signal, period=USUAL, power=None, *, real, laps=5, pace=None, check=False, tones=False, place=1, moment=MOMENT,
         lag=None, spread=False, quiet=None, step=None):
    """One play. Without `power` the generator stays off, and everything else is the same. Returns the program's and the feeder's notes,
    first of all `fault`: what went wrong, or None.

    signal  Words, or a stream.Source, which has no fixed length
    period  time from one value to the next, in 1/256 cycles of the 128 MHz CPU clock
    power   0 to 80, about 0.13 dB per step
    real    realtime.scheduler()
    laps    how much the shared memory holds
    pace    from `compare`. Needed for more than 5 s and for a Source
    check   let the program look at the agent's state before it aims it. At 6 million values per second that makes some 25 of them late
    tones   the words go to TONE_CTL: a frequency and a level each (tones.py)
    place   the first value's CPU cycle modulo 8, plus 1. 0 for any
    moment  when the program switches the transmit path on, see MOMENT. None: this side does it, at any moment
    lag     how many seconds the chip's clock is behind after so many seconds (stream.Behind). Loads then keep away from the starts of
            the program's blocks, where a store waits up to 0.3 us for data that comes in over USB
    spread  send each lap in 20 pieces over most of a lap's time. All at once takes 0.35 ms, and for that time the error is 2 dB larger
            (measured with a 5 MHz wide 5G signal). Needs lag
    quiet   a place in a lap that a load waits for. For plays up to about a second
    step    the copy engine's exact pace, see engine.limiter"""
    if not chip.running():
        raise RuntimeError('the program is not running')
    if (spread and not lag) or (moment is not None and not place):
        raise ValueError('spread needs lag, and moment a place')
    if signal.endless and not pace:
        raise ValueError('a source needs the clocks compared before')
    box = regs.MAILBOX

    def arm():
        chip.write(box + regs.MB_PLACE, place)
        chip.write(box + regs.MB_ARM_OFFSET, moment + 1)
        chip.run(regs.CMD_ARM, 1, .001)
    chip.area = regs.SHARED, regs.SHARED + 4 * laps * regs.LAP
    chip.registers([(a, 0, 0x3840) for a in regs.CLOCK_GATES])       # else the generator's registers do not answer
    before, errors, mac = generator.find_idle(chip), [], chip.read(regs.MAC_CTRL)
    if not signal.endless and signal.count / regs.TICKS * period > LONG and not pace:
        pace = compare(chip, real.clock)
    memory, data, forced = signal.memory(), signal.first(laps), False
    gc.collect()
    gc.disable()                                     # a collection would be a pause
    held = [lock_memory(m) for m in memory]
    chip.laps.steps = Notes(signal.most + 2, 4)
    try:
        real_time = real.start()
        with _fast_bus(chip) as bus:
            try:
                chip.at_the_end([*generator.ending(before), (regs.BUS_CLOCK, bus), *generator.PULSE])
                if power is not None:
                    chip.write(regs.MAC_CTRL, mac | regs.MAC_RX_OFF)       # its receiver would take the radio from the generator
                    if forced := not chip.paths.free():
                        chip.paths.hold()
                    # It holds the first value until the program begins. A zero there is a strong carrier, as the generator adds 1024 to I
                    first = 0 if tones else int.from_bytes(data[:4], 'little') & ~regs.MARK_IQ
                    generator.begin(chip, first, power, arm if moment is not None else None, tones)
                    if forced:
                        chip.paths.ask(regs.PATH_SENDING)
                with engine.Carrier(chip, engine.limiter(period, 160, step)) as carry:
                    got = _feed(chip, signal, data, period, real, carry, laps, pace, check, tones, place, lag, spread, quiet)
            finally:                                 # the generator goes off whatever fails here
                if forced:
                    try:
                        chip.paths.ask(regs.PATH_STANDBY)
                    except (OSError, RuntimeError) as e:
                        errors.append(repr(e))
                errors += generator.restore(chip, before)
                chip.write(regs.MAC_CTRL, mac)
    finally:
        real.stop()
        for m in memory:
            lock_memory(m, False)
        gc.enable()
    got['sum_right'] = got.pop('sum') == signal.total(got['played'])
    if power is not None and moment is not None:
        late, cycle, first = (chip.read(box + a) for a in (regs.MB_ARM_LATE, regs.MB_ARM_CYCLE, regs.MB_FIRST))
        got['armed_at'] = None if late else (cycle - first) % 8
    got = {**got, 'values_per_second': round(got['played'] / got['elapsed_us'] * 1e6) if got['elapsed_us'] else 0, 'period': period, 'power': power,
           'forced_paths': forced, 'real_time': real_time, 'memory_locked': all(held), 'slowest_loads_ms': chip.laps.slowest(),
           'restore_errors': errors, **generator.check(chip, before)}
    fault = None
    if got['end'] != ENDS[4 if signal.endless else 1] or got['feed_error']:
        fault = f"it ended early: {got['end']}, {got['feed_error']}"
    elif not got['sum_right']:
        fault = 'not every word arrived as it was sent'
    elif not got['generator_off'] or errors or got['not_restored']:
        fault = f"not everything is as before: generator off: {got['generator_off']}, {errors}, {got['not_restored']}"
    return {'fault': fault, **got}
