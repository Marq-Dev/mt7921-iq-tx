# Open questions

What we do not know, sorted by what it takes to find out. If you want to work on one of these, open an issue first, so that nobody does it twice. A result that says "it does not work" counts as much as one that says it does.

"Silent" means that the generator stays off. Everything else needs the [wiring](safety.md#wiring) and a receiver.

| Question | Needs | Effort |
|---|---|---|
| [Does a cold start work on your adapter?](#cold-start) | adapter, silent, then a receiver | an evening |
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

A freshly plugged-in adapter needs several hundred settings of its analog chip. With the [list in this repository](../src/mt7921tx/data/general_settings.txt) ours transmits without the vendor firmware. Does yours?

```sh
mt7921tx check --cold                                     # right after plugging in, silent
mt7921tx play tone:250000 --level -20 --cold --transmit   # over the cable
```

If a tone comes out as strong and as clean as after a warm start, the list is good for this chip and not only for our adapter. Two or three reports from other boards would settle that.

The second question is which of the values matter. The list has 774 of them for 2.4 GHz, and nobody has explained what most of them do. The 46 that no other project has published (marked `A`) are the first to leave out, then everything that belongs to the receive path. Each group that turns out to be unnecessary makes the list shorter and says something about its registers.

### Clean starts on other boards

At 5.33 million values per second the CPU cycle at which the transmit path is armed makes a start [clean or noisy](noisy-starts.md). On our adapter moments 1, 4, 6 and 7 were clean, and 4 is the default. Every play loads the program again, and after about a third of the loads all moments are clean. So each moment needs several plays. With a HackRF [one command](../examples/README.md#play-record-and-compare) does it all:

```sh
python3 examples/loopback.py --gain 16 24 --moment 0 1 2 3 4 5 6 7 --times 3 --transmit
```

The field `start` says which plays were clean. With another receiver, play the same signal 5 MHz wide with `--moment 0` to `--moment 7`, and give each recording to `mt7921tx compare --null` with the null value that `play` printed. Then `pulse_steps` [tells the two kinds apart](noisy-starts.md#telling-them-apart).

### Warm start on plain Linux

Our warm starts went through a virtual machine. On one Linux system the driver should leave the settings in the analog chip when it lets go of the adapter, and `mt7921tx check` should then report `"clocks_as_expected": true`. That is read from source, not tried.

### More of the same radio

- **Port 1.** All direct samples went out of port 0. Port 1 has registers of its own for the path from the generator (`0x8309fc20`), and hydraSDR reports that both ports work.
- **Other frequencies.** We played whole MHz from 2403 to 2481 and five frequencies at 5 GHz. The synthesizer takes more, and waybeam-sdr reports any frequency of both bands on its MT7921.
- **6 GHz.** Nobody has tried it as far as we know.
- **The null value of your adapter.** Ours was −985.6 − 15.9j at 2.4 GHz after plugging in, and two different ones after receiving ([the null value](direct-iq.md#the-null-value)). What moves it? And do other adapters have the same? `loopback.py` prints it as `best_null` for every play.
- **Slower values.** At the bus clock that the chip starts with, waybeam-sdr saw loads that stay noisy at every moment. Is that so on the MT7921AU?

## Better signals

### Why the noise rises within a minute

The error of a long play starts at −25 to −27 dB, as a 5G receiver sees it, and gets worse slowly. We do not know why. Heat, the drift of the crystal and the copy engine's pace are candidates. A receiver with a better oscillator than ours would help to tell them apart: a phase wobble of 3 to 4 degrees between the two radios hides small effects.

### Noisy loads of the tone generator

After more than half of the loads some bits of the generator's step word arrive one bus clock late ([noisy loads](tone-hopping.md#noisy-loads)). No moment cures that, only another load. A detour of the bus clock over another divider might. Is there a register that tells a noisy load from a clean one without a receiver?

### Copies of the signal

The converter holds each value until the next one, which makes copies at every multiple of the value rate. The PHY has filter words at `0x8300d034` to `0x8300d044`. By calculation, `003e57b0 0001e09c 0033e6f5 001007d0 00000188` make the copies as strong as the signal, which would put it on up to 15 channels in a cable. If these words do what we think, others should make the copies weaker, and that would be the more useful half. Nothing of this has been tried.

## More bandwidth

### 8 million values per second

That would give 7 MHz instead of 4.8. It needs two things:

- **The bus at 320 MHz.** One write then takes 14.4 CPU cycles on our adapter (measured with the generator off, no wrong bit in 360,448 values), and 15.2 on an MT7922 according to waybeam-sdr. That is under the 16 cycles that one value has. It is an overclock: 160 MHz is the highest setting that we found in the vendor firmware or that anyone has reported from it.
- **A loop without a decision per value.** The present player looks at the cycle counter for each value, which takes 17 cycles. A loop in which the instructions themselves take 16 cycles and only every eighth value goes by the counter kept the values within 0.06 cycles of their time. That is enough for 46 dB, but it exists in the emulator only. Its weak spot: it wins back only 4 cycles in 8 values if the bus holds up a write.

The first test is silent: reference, 1 s and 10 s at 320 MHz, the new loop, reference again. How clean such a signal is, only a receiver can tell.

### Another way into the transmitter

One 32-bit write per value is the bottleneck. A register that takes a memory address and feeds the transmitter would lift it.

**No software for this processor uses one.** We could decode 99.98 % of the code in the chip's boot ROM and 99.7 % of the vendor firmware's. No function in them gives a register of the radio a series of samples. One hands the radio a memory address, for the radar detector, and there the radio writes. These places looked promising and are not it:

| Place | Why not |
|---|---|
| Correction tables of the amplifier, the shaping filter, the words against carrier leakage | They bend a signal that is already there. One write brings at most two real numbers, no more than the constant does |
| Weights for beamforming | One set for each Wi-Fi carrier, with about 31 writes per set |
| The generator of test frames | It takes the description of a frame, not samples |
| The copy engine or a second writer | They go over the same bridge, so the times add up (reported by waybeam-sdr for the MT7922) |

What remains is a register that no software touches. Nobody can rule that out. Untried hints:

- The time of one write fits a bridge that passes one write at a time at 160 MHz. Is there a second door?
- The capture block can look at many places in the receiver. Does one of its sources show the transmitter's digital signal? That would also be a way to check a signal without a second radio.
- The MT7996 has a wider constant (16 million values per second according to sq6emm). What differs in its generator?

### Wider Wi-Fi frames

In 80 MHz the chip leaves gaps of empty delimiters behind joined frames, always the same number for the same sizes. A [simple rule](wifi-frames.md#the-hard-part-getting-the-firmware-to-yourself) fits the 17 gaps we measured: about 10 μs per frame plus 1 μs for every 82 bytes. By that rule 256-QAM should leave none, because it needs fewer bytes in the same time (inferred, untested). The [table of measured cases](wifi-frames.md#measured) shows what works at 20, 40 and 80 MHz.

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
