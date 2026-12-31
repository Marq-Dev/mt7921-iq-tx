# Registers

Everything this project knows about the registers it touches, in one place. The names are ours or those of the source we read them in. MediaTek has published no register manual, so treat a meaning without a measurement as a good guess.

**Basis** says how we know: **M** measured on our adapter, **S** read from source, **V** read in the vendor firmware, **I** inferred. Sources are in [related work](related-work.md).

> [!WARNING]
> Do not probe the shared bank of the analog chip blindly. It also holds the controls of the chip's permanent memory (`0x130` to `0x148`). Nothing in this repository writes there.

## Access from the host

All registers can be reached with USB control requests on endpoint 0. The request types are those of the Linux driver mt76.

| Mechanism | Request type and number | Known use | Limits |
|---|---|---|---|
| Chip registers and memory | read `0xdf`, `0x63`. Write `0x5f`, `0x66` | Address in `wValue` (high half) and `wIndex` (low half). Up to 64 bytes per read and 512 per write | Each request stops the MCU for about 32 μs (M) |
| Bridge to the analog chip | read `0xc0`, `0x63`. Write `0x40`, `0x66` | Addresses from `0x7c003000` on | |
| Registers of the USB block | read `0xde`, `0x01`. Write `0x5e`, `0x02` | Reset of the Wi-Fi subsystem | |
| Bulk endpoint 4 out | | Data for the download agent, without stopping the MCU (M) | |
| Bulk endpoint 8 out, endpoint 4 in | | Commands to the boot ROM and its answers | |

## The MCU and its memory

NDS32, 128.0 MHz (M). The addresses are the MCU's own. The host sees the same ones.

| Memory | Address | Use here | One read | One write |
|---|---|---|---|---|
| Instruction RAM | `0x00915000` | the program | | |
| SYSRAM | `0x00407c00` | the mailbox, 1 KiB | | |
| Data RAM | `0x02044000` to `0x02057fff` | the ring, 20,480 words | about 1 CPU cycle (I) | about 1 CPU cycle (I) |
| Capture memory | `0xe0200000`, 512 KiB | buffer for 3 or 5 laps | 126 ns (M) | 21 ns (M) |
| Tone generator's constant | `0x8308fc08` | the output | 235 ns (M) | 156 ns (M) |

The times are for a bus clock of 160 MHz. Data RAM ends at `0x02058000` on the MT7921, earlier than on the MT7922 for which the player was first written. Words beyond that read as zero.

| Mechanism | Address | Known fields or current use | Basis |
|---|---|---|---|
| Microsecond counter | `0x89020068` | free running | M |
| Bus clock | `0x81026004` | 960 MHz / (`[7:2]` + 2). At rest `0x2ba09f29`, which is 80 MHz. The vendor firmware sets `[7:2]` to 4, which is 160 MHz, for captures 80 MHz wide | M, V |
| Power-on of the PHY | `0x00837142` | function in the boot ROM, no arguments | S |
| Boot ROM ready | `0x7c0600f0` | `[2:0]` = 1 | S |
| Chip identity | `0x70010200` | reads `0x7961` | M |

## Transmit path in the PHY

Port 1 has the same registers `0x10000` further, unless noted.

