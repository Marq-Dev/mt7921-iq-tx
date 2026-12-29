#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The program, instruction by instruction, together with the real host code (src/mt7921tx/player.py).

    firmware/emulator.py [--laps 9.25] [--period 6144]           # needs the NDS32 binutils, see build.py

It answers: does every value come out once, in order and on time, and does the program stay out of trouble? Any access outside the
planned addresses, an agent aimed while it works, data for an agent that is not aimed, or a copy engine started while it works raises Bad.

Times are in cycles of the 128 MHz CPU. An instruction takes one cycle, a taken jump more. One store waits for the bus while the program
goes on. The bus times are from recordings of December 25 and 26, 2026, at 80 and 160 MHz. This is a model. It finds mistakes in the
program and in the host code, but it cannot show what the chip really does.
"""
from argparse import ArgumentParser
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile
from unittest import mock

import numpy as np

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1] / 'src')]
import build  # noqa: E402
from mt7921tx import chip as chip_  # noqa: E402
from mt7921tx import engine, player, regs  # noqa: E402

M = 0xffffffff
DATA, RING, DATA_END, LAP = 0x02042000, regs.RING, 0x02058000, regs.LAP
SHARED, SHARED_END, MAIL = regs.SHARED, regs.SHARED + 0x80000, regs.MAILBOX
IQ, TIMER, BUS, AGENT, ENGINES = regs.TONE_DC, regs.TIMER, regs.BUS_CLOCK, regs.AGENT_ADDRESS, (regs.COPY, regs.FETCHER)
INT_EN, START, STOP, FLUSH, CON, SRC, DST, LEN, WRAP, JUMP = (getattr(regs, n) for n in 'INT_EN START STOP FLUSH CON SRC DST LEN WRAP JUMP'.split())
ARM, ARM_WORDS = regs.TX_ARM, range(0x020431c0, 0x020431d0)      # the transmit path's switch, and from where command 11 writes it
BUS_FOUND, OTHERS = 0x2ba09f29, (regs.TONE_CTL, regs.TONE_PATH, regs.TONE_PATH + 0x10000)       # the last: switches of the generator
NAMES = {n: i for i, n in enumerate(['r0', 'r1', 'r2', 'r3', 'r4', 'r5', 'r6', 'r7', 'r8', 'r9', 'r10', 'r15', 'fp', 'gp', 'lp', 'sp'])}
TAKEN, RETURN = 2, 3                                 # more cycles for a taken jump and for ret
RESULT = {'movi': '{1} & M', 'movi55': '{1} & M', 'mov55': 'R[{1}]', 'sethi': '{1} << 12 & M', 'ori': 'R[{1}] | {2}', 'xori': 'R[{1}] ^ {2}',
          'andi': 'R[{1}] & {2}', 'bitci': 'R[{1}] & ~{2} & M', 'bitc': 'R[{1}] & ~R[{2}] & M', 'or': 'R[{1}] | R[{2}]', 'xor': 'R[{1}] ^ R[{2}]',
          'cmovz': 'R[{0}] if R[{2}] else R[{1}]', 'cmovn': 'R[{1}] if R[{2}] else R[{0}]', 'add_slli': 'R[{1}] + (R[{2}] << {3}) & M',
          'and': 'R[{1}] & R[{2}]', 'addi': 'R[{1}] + {2} & M', 'add': 'R[{1}] + R[{2}] & M', 'sub': 'R[{1}] - R[{2}] & M', 'subri': '{2} - R[{1}] & M',
          'sub_slli': 'R[{1}] - (R[{2}] << {3}) & M', 'slli': 'R[{1}] << {2} & M', 'srli': 'R[{1}] >> {2}', 'min': 'min(R[{1}], R[{2}], key=signed)',
          'slt': 'int(R[{1}] < R[{2}])', 'slti': 'int(R[{1}] < ({2} & M))', 'slts': 'int(signed(R[{1}]) < signed(R[{2}]))',
          'sltsi': 'int(signed(R[{1}]) < {2})', 'zeh33': 'R[{1}] & 0xffff', 'bclr': 'R[{1}] & ~(1 << {2}) & M'}
JUMPS = {'beqz': 'not R[{0}]', 'bnez': 'R[{0}]', 'bltz': 'R[{0}] >> 31', 'bgtz': 'signed(R[{0}]) > 0', 'blez': 'signed(R[{0}]) <= 0',
         'beq': 'R[{0}] == R[{1}]', 'bne': 'R[{0}] != R[{1}]', 'j': 'True', 'bgez': 'not R[{0}] >> 31'}


class Bad(Exception):
    pass


def signed(v):
    return v - (1 << 32) if v & 0x80000000 else v


def assemble(source=build.HERE / 'iqtx.S', tools=None):
    """The program for Chip: labels, instructions by address, and the address after each."""
    tools = build.find_tools(tools)

    def tool(name, *args):
        return subprocess.run([tools / (build.PREFIX + name), *args], check=True, capture_output=True, text=True).stdout
    with tempfile.TemporaryDirectory() as d:
        elf = Path(d, 'p.elf')
        build.assemble(source, tools, elf)
        tool('objcopy', '-N', '_SDA_BASE_', elf)     # the linker's own name, which can lie inside an instruction and cut it
        text = tool('objdump', '-d', '--no-show-raw-insn', elf)
    code = {}
    for address, op, rest in re.findall(r'^[ \t]*([0-9a-f]+):[ \t]+(\S+)[ \t]*(.*)$', text, re.M):
        args = []
        for p in re.findall(r'\[[^\]]*\]|[^,\s]+', re.sub(r'<.*?>', '', rest)):
            if place := re.match(r'\[\$(\w+)(?:\s*\+\s*#?(-?(?:0x)?[0-9a-f]+))?\]', p):
                args += [NAMES[place[1]], int(place[2] or '0', 0)]
            else:
                args.append(NAMES.get(p[1:], p) if p[0] == '$' else int(p[1:], 0) if p[0] == '#' else int(p, 16) if p[0] != '[' else p)
        code[int(address, 16)] = op, args
    after = dict(zip(sorted(code), sorted(code)[1:]))
    if any(b - a not in (2, 4) and code[a][0] != 'j' for a, b in after.items()):      # behind a jump there may be free room
        raise Bad('an instruction was not parsed')
    return {n: int(a, 16) for a, n in re.findall(r'^([0-9a-f]+) <([\w.]+)>:', text, re.M)}, code, after


class Engine:
    """One channel of the copy engine."""
    def __init__(self, chip, base):
        self.chip, self.base, self.reg, self.words = chip, base, dict.fromkeys(range(0, 0x30, 4), 0), 0

    def start(self, now):
        r = self.reg
        loops, half = r[CON] & 0x8000, 64 / self.chip.mhz()                    # half a bus clock, in cycles
        if self.words or r[CON] & 0x22000000 != 0x22000000 or r[LEN] < 4:
            raise Bad('the copy engine was started while it works, or is not set up')
        self.until_jump = r[LEN] // 4
        self.words, self.first, self.through = self.until_jump + (r[WRAP] // 4 if loops else 0), now, 0
        self.pace = max((r[CON] >> 5 & 0x3ff) + 1 if r[CON] & 4 else 0, 24) * half

    def next(self):
        return self.first + min(self.words, self.through + 64) * self.pace + 1 if self.words else 1e30

    def copy(self, now):
        """In groups of 64 words, or up to the jump or the end."""
        r, chip = self.reg, self.chip
        ready = min(self.words, int((now - self.first) / self.pace))
        while self.through < ready and (ready == self.words or ready - self.through >= 64):
            n = min(64, (self.until_jump if self.through < self.until_jump else self.words) - self.through)
            chip.arrive(r[DST], [chip.peek(r[SRC] + 4 * i) for i in range(n)], r[CON] & 8)
            self.through, r[SRC], r[DST] = self.through + n, r[SRC] + 4 * n, r[DST] + (0 if r[CON] & 8 else 4 * n)
            if self.through == self.until_jump < self.words:
                r[SRC] = r[JUMP]
        if self.through == self.words:
            self.words = r[LEN] = r[WRAP] = 0


class Chip(chip_.Chip):
    """The chip with the program running, and the clock of the host. To the host code it is mt7921tx.chip.Chip.

    usb: seconds for a lap. fast: how much faster the host's clock is than the chip's.
    away: when the host is stopped, and for how long, in seconds from the moment at which the engine carries the first lap."""
    ask, settle = 32 * 128, 2e-6                     # a register request stops the program (measured). The agent is done so long after its last word (a guess)

    def __init__(self, program, usb=.8e-3, away=(), fast=0.):
        (self.names, self.code, self.after), self.usb_time, self.later, self.away, self.fast = program, usb, list(away), [], fast
        self.area, self.agent_ready, self.laps, self.paths = (0, 0), False, self, mock.Mock(free=lambda: True)
        # Every store at the end of a row of nops, and how many of them the program may skip
        length = {'timed_store_': 26, 'play_iq_store': 40, 'play_tones_store': 40, 'one_lap_store': 18, 'loop_store': 18}
        self.rows = {a: n for name, a in self.names.items() for start, n in length.items() if name.startswith(start)}
        self.R, self.cycle, self.pc, self.blocks = [0] * 16, 1000., self.names['wait_command'], {}
        self.R[NAMES['fp']] = MAIL
        exactly = {self.names['play_iq_row'], self.names['play_tones_row']}
        self.calls = {self.after[at] for at, (op, args) in self.code.items() if op == 'jal' or (op == 'j' and args[-1] in exactly)}
        self.data = [i * 0x01230123 & 0x0fff4fff for i in range((DATA_END - DATA) // 4)]
        self.shared = [0x0bad0bad] * ((SHARED_END - SHARED) // 4)
        self.memory = {**dict.fromkeys((*range(MAIL, MAIL + 0x400, 4), *OTHERS, IQ, 0x74000008), 0), BUS: BUS_FOUND,
                       MAIL: 0x41495242, MAIL + 0x1c: 1, MAIL + 0xbc: 0x5a17c0de}
        self.engines = [Engine(self, base) for base in ENGINES]
        self.aimed, self.left, self.ready, self.aims = 0, 0, 0., []
        self.free, self.waiting, self.event, self.host = 0., 0., 1e30, 1000.   # bus free, the waiting store on its way, next group of words, host's time
        self.playing, self.out, self.when, self.copied, self.margin, self.switched, self.into = False, [], [], 0, 1 << 30, [], IQ

    # The bus
    def mhz(self):
        return 960 / ((self.memory[BUS] >> 2 & 63) + 2)

    def cost(self, address, load):
        """In bus clocks, and for the radio's registers a part that does not follow the bus clock."""
        if address >> 16 == 0x8308:
            clocks, more = (20.1, 15.9) if load else (12.1, 11.2)
        else:
            clocks, more = {0x5400: (14, 42.5), 0x8001: (9, 27), 0x0040: (10, 22)}.get(address >> 16, (30, 40))[load], 0
        return clocks * 128 / self.mhz() + more

    def done(self, now):
        return not self.left and now >= self.ready

    def place(self, a):
        if DATA <= a < DATA_END and not a & 3:
            return self.data, a - DATA >> 2
        if SHARED <= a < SHARED_END and not a & 3:
            return self.shared, a - SHARED >> 2
        for e in self.engines:
            if 0 <= a - e.base < 0x30:
                return e.reg, a - e.base
        if a in self.memory or (a >> 28 == 8 and self.pc < self.names['play_iq']):  # the host's own lists of registers
            self.memory.setdefault(a, 0)
            return self.memory, a
        raise Bad(f'{a:#x} at {self.pc:#x}')

    def peek(self, a):
        if a == AGENT + 8:
            return 0x25 if self.done(self.cycle) else 4
        if a == TIMER:
            return int(self.cycle) // 128 & M
        if a in (ENGINES[0] + START, ENGINES[1] + START):
            return int(self.engines[a == ENGINES[1] + START].words > 0)
        where, at = self.place(a)
        return where[at]

    def poke(self, a, v, now):
        if a in (AGENT, AGENT + 4):
            if not self.done(now):
                raise Bad('the agent was aimed while it works')
            if a == AGENT:
                self.aimed = v
            else:
                self.left = v
                self.aims.append((now, self.aimed))
            return
        where, at = self.place(a)
        if where is self.data or where is self.shared or where is self.memory:
            where[at] = v
            return
        e = self.engines[where is self.engines[1].reg]
        if at == START and v & 1:
            e.start(now)
            self.event = min(self.event, e.next())
        elif at not in (START, STOP, FLUSH):
            if e.words and at:
                raise Bad('the copy engine was set up while it works')
            where[at] = v

    def arrive(self, target, words, fixed):
        """From the copy engine. margin: words that had been played before they were replaced, more than needed."""
        if self.playing and RING <= target < DATA_END:
            self.copied += len(words)
            self.margin = min(self.margin, len(self.out) - self.copied)
        if fixed and DATA <= target < DATA_END:
            return                                   # measured: with a fixed target nothing arrives in data memory
        for i, w in enumerate(words):
            self.poke(target + (0 if fixed else 4 * i), w, self.cycle)

    # The processor
    def cpu_store(self, a, v, now):
        if DATA <= a < RING:
            self.data[a - DATA >> 2] = v
            return now
        if RING <= a < DATA_END:
            raise Bad(f'the program writes into the ring at {self.pc:#x}')
        begin, before = max(now, self.free), self.waiting
        self.free, self.waiting = begin + self.cost(a, False), begin
        if a == IQ:
            self.memory[a] = v
        else:
            self.poke(a, v, begin)
        if a == ARM:
            self.switched.append((v, begin))
        self.playing &= a != OTHERS[0] or (a == self.into and v != 0)      # 0 there: the generator goes off
        if a == self.into and self.playing:
            self.out.append(v)
            self.when.append(begin)
        return max(now, before)

    def cpu_load(self, a, now):
        if DATA <= a < DATA_END:
            return self.data[a - DATA >> 2], now
        self.free = end = max(now, self.free) + self.cost(a, True)
        return int(end) // 128 if a == TIMER else self.peek(a), end

    def block(self, pc):
        """Everything up to the next jump, as a Python function."""
        lines, space = [' if c >= S.event: S.advance(c)'], {'M': M, 'signed': signed, 'NEAR': range(RING, DATA_END)}
        while True:
            (op, a), after = self.code[pc], self.after.get(pc)
            lines.append(' c += 1')
            if op in RESULT:
                lines.append(f' R[{a[0]}] = ' + RESULT[op].format(*a))
            elif op == 'lwi.bi':
                lines.append(f' a = R[{a[1]}]; R[{a[0]}] = S.data[(a if a in NEAR else S.outside(a)) - {DATA} >> 2]; R[{a[1]}] = a + {a[3]}')
            elif op in ('lwi', 'lwi450'):
                lines.append(f' S.pc = {pc}; R[{a[0]}], c = S.cpu_load(R[{a[1]}] + {a[2]} & M, c)')
            elif op in ('swi', 'swi450'):
                lines.append(f' S.pc = {pc}; c = S.cpu_store(R[{a[1]}] + {a[2]} & M, R[{a[0]}], c)')
            elif op == 'swi.bi':
                lines.append(f' S.pc = {pc}; c = S.cpu_store(R[{a[1]}], R[{a[0]}], c); R[{a[1]}] += {a[3]}')
            elif op == 'mfsr':
                lines.append(f' R[{a[0]}] = ' + {'$pfmc0': 'int(c) & M', '$msc_cfg': '4', '$psw': '0'}[a[1].lower()])
            elif op in JUMPS:
                lines += [f' if {JUMPS[op].format(*a)}: S.cycle = c + {TAKEN}; return {a[-1]}', f' S.cycle = c; return {after}']
                break
            elif op == 'jal':
                lines.append(f' R[{NAMES["lp"]}] = {after}; S.cycle = c + {TAKEN}; return {a[-1]}')
                break
            elif op == 'ret':
                lines.append(f' S.cycle = c + {RETURN}; return S.row(R[{a[0]}])')
                break
            elif op not in ('nop', 'nop16', 'mtsr', 'isb', 'dsb'):
                raise Bad(f'{op} at {pc:#x} is not modelled')
            pc = after
        exec('def f(S):\n R, c = S.R, S.cycle\n' + '\n'.join(lines), space)
        return space['f']

    def outside(self, a):
        if a in ARM_WORDS:
            return a
        raise Bad(f'a value from {a:#x}')

    def row(self, to):
        """The program waits by a jump into a row of nops. Only the rows for bursts and what jal calls also go back like that."""
        if to in self.calls:
            return to
        store = self.R[NAMES['fp']]
        if store not in self.rows or not 0 <= store - to <= 4 * self.rows[store] or to & 3:
            raise Bad(f'jump to {to:#x}')
        return to

    def advance(self, now):
        for e in self.engines:
            if e.words:
                e.copy(now)
        self.event = min(e.next() for e in self.engines)

    def go(self, until):
        idle, command = self.names['wait_command'], MAIL + regs.MB_COMMAND
        while self.cycle < until:
            if self.pc == idle:
                if not self.memory[command]:
                    self.cycle = until
                    self.advance(until)
                    return
                if self.memory[command] in (8, 10, 12, 13):
                    self.playing, self.out, self.when, self.copied, self.margin = True, [], [], 0, 1 << 30
                    self.into = OTHERS[0] if self.memory[command] == 13 or (self.memory[command] == 12 and self.memory[MAIL + regs.MB_LOOP_TONE]) else IQ
            if self.pc not in self.blocks:
                self.blocks[self.pc] = self.block(self.pc)
            self.pc = self.blocks[self.pc](self)

    # The host
    def monotonic(self):
        self.sleep(3e-6)
        return self.host / 128e6 * (1 + self.fast)

    def sleep(self, seconds):
        self.host += seconds * 128e6
        while self.away and self.host / 128e6 >= self.away[0][0]:
            self.host += self.away.pop(0)[1] * 128e6
        self.go(self.host)

    def asked(self, words):
        self.sleep(130e-6 + words * .3e-6)
        self.cycle += self.ask

    def read_block(self, address, count):
        self.asked(count)
        return [self.peek(address + 4 * i) for i in range(count)]

    def write_block(self, address, words):
        self.asked(len(words))
        for i, w in enumerate(words):
            self.poke(address + 4 * i, w & M, self.cycle)

    def load(self, address, data):
        """Before anything plays."""
        if not self.area[0] <= address <= address + len(data) <= self.area[1] or not self.done(self.cycle):
            raise Bad('outside the area, or the agent is not done')
        self.sleep(len(data) / 100e6)
        for i, w in enumerate(struct.unpack(f'<{len(data) // 4}I', data)):
            self.poke(address + 4 * i, w, self.cycle)
        self.away = [(self.host / 128e6 + a, b) for a, b in self.later]

    def send(self, data, when=None, clock=None):
        """A lap over USB, to wherever the program has aimed the agent. It has only one clock."""
        for k in range(0, len(data), 2048):
            if when:
                self.sleep(max(0, when[k // 2048 * len(when) // -(-len(data) // 2048)] - self.monotonic()))
            self.sleep(self.usb_time * 2048 / len(data))
            if self.left < 2048:
                raise Bad(f'data for an agent that is not aimed, {len(self.out)} played')
            for i, w in enumerate(struct.unpack('<512I', data[k:k + 2048])):
                self.poke(self.aimed + 4 * i, w, self.cycle)
            self.aimed, self.left = self.aimed + 2048, self.left - 2048
        self.ready = self.host + self.settle * 128e6
        self.sleep(60e-6)

    def slowest(self):
        return []


def play(chip, signal, period=player.USUAL, **options):
    """player.play on this chip and with its time, the generator off."""
    real = mock.Mock(clock=chip.monotonic, wait=lambda clock, at: chip.sleep(max(0, at - clock())))
    with mock.patch.object(player, 'time', chip), mock.patch.object(chip_, 'time', chip), mock.patch.object(engine, 'time', chip):
        return player.play(chip, signal, period, real=real, **options)


def noise(laps, bit=regs.MARK_IQ):
    """Random I/Q values, marked."""
    count = int(laps * LAP) // player.CHUNK * player.CHUNK
    i, q = np.random.default_rng(5).integers(-500, 500, (2, count)) & 0xfff
    return player.mark((i | q << 16).astype(np.uint32), bit)


def lateness(chip, period):
    """How many cycles each value was late, against the middle one."""
    late = np.array(chip.when) - np.arange(len(chip.when)) * period / 256
    return late - np.median(late)


def main():
    p = ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('source', type=Path, nargs='?', default=build.HERE / 'iqtx.S')
    p.add_argument('--laps', type=float, default=9.25)
    p.add_argument('--period', type=int, default=player.USUAL, help='1/256 of a CPU cycle from one value to the next, %(default)s if not given')
    p.add_argument('--tools', type=Path, help='folder with the NDS32 binutils')
    a = p.parse_args()
    chip = Chip(assemble(a.source, a.tools))
    got, words = play(chip, player.Words(noise(a.laps)), a.period), noise(a.laps) & ~np.uint32(regs.MARK_IQ)
    late = lateness(chip, a.period)[:got['played']]
    print(f"{got['played']} of {got['count']} values played, end: {got['end']}, fault: {got['fault']}")
    print(f"in order: {chip.out[:got['played']] == words.tolist()}")
    print(f'cycles late, from the second lap on: {late[LAP:].max():.1f} at most, {-late[LAP:].min():.1f} early at most, '
          f'{(abs(late[LAP:]) > .6).mean() * 100:.2f} % off by more than half a cycle')


if __name__ == '__main__':
    main()
