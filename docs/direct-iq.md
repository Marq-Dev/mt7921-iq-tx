# Direct I/Q samples

The PHY of the MT7921 has a tone generator for factory tests. One of its registers holds a constant, 12 bits of I and 12 bits of Q, and the digital-to-analog converter puts out that constant. Written often enough, the register is a transmit path for arbitrary samples. The open program in [`firmware/`](../firmware) writes it up to 6 million times per second, paced by the CPU's cycle counter and fed over USB.

This page explains the path, the order of register writes, the timing and the limits. All measured statements are for one adapter, an EDUP EP-AX1672, over a cable with 36 dB of attenuation. [Results](results.md) has the numbers for whole signals, and [registers](registers.md) has every address.

> [!NOTE]
> We were not the first to publish this register. [Related work](related-work.md) says who found what.

## The path of a sample

```mermaid
flowchart LR
    host["Host<br/>I/Q file or live stream"] -->|USB bulk| shared["Capture memory<br/>3 or 5 laps of 80 KiB"]
    shared -->|copy engine| ring["Ring in data RAM<br/>20,480 values"]
    ring -->|"one store per value<br/>at a set CPU cycle"| reg["Tone generator<br/>0x8308fc08"]
    reg --> dac["Converter and MT7972"] --> port["Antenna port 0"]
```

1. The host converts the signal to one 32-bit word per value and sends it in laps of 20,480 words.
2. The chip's download agent writes each lap into the capture memory, which has nothing else to do while the chip transmits.
3. A DMA channel copies the next lap into the CPU's data RAM just ahead of the player.
4. The Wi-Fi MCU stores one word at a time into the I/Q register, each at its own CPU cycle.

At 5.33 million values per second a lap lasts 3.84 ms, and the chip holds 11.5 to 19 ms in reserve.

## The I/Q register