| Mechanism | Address | Known fields or current use | Basis | Limits |
|---|---|---|---|---|
| Generator control | `0x8308fc00` | `[30]` on. `[22:20]` level, 6 dB per step, 7 is off. `[17:16]` rate, 3 for 160 MHz. `[14:8]` step, signed | M | Step 0 also sets the phase to 0 |
| **Generator constant** | **`0x8308fc08`** | **I in `[11:0]`, Q in `[27:16]`, signed. The hardware adds 1,024 to I** | M | A write takes 13 bus clocks plus 75 ns |
| Generator configuration | `0x8308fc0c` | `0x10122` constant, `0x3220` tones. Bit 0 pulsed at the start | S | Bits 1 and 16 clear themselves (M) |
| Generator to port | `0x8308fc20` `[0]` | on or off | M | |
| Gain control | `0x8300c000` | `0x00274027` while sending | S | Bits not decoded |
| Digital scale | `0x8300c508` | `0x80008000` plus power in `[22:16]`, 0 to 80, about 0.13 dB per step | M | Digital, so it can clip |
| Front end | `0x8300d008` | `0x1dd0` for the port in use, `0x1d90` for the other | S | |
| Shaping filter | `0x8300d034` to `0x8300d044` | 17 taps, two per word in `[10:0]` and `[26:16]`, outermost first | S (waybeam-sdr) | Not used here. It could repair the edges of a signal |
| **Arm** | **`0x830ad4d0`** | `0x111f1f01` switches the path on | M | The CPU cycle of the write matters, see [noisy starts](noisy-starts.md) |
| Arm, second word | `0x830ad4d8` | `0x101f1f00`, 8 bytes further and not `0x10000` | S | |
| Clock gates | `0x83080004`, `0x83080008` | `0x00ffffff` while sending | S | |
| Reset control | `0x83080014` | `0x38048` for 60 μs, then 0 | S (waybeam-sdr) | Without it a weak carrier stays on |

## Copy engine

The boot ROM has the only trace of it. Its registers match MediaTek's published driver for the MT6582, where it is called GDMA. Channels lie `0x100` apart from `0x80010000` on. The program uses `0x80010200` for laps and `0x80010300` to fetch single words.

| Offset | Name | Known fields or current use | Basis |
|---|---|---|---|
| `0x00` | `INT_FLAG` | write 0 to clear | S |
| `0x08` | `START` | 1 starts, reads 1 while busy | M |
| `0x10`, `0x14` | `STOP`, `FLUSH` | 1 and 1, wait, 0 and 0 | S |
| `0x18` | `CON` | `0x22000000` for words. `[15]` source goes on at `JUMP`. `[14:5]` pace: one word in (n + 1) half bus clocks. `[2]` pace on | M |
| `0x1c`, `0x20`, `0x24` | `SRC`, `DST`, `LEN` | addresses and bytes | M |
| `0x28`, `0x2c` | `WRAP`, `JUMP` | after `WRAP` bytes the source goes on at `JUMP` | M |

- Bit 20 of `CON` has to stay clear. With it the target address runs away (M).
- As a source of samples the engine reaches 2.1 million values per second at the resting bus clock, less than the MCU does (M).
- The engine and the player meet on the bus. Paces that share a factor with the player's delay the fewest or the same values each time (M).

## Download agent

The chip's way of loading firmware takes bulk data to any address. That makes it a fast path into the capture memory while a program runs.

| Mechanism | Address | Known fields or current use | Basis |
|---|---|---|---|
| Target, length | `0x54000800`, `0x54000804` | bytes | S |
| State | `0x54000808` | `0x25` when done. `0x80000000` clears it | M |
| Error | `0x54000814` | 0 is good | S |
| DMA direction | `0x54000208`, `0x74000008` `[3]` | receive DMA off, download on | S |

A lap of 80 KiB arrives within 0.35 ms (M). The agent stops while the program aims it at the next target, so the host leaves a pause there.

## Capture block and receiver

These serve [receiving and the self-check](receive-and-transmit.md). BirriaSDR's documentation explains them in depth.

| Mechanism | Address | Known fields or current use | Basis |
|---|---|---|---|
| Capture control | `0x80021090` | start and stop | S |
| Write cursor | `0x800210b4` | in units of four bytes | S |
| Memory grant | `0x88009004` `[27:24]` | `0xf` gives the SYSRAM to the capture block. The mailbox is out of reach meanwhile | S |
| MAC receiver off | `0x820e3000` `[9]` | must be 0 to hear anything while the own transmitter runs | M |
| Packet detectors off | `0x83088200` `[22:21]` | must be set, or a small share of the values is exactly zero | S (BirriaSDR-research), M |
| Receive chain | `0x830a3008`, `0x830a1000`, `0x830a1004`, `0x830a1008`, `0x830ad440`, `0x830ad448` | filters and path for a capture | S |

## Joined Wi-Fi frames

Used by [`frames/send.py`](../src/mt7921tx/frames/send.py) under the vendor firmware.

