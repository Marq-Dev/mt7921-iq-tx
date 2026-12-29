# Tone hopping

The control register of the tone generator holds a frequency step and a level. A new word takes effect at once. If the player writes that register instead of the I/Q register, the adapter transmits a sequence of short tones, each of them anywhere within 39 MHz of the oscillator. A narrow signal can be put together from such pieces, on any channel of the band, without retuning the synthesizer.

One word lasts 187.5 ns. The route suits signals up to about 1 MHz wide that jump or sweep. It is not a wideband transmitter: at any moment there is one tone.

## The control word

| Bits of `0x8308fc00` | Meaning | Basis |
|---|---|---|
| `[31:30]` | `3` while the generator is on | reported by mt7921-re |
| `[22:20]` | level, 6.0 dB per step, 7 is off | measured from level 2 to 4 |
| `[17:16]` | `3` for a rate of 160 MHz | read from source, consistent with the frequencies measured |
| `[14:8]` | step, signed. Frequency = step × 160 MHz / 96, so 1.667 MHz per step | measured |

The configuration register `0x8308fc0c` holds `0x3220` in this mode.

**The phase rule** (measured, December 28, 2026): a new word acts at once, and the phase runs on from where it is. A word with step 0 sets the phase to 0. In the first recording, 2,700 pieces with one unknown phase each all fitted "runs on". The 314 pieces with step 0 always had the same phase, within 0.5 of 96 positions. With this rule the calculation and a whole recording 20 MHz wide agree to −29 dB.

## From a signal to words

Steps of 1.667 MHz are far too coarse for a signal by themselves. But a receiver filters the signal to its channel, and fast switching between neighboring steps averages to a frequency in between. [`tones.py`](../src/mt7921tx/tones.py) searches for the sequence whose filtered error is smallest. It keeps the best paths from word to word, as a Viterbi decoder does. A C version is used if there is a compiler.

| Signal | Error with one level | Error with levels, too | Basis |
|---|---|---|---|
| Bluetooth LE, 1 Mbit/s | −18 dB | −24 dB | the first one measured, −16 to −19 dB. The second calculated |
| LoRa, 1 MHz wide | −19 dB | −25 dB | calculated |
| LoRa, 125 to 500 kHz wide | −28 dB | | calculated |
| GFSK, 2 Mbit/s | −13 dB | | calculated |
| O-QPSK at 2 Mchip/s, as Zigbee uses it | | −13 to −15 dB | calculated |

About a fifth of the power lies outside of the channel, anywhere within 80 MHz. **This route is for cables.** On an antenna it would disturb the whole band.

## Measured

All over a cable with 36 dB of attenuation, lowest power, oscillator at 2441 or 2442 MHz. The receiver, a HackRF, hears 20 MHz at a time.

| Run | What was sent | Read |
|---|---|---|
| Bluetooth LE advertising packets on all 40 channels, 2402 to 2480 MHz | 78 on each channel | 3,119 of 3,120 by our reader. Strength within 4.2 dB over the band |
| LoRa on 2404.5, 2451.2 and 2477.8 MHz | 15 short messages, SF 7, 1 MHz wide | 15 by gr-lora_sdr |
| LoRa on the same channels | 3 messages of 41 ms, SF 8, 250 kHz wide, streamed over USB | 3 by gr-lora_sdr |
| A file of 66,407 bytes in 2,657 packets, each on another channel, one per 0.384 ms | 65 kB/s | 2,642, none wrong. 2,655 with a reader that looks again for missing packets |
| Live video in 13,000 packets over ten channels, 5.0 s | 62.5 kB/s | 12,983, none wrong. With repair packets all 312,375 bytes right |
| Live video over ten channels, 10 s, watched while it was sent | 62.5 kB/s | 26,020 of 26,020 after repair, all 625,000 bytes right. Pictures appeared 0.28 to 0.49 s after they were drawn |

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/channels-dark.png">
  <img alt="Waterfall of four recordings side by side, 2401 to 2481 MHz. In each of them ten packets follow each other, 2 MHz further each time, so that all 40 channels are used once." src="images/channels-light.png">
