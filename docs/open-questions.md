# Open questions

What we do not know, sorted by what it takes to find out. If you want to work on one of these, open an issue first, so that nobody does it twice. A result that says "it does not work" counts as much as one that says it does.

"Silent" means that the generator stays off. Everything else needs the [wiring](safety.md#wiring) and a receiver.

| Question | Needs | Effort |
|---|---|---|
| [Does it start from published settings alone?](#cold-start) | adapter, silent, then a receiver | an evening |
| [Which moment is clean on your board?](#clean-starts-on-other-boards) | adapter and receiver | an evening |
| [Does a warm start work on plain Linux?](#warm-start-on-plain-linux) | adapter, silent | an evening |
| [Port 1, other frequencies, 5 GHz](#more-of-the-same-radio) | adapter and receiver | an evening each |
| [8 million values per second](#8-million-values-per-second) | adapter, silent, then a receiver | days |
| [Frames without a virtual machine](#wi-fi-frames-without-a-virtual-machine) | adapter, knowledge of mt76 | days |
| [Full duplex](#sending-and-receiving-at-once) | adapter, assembler | days |
| [Why the noise rises within a minute](#why-the-noise-rises-within-a-minute) | adapter and a good receiver | days |
| [Another way into the transmitter](#another-way-into-the-transmitter) | reverse engineering | open |

## An evening with an adapter

### Cold start

A freshly plugged-in adapter needs several hundred settings of its analog chip. All but 46 of the 774 values that worked for us at 2.4 GHz are [published](../src/mt7921tx/data/published_settings.txt), and all but 47 of 779 at 5 GHz. Nobody has tried whether they are enough for transmitting.

```sh
mt7921tx check --published                                        # right after plugging in, silent
mt7921tx play tone:250000 --level -20 --published --transmit      # over the cable
```

If a tone comes out as strong and as clean as after a warm start, the vendor firmware is no longer needed at all. If not, the next question is which of the missing registers makes the difference:

| Part | Registers without a published value |
|---|---|
| Clocks | `0x70003010`, `0x70003100`, `0x70004020`, `0x70004030`, `0x70005050` |
| Converters | `0x7c003004`, `0x7c003048`, `0x7c003050`, `0x7c00305c`, `0x7c00306c`, `0x7c003070`, `0x7c003088`, `0x7c00308c`, `0x7c003108`, `0x7c003110`, `0x7c00311c` |
| Both ports | `0x16c`, `0x18c`, `0x1f0`, `0x21c`, `0x254`, `0xb00`, `0xb04`, `0xbc8`, `0xbd8`, `0xbec`, `0xd7c`, at 2.4 GHz also `0xbd4`, at 5 GHz also `0xbe0` and `0xfa0` |
| Port 0 | `0xbb0`, `0xbb4`, `0xbbc` |
| Port 1 | `0xcc4`, `0xd20`, at 2.4 GHz also `0x190` |

The command `mt7921tx save` shows what these registers hold in your own adapter after a warm start.

### Clean starts on other boards

At 5.33 million values per second the CPU cycle at which the transmit path is armed makes a start [clean or noisy](noisy-starts.md). On our adapter moments 1, 4, 6 and 7 were clean, and 4 is the default. Play the same signal 5 MHz wide with `--moment 0` to `--moment 7` and compare the recordings with `mt7921tx compare`. Every play loads the program again, and after about a third of the loads all moments are clean. So each moment needs several plays.

### Warm start on plain Linux

Our warm starts went through a virtual machine. On one Linux system the driver should leave the settings in the analog chip when it lets go of the adapter, and `mt7921tx check` should then report `"clocks_as_expected": true`. That is read from source, not tried.

### More of the same radio

- **Port 1.** All direct samples went out of port 0. Port 1 has registers of its own for the path from the generator (`0x8309fc20`), and hydraSDR reports that both ports work.
- **Other frequencies.** We played whole MHz from 2403 to 2481 and five frequencies at 5 GHz. The synthesizer takes more, and waybeam-sdr reports any frequency of both bands on its MT7921.
- **6 GHz.** Nobody has tried it as far as we know.
- **The null value of your adapter.** Ours is −985.6 − 15.9j at 2.4 GHz ([the null value](direct-iq.md#the-null-value)). Two or three more adapters would show whether one value does for all.
- **Slower values.** At the bus clock that the chip starts with, waybeam-sdr saw loads that stay noisy at every moment. Is that so on the MT7921AU?

## Better signals

### Why the noise rises within a minute

The error of a long play starts at −26 to −28 dB and gets worse slowly. We do not know why. Heat, the drift of the crystal and the copy engine's pace are candidates. A receiver with a better oscillator than ours would help to tell them apart: a phase wobble of 3 to 4 degrees between the two radios hides small effects.

### Noisy loads of the tone generator

After more than half of the loads some bits of the generator's step word arrive one bus clock late ([noisy loads](tone-hopping.md#noisy-loads)). No moment cures that, only another load. A detour of the bus clock over another divider might. Is there a register that tells a noisy load from a clean one without a receiver?

### Copies of the signal

The converter holds each value until the next one, which makes copies at every multiple of the value rate. The PHY has filter words at `0x8300d034` to `0x8300d044`. By calculation, `003e57b0 0001e09c 0033e6f5 001007d0 00000188` make the copies as strong as the signal, which would put it on up to 15 channels in a cable. If these words do what we think, others should make the copies weaker, and that would be the more useful half. Nothing of this has been tried.

## More bandwidth

### 8 million values per second

That would give 7 MHz instead of 4.8. It needs two things:

- **The bus at 320 MHz.** One write then takes 14.4 CPU cycles on our adapter (measured with the generator off, no wrong bit in 360,448 values), and 15.2 on an MT7922 according to waybeam-sdr. That is under the 16 cycles that one value has. It is an overclock: 160 MHz is the highest clock that anyone has reported from the vendor firmware.
- **A loop without a decision per value.** The present player looks at the cycle counter for each value, which takes 17 cycles. A loop in which the instructions themselves take 16 cycles and only every eighth value goes by the counter kept the values within 0.06 cycles of their time. That is enough for 46 dB, but it exists in the emulator only. Its weak spot: it wins back only 4 cycles in 8 values if the bus holds up a write.

The first test is silent: reference, 1 s and 10 s at 320 MHz, the new loop, reference again. How clean such a signal is, only a receiver can tell.

### Another way into the transmitter

One 32-bit write per value is the bottleneck. A register that takes a memory address and feeds the transmitter would lift it. We looked for one and found none, which is not a proof. Untried hints:

- The time of one write fits a bridge that passes one write at a time at 160 MHz. Is there a second door?
- The capture block can look at many places in the receiver. Does one of its sources show the transmitter's digital signal? That would also be a way to check a signal without a second radio.
- The MT7996 has a wider constant (16 million values per second according to sq6emm). What differs in its generator?

### Wider Wi-Fi frames

In 80 MHz the chip leaves gaps of empty delimiters behind joined frames, always the same number for the same sizes. We know no rule for them. The [table of measured cases](wifi-frames.md#measured) shows what works at 20, 40 and 80 MHz.

## New abilities

### Sending and receiving at once

The first 1.6 ms of a transmission can already be [recorded on the other port](receive-and-transmit.md#listening-to-yourself). For longer both need the capture memory at the same time. With three laps for the player instead of five there is room (calculated). One CPU then has to serve both, and the player is timed to the cycle.

The analog chip has two synthesizers that tune independently (reported by hydraSDR). Whether one can transmit at 2.4 GHz while the other receives at 5 GHz is open. A first step is silent: compare the registers in the vendor firmware's two-band mode with those in its one-band mode.

### Measuring with two ports

One port hears the other with a phase that is stable to 0.9 degrees and a level stable to 0.4 dB, from 2403 to 2481 MHz. So far the only thing we measured is the leak inside the adapter. The next step is a known part between the ports, a cable or a filter with attenuators on both sides. If that works, the adapter is a simple network analyzer.

### Signals without a stream

- **From the MCU.** A LoRa symbol is one chirp that starts at different places. The copy engine could put a message together from one stored chirp, without 21 MB/s over USB. The emulator is the place to begin.
- **Fast changes of frequency.** Each tuning writes a word in steps of 28.6 Hz and then calibrates for milliseconds. Do small steps work without the calibration? That would let the 5 MHz window follow a hopping signal, or the drift of the crystal.

### Wi-Fi frames without a virtual machine

The sender for [Wi-Fi frames](wifi-frames.md#the-hard-part-getting-the-firmware-to-yourself) needs the vendor firmware running while no driver holds the adapter. We got there with a virtual machine that loses its USB device. A small patch for mt76, or a tool that loads the vendor firmware from user space, would make this route usable for everyone.

### An analog gain control

Register `0x60c` shows a transmit gain and takes no value. `--level` and `--power` only scale the digital side, so a weak signal comes closer to the noise and to the carrier. What sets the analog gain?

## Flipper One

[Flipper One](flipper-one.md#tests-that-would-tell-the-most) lists seven tests, the first four silent.