| Mechanism | Address | Known fields or current use | Basis |
|---|---|---|---|
| Station table | `0x820d8000 \| station << 8` | rate, width, guard interval and joining for one station | S, M |
| Fetch ahead | `0x820c0284` `[22]` | 1 makes the chip fetch the next frame during the present one | S (SQ6EMM), M |
| Response wait | `0x820e40cc` `[31:16]` | μs | M |
| Joining limit | `0x820e2028` `[15:8]` | frames per transmission | M |

## The analog chip

The MT7972 sits behind an SPI bridge. A 32-bit register is read or written in three steps: wait until the bridge is idle, write bank, direction and address to the command register, then use the data registers.

| Mechanism | Address | Known fields or current use | Basis |
|---|---|---|---|
| Busy | `0x7c004000` | bit 1 for ports 0 and 1, bit 5 for the shared bank | S |
| Command, ports | `0x7c004010` | `[15:13]` bank (0 or 1), `[12]` read, `[11:0]` address | S |
| Data, ports | `0x7c004014`, `0x7c004018` | write, read | S |
| Command, shared bank | `0x7c004050` | bank 5. Data at `0x7c004054` and `0x7c004058` | S |

### Paths and gain

| Bank and register | Known fields or current use | Basis | Limits |
|---|---|---|---|
| 0 and 1, `0x1e4` | mode asked for | S, M | Counts only while held |
| 0 and 1, `0x1e8` `[31]` | hold | S, M | Survives every reset we know. A write clears it, and so does loss of power |
| 0 and 1, `0x250` | state: `0x23c1` or `0x2301` standby, `0x3fbcb` and `0x3fb0b` receiving, `0x1f823c5` sending | M | Read only |
| 0 and 1, `0x240` `[31:28]`, `0x950` `[30:29]` | routes. 0 after plugging in and in our player, set by the vendor firmware and by BirriaSDR | S, M | |
| 0 and 1, `0x60c` `[23:16]` | transmit gain index, 96 or 79 seen, about 8 dB apart | M | Shows the gain. Writing it changes nothing |
| 0 and 1, `0x768` | receive gain: `[31]` fixed, `[30:27]` low-noise amplifier, `[26:23]` filter | S (BirriaSDR) | |

### Synthesizer of both transmit paths

[`analog.py`](../src/mt7921tx/analog.py) has the whole sequence, which is BirriaSDR's.

| Register in bank 0 | Known fields or current use | Basis |
|---|---|---|
| `0xca8` | frequency word: MHz × 2^21 / 60 at 2.4 GHz, MHz × 2^20 / 50 at 5 GHz, plus `[31]`. One step is 28.6 Hz at 2.4 GHz | S, M |
| `0xcac` | count for the calibration: MHz × 8 − 2, at 5 GHz MHz × 4.8 − 2 | S |
| `0xcc4` `[30:29]`, `0xcc8` `[0]`, `0xd20` `[2]` | steps of the calibration | S |
| `0xd7c` `[21]` | calibration done | S |
| `0xd74` | range chosen. `0xfffff400` and `0x00000400` are the ends: no range fits | S |
| `0xd78` `[2:0]` | result, copied to `0xc0c` `[24:22]` | S |

What the other settings do, more than 700 per band, is mostly unknown. The [list for cold starts](../src/mt7921tx/data/general_settings.txt) has their values and where each comes from. It also has 15 clock registers from `0x70000100` on and 11 of the converters from `0x7c003004` on. We know that all of them together are enough, and [which ones matter](open-questions.md#cold-start) is open.

## Unknown

- **An analog gain control for transmitting.** `0x60c` shows a gain and takes no value. What sets it?
- **Anything between the capture memory and the transmitter.** Neither the boot ROM nor the vendor firmware uses a register that takes a memory address and feeds the transmitter ([where we looked](open-questions.md#another-way-into-the-transmitter)). One that no software touches may still exist.
- **The clock of the I/Q register.** The time of one write suggests a bridge at 160 MHz. A faster way to that register would raise the sample rate directly.
- **Single bits** of the generator configuration, the gain control and the front end.

If you know one of these, [open an issue](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose).