| Mechanism | Address | Known fields or current use | Limits |
|---|---|---|---|
| Constant of the tone generator | `0x8308fc08` | I in `[11:0]`, Q in `[27:16]`, both signed | The hardware adds 1,024 to I. See [the null value](#the-null-value) |
| Generator control | `0x8308fc00` | `0xc0830000` puts out the constant, `0x80830000` is off. Step in `[14:8]`, level in `[22:20]`, on in `[30]` | The same register makes tones, see [tone hopping](tone-hopping.md) |
| Generator configuration | `0x8308fc0c` | `0x10122` for the constant, `0x3220` for tones. Bit 0 is a pulse | Meaning of the single bits not decoded |
| Path from generator to port 0 | `0x8308fc20` | Bit 0 | Port 1 has its own at `0x8309fc20` |

The converter holds each value until the next write. So the spectrum has copies of the signal at every multiple of the value rate, weighted by sin(x)/x, and the outer part of the signal is attenuated by the same curve. The host converter raises it again beforehand.

## Switching the output on

[`generator.py`](../src/mt7921tx/generator.py) writes these registers in this order. The order is waybeam-sdr's, which goes back to mt7921-re and to the vendor firmware's own test tone. Port 0 is on and port 1 off.

| Step | Register | Value | What for |
|---|---|---|---|
| 1 | `0x8308fc00` | `0x80830000` | generator off |
| 2 | `0x8300c000`, `0x8301c000` | `0x00274027` | gain control of both ports |
| 3 | `0x830ad4d0` | `0x111f1f01` | arm the transmit path. **The CPU cycle of this write decides whether the start is clean**, see [noisy starts](noisy-starts.md) |
| 4 | `0x830ad4d8` | `0x101f1f00` | second word of the same block |
| 5 | `0x8300c508` | `0x80008000`, plus power `<< 16` | digital scale, 0 to 80 in steps of about 0.13 dB |
| 6 | `0x8308fc08` | first value | so that nothing but the signal goes out |
| 7 | `0x8308fc0c` | `0x10122` | generator puts out the constant |
| 8 | `0x8300d008`, `0x8301d008` | `0x1dd0`, `0x1d90` | front end of each port |
| 9 | `0x83080004`, `0x83080008`, `0x83090004`, `0x83090008` | `0x00ffffff` | clock gates |
| 10 | `0x8308fc20` | `1` | path to port 0 |
| 11 | `0x8308fc0c` | `0x10123`, then `0x10122` | pulse |
| 12 | `0x8308fc00` | `0xc0830000` | generator on |

At the end the generator goes off first. Then every register gets the value it had before, in reverse order. The program on the chip does that by itself, also when the host has died. One more pulse matters: `0x83080014` takes `0x38048` and then `0`, held for at least 60 μs. Without it a weak carrier stays on, as waybeam-sdr found.

## The null value

The generator adds 1,024 to every I value. A signal that is centered on zero therefore comes with a strong carrier. We measured 994 to 1,030 units at an angle of 0 degrees within 2, in three recordings.

Centered on −1,024 the signal is clean. The carrier of a noise signal 3.2 MHz wide fell from 12.7 dB above the signal to 42.0 dB below it. The host therefore limits I to the range from −2,048 to 1,024 and Q to ±1,024.

A second, weaker part of the leak lies behind the digital power setting. It does not shrink with the signal. The best null values, measured at power 0:

| State of the adapter | 2403 to 2481 MHz | 5180 to 5825 MHz |
|---|---|---|
| Transmit gain index 96, as after plugging in | −985.6 − 15.9j | −1,032.2 + 9.3j |
| Transmit gain index 79, as after receiving, December 25 to 27 | −1,024 + 0j | not measured |
| Transmit gain index 79, December 29, at 2437 MHz | −995.4 − 12.2j | not measured |

They belong to this adapter, and another one probably needs its own. The last two rows show that the value can also move from one session to another. We do not know what moves it.

So it is worth measuring. [`loopback.py`](../examples/README.md#play-record-and-compare) and `mt7921tx compare --null` print the value that would have left no carrier in the play they look at (`best_null`), and `mt7921tx play --null I Q` uses it. Without that option the host takes the first row at gain 96 and −1,024 + 0j at gain 79.

## How fast

The speed limit is the time that one write to the register takes. It follows the clock of the CPU's bus, which `0x81026004` sets: 960 MHz divided by (field `[7:2]` + 2). The CPU itself stays at 128.0 MHz. We measured with the generator off, 65,536 writes at each setting:

| Bus clock | Field | One write | Writes per second | Comment |
|---|---|---|---|---|
| 80 MHz | 10 | 237.5 ns | 4.21 million | as the chip starts |
| 160 MHz | 4 | 156.3 ns | 6.40 million | used here, and a normal setting: the vendor firmware chooses it for captures 80 MHz wide (read there), and the MT7922 rests at it (reported by waybeam-sdr) |
| 192 MHz | 3 | 143.8 ns | 6.96 million | overclock |
| 240 MHz | 2 | 125.0 ns | 8.00 million | overclock |
| 320 MHz | 1 | 112.5 ns | 8.89 million | overclock |

A write takes about 13 bus clocks plus 75 ns, within 4 ns. All five times are whole multiples of 6.25 ns, one period of 160 MHz. That fits a bridge between the bus and the radio that passes one write at a time (inferred). At every setting at least 360,448 values were written and read back without a wrong bit.

The copy engine is not faster than the CPU at this register. A register that takes a memory address and feeds the transmitter would lift the limit, but neither the boot ROM nor the vendor firmware uses one. [Open questions](open-questions.md#another-way-into-the-transmitter) says where we looked and what is left.

What the player reaches on the adapter:

| Values per second | CPU cycles per value | Status |
|---|---|---|
| 5.33 million | 24 | Default. Every start can be made clean |
| 5.71 to 6.0 million | 22.4 to 21.3 | Plays for a minute. Starts are clean or noisy by chance |
| 6.8 million | 18.8 | Values arrived right with the generator off, bus at 240 MHz. Not usable as it is |
| 8.0 million | 16 | Works in the emulator only. Needs the bus at 320 MHz. Untested on hardware |

The usable width is about 0.9 of the value rate: 4.8 MHz at 5.33 million and 5.4 MHz at 6.0 million.

## Timing on the chip

A value that leaves one CPU cycle late is a small error. A value that leaves a whole place late is noise. These are the rules that made the player clean:

- **Every value has its own cycle.** The program computes the target cycle in 1/256 steps and waits for it with a jump into a row of `nop` instructions. Loops with a branch cost whole cycles of jitter.
- **Bookkeeping is spread out.** Every 4,096 values the program checks the end, the time limit and the next lap. Each of these writes is 16 values away from the next one. In an earlier version they were 6 apart, and about 180 values per lap came up to two places late.
- **No register requests from the host.** Each USB register request stops the CPU for about 32 μs. Bulk data does not. So the host asks nothing during a play. It works out the position from the time, and compares both clocks beforehand.
- **Data comes from data RAM.** Reading the capture memory costs 32 CPU cycles per word, too slow for the player itself. The copy engine does it, about 10 % faster than the player. With 5 % the ring ran empty in some runs.
- **The copy engine shares the bus.** With its usual pace every ninth value goes out 12.5 ns late. The host knows these places from a measured table and corrects the values for it.

The emulator in [`firmware/emulator.py`](../firmware/emulator.py) runs the real program image instruction by instruction and counts the cycles. It is good enough to find a wrong value or a late one, and it is not evidence of a clean signal.

## Feeding it

A gap of more than about 12 ms on the host can end a play. The ring then runs empty, and the program switches the output off. What keeps the host in time:

- One process converts the signal and fills a store of half a second. Another one feeds the adapter, asks the system for no memory while it plays, and runs with real-time priority where the system allows it.
- All memory is locked and touched beforehand. A growing Python list once cost 25 to 44 ms with everything loaded, which ended the play.
- macOS needs its time-constraint policy, Linux `SCHED_FIFO` and a limit for locked memory. [Setup](setup.md) has the commands.

With that, 28 of 28 plays at 6 million values per second were complete, most of them 5 s long, and later whole minutes. The host process sends one lap per 3.84 ms, 21 MB/s.

If data comes too late, the host sends silence for as many laps and counts them. The signal then goes on where it was.

## Level and frequency

- **Level.** `--level` scales the values, 0 to −40 dB. Asked for −10, −20 and −30 dB we measured −10.0, −19.8 and −30.0 dB. `--power` raises the digital scale, up to 5.8 dB at step 44 with a wide signal that stayed clean. Neither changes the analog gain. No published source documents an analog gain control for transmitting.
- **Frequency.** Any whole MHz from 2403 to 2481 plays, and 5180, 5240, 5745, 5785 and 5825 MHz. The synthesizer sequence is BirriaSDR's. Other frequencies are untested here. Waybeam-sdr reports any frequency of both bands on its MT7921.
- **Crystal.** Against our receiver the adapter was 13 ppm low after a start of the vendor firmware and 6 ppm high after a [cold start](setup.md#cold-start), which leaves the crystal's fine adjustment alone. `--ppm` corrects that.
- **Drift.** The adapter's frequency falls by about 12 kHz (5 ppm at 2.4 GHz) in the first minute of transmitting, nearly the same way each time. The host takes that off by default, and `--warm 0` leaves it in. The curve is from one adapter.

## Limits

- One signal, at most about 5.4 MHz wide, on port 0. Direct samples on port 1 are untested here.
- The signal's copies at multiples of the value rate go out as well: −14 to −19 dB for the first one. Over a cable they do no harm. An antenna needs a filter.
- Noise 4.5 to 5 MHz wide came back with an error of about −20 dB, compared value by value, at 5.33 and at 6.0 million values per second. A 5G receiver, which corrects the channel first, saw −25 to −27 dB after a clean start at 5.33 million. [Results](results.md#quality-of-direct-samples) has the details. That is a lab transmitter, not a clean one.
- The settings of the analog chip come from the vendor firmware of an earlier start or, for a [cold start](setup.md#cold-start), from a list. Which of them are needed is not known.
- A play is limited to 63.9 s. More was not tried.