</picture>

The first run of the table: four plays, ten channels each, the receiver tuned to another 20 MHz for each play. The bright line in each block is the packet, and the glow around it is the price of the coarse steps. Each picture is the median of 76 repeats, which takes out the other traffic in the room.

The missing packets of the file met other radio signals on their channel in 13 of 15 cases.

The repository contains the search, the player and two examples: [`ble.py`](../examples/ble.py) and [`ble_hop.py`](../examples/ble_hop.py). The packet stream for the live video is not included. It takes its words from a table of 46,080 ready pieces, because the search is too slow for live use: 11 ms per packet on one core, where a packet lasts 0.384 ms. The table needs 0.03 to 0.06 ms per packet.

## Long signals

A signal of up to 3.84 ms fits into the ring and can repeat there without the host (mailbox command 12). Longer ones are streamed. Then every word that comes late turns the phase of everything after it, so the calculation has to know when each word really leaves.

- With the copy engine's usual pace every ninth word is 12.5 ns late, and each USB load shifts the pattern.
- With a pace of 50 half bus clocks per word (the player needs 60), and loads only while nothing is copied, that disappears.
- What remains are 66 of 20,480 places per lap where the program does its own work, 12.5 to 62.5 ns late. They were the same after two loads, except for one step of 12.5 ns at 15 of them. `LATE` in [`tones.py`](../src/mt7921tx/tones.py) lists them, and the search allows for them.

These places belong to the image `current` in [`images.json`](../firmware/images.json). A changed program needs a new list.

## Noisy loads

After 16 of 27 loads of the program the tones were noisy. Some bits of the step then arrive 12.5 ns late, at some of their changes: mostly bit 4, less often bits 2, 3 and 6. For an I/Q value that would be one wrong value. Here it shifts the phase of everything that follows.

- A load is clean or noisy as a whole, and stays so until the next one.
- [The moment of the switch](noisy-starts.md) does not help. In six loads all eight moments were alike.
- Bits 0 and 1 are nearly unaffected. A signal that uses only steps differing in these two bits (`tones.steady`) survives a noisy load. It covers 5 MHz, then 1.7 MHz are missing. A short LoRa message made this way, sent five times through a noisy load, was read every time. Bluetooth packets fit on 26 of the 40 channels this way, see below.
- Otherwise: load the program again until a short test play is clean. That took one to five loads.

The probable reason is that the bus clock and the generator's clock lie differently after each load, in steps of about a nanosecond (inferred, untested).

Bluetooth packets made only of such steps, 2 s for each group of channels, one load each, whatever it was like:

| Channels | Load | Read, of 5,180 packets | After the repair packets |
|---|---|---|---|
| 2402 to 2418 MHz, seven | clean | 5,178 | complete |
| 2422 to 2438 MHz, seven | clean | 5,180 | complete |
| 2448 to 2458 MHz, five | noisy | 4,741 | not complete |
| 2462 to 2478 MHz, seven | noisy | 5,144 | complete |

No packet had wrong data. In the simulation a noisy load costs nothing this way (4,000 of 4,000 packets, against 211 to 427 of 1,000 with the usual steps). The losses of the third line have another reason: 97 % of the lost packets had another radio on their channel in the 7 μs before them. So for packets like these a noisy load is good enough, and a free channel matters more.

## Open questions

- Does a detour of the bus clock over another divider cure a noisy load without loading again?
- Does the chip's own capture block see enough to tell a noisy load without a second radio?
- A signal from the MCU itself, for example a LoRa symbol from one stored chirp started at different places, would need no USB stream at all. Untested.
- Sweeps over 80 MHz in a cable, as a simple network analyzer together with [the second port](receive-and-transmit.md). Untested.
