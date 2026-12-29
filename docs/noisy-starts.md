# Noisy starts

The same signal, played twice, can come out with 9 dB more noise the second time. The difference is one register write. Its CPU cycle, modulo 8, decides whether the whole play is clean or noisy. A program that makes this write at the right cycle gets a clean start every time.

> [!NOTE]
> Waybeam-sdr found and published the cause on December 26, 2026, on another MT7921 ([`mediatek/FINDINGS.md`, commit 1e2fdf4](https://github.com/snokvist/waybeam-sdr/tree/1e2fdf4ae5a63bacb182933d3e2b4f050247496b/mediatek)). This page describes the symptom as we had met it, and our confirmation with a different program and adapter.

## The symptom

- Starts at 24 CPU cycles per value fall into two groups with nothing between them. Beside a test signal the noise was 23.6 to 24.3 dB below it in one group and 21.3 to 21.5 dB in the other. In short test starts it was 35 to 37 dB below the signal, or 26 to 27 dB.
- A start keeps its kind until it ends, for a minute if need be.
- After some loads of the program every start is clean. We saw that in 11 of 38 loads. After the others about half of the starts are noisy, in no order.
- No status register, bus timing or time stamp that we recorded tells the two kinds apart.

## What the noise looks like

The noise is not random in amplitude. In a noisy start a short pulse of about 45 steps appears at some of the values where the I word crosses the generator's zero from below. This zero is the word −1,024, because the hardware adds 1,024. All bits of the sum change there at once. The pulse came at 19 % of these crossings in one start, at 24 % and 76 % in others. A constant value, silence, and signals in Q alone stay clean.

That is what a register looks like whose bits are taken over at slightly different moments (inferred).

## Telling them apart

[`examples/loopback.py`](../examples/README.md#play-record-and-compare) and `mt7921tx compare --null` look for this pulse in a recording. They print its average over all upward crossings as `pulse_steps`. A noisy start should give 8 to 34 steps (45 steps at 19 to 76 % of the crossings, calculated). Everything above 4 counts as noisy, and `loopback.py` then says so in the field `start`.

A clean start of 5 s on our adapter gave 0.2 steps. In calculated recordings of both kinds the tool found the right one each time. It has not met a real noisy start yet.

## The cause

Writing `0x111f1f01` to `0x830ad4d0` arms the transmit path. Waybeam-sdr's explanation, an inference from its measurements: this write also starts a clock in the radio part, at half of the bus rate, and I/Q values cross to that clock without a synchronizer. The CPU runs at 128 MHz and the bus at 160 MHz. So 4 CPU cycles are 5 bus cycles, which is the other edge of the half-rate clock, and 8 CPU cycles are the same edge again. Moving the write by 4 cycles turned noisy into clean and back in 80 of 80 cases there, by 8 cycles never.

A host that makes this write over USB hits a random cycle. That explains the coin toss.

## Our confirmation

Measured on December 28, 2026, EDUP EP-AX1672, 2476 MHz, 24 CPU cycles per value, bus at 160 MHz, over a cable. The program makes the write itself (mailbox command 11), at one of eight moments relative to the first value. The write and the values pass through the same instructions, so their distance in the program is exact.

Six loads of the program, 72 starts of 3.8 ms, moments in random order. `X` is noisy, `.` is clean:

| Loads | Moments 0 to 7 |
|---|---|
| 1, 3 and 4 | `X . X X . X . .` |
| 2, 5 and 6 | `. . . . . . . .` |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/starts-dark.png">
  <img alt="Noise beside the signal in 72 starts against the moment of the write. In three loads the moments 0, 2, 3 and 5 give minus 26 to minus 27 dB and the others minus 35 to minus 37 dB. In three other loads all moments give minus 36 to minus 37 dB." src="images/starts-light.png">
</picture>

The noise just beside the signal in each of the 72 starts, against the signal itself, as the receiver saw it. This is not the error inside the signal, which is larger. The numbers are in [`starts.csv`](../data/starts.csv).

- The receiver and the adapter's own second port agreed in 48 of 48 starts ([how the adapter hears itself](receive-and-transmit.md#listening-to-yourself)).
- In seven loads that have noisy starts, moment 4 was clean in 10 of 10 starts and moment 0 noisy in 14 of 14.
- After six more loads, each followed directly by a 5G signal at moment 4, 99.1 to 99.7 % of the blocks were right. No search for a good start was needed.

Moment 4 is the default of this repository (`MOMENT` in [`player.py`](../src/mt7921tx/player.py)). `mt7921tx play --moment 0` to `--moment 7` choose another one, which is the test for a new board.

Our numbering differs from that of waybeam-sdr, whose clean moment is 1. The numbers count from different instructions. Both projects found by trial which one is clean, because counting instructions was not exact enough.

## Limits

- It helps only at a multiple of 8 CPU cycles per value. That is 5.33 million values per second, the default. At 6.0 million values per second (21.33 cycles) the values walk through all eight places. A load with noisy starts then has them at every moment (calculated from the explanation, not measured).
- By the explanation there are four patterns of clean moments. Moment 4 is clean in all of them. We saw one in full, waybeam-sdr saw others.
- One of our 38 loads was noisy in all of its 24 starts, 10 of them less than the rest. In such a load no moment may help. Loading the program again does.
- The order of the register writes matters, too. When the path was armed last, 3 μs before the first value, the receiver heard a normal start but the second port heard nothing.
- The tone generator's step word has a noise problem of its own, which the moment does not cure. See [tone hopping](tone-hopping.md#noisy-loads).

## Open questions

- Does the same moment work on a Flipper One and on other boards? The [board report](../.github/ISSUE_TEMPLATE/board-report.yml) asks for it.
- With the bus at its usual 80 MHz, waybeam-sdr saw noisy and clean loads that no moment changes. The cause is open.
- The noise rises slowly during a minute. We do not know why.
