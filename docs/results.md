# Results

What came out of the adapter, and how much of it a receiver got back. Every number on this page was measured between December 25 and 31, 2026. One adapter sent everything.

## How to read this page

**Setup.** EDUP EP-AX1672, port 0 through 36 dB of attenuators and a cable into a HackRF One, port 1 on a 6 dB pad with an open end. Lowest power setting unless noted. Receiver without its RF amplifier at 2.4 GHz. Room with ordinary Wi-Fi traffic, not shielded.

**Error** is the power of everything that differs from the signal sent, against the power of the signal. It contains the receiver's own errors. −20 dB means 1 % of the power.

**Received** counts packets or blocks that came out bit for bit as they went in, unless the table says "check sum right". Losses at the start, while a receiver finds the signal, count as losses.

**Whose receiver.** A signal that is read by its author's own reader may share its author's mistakes. So the tables name the program. The [list](#receivers) has the versions.

**What you can repeat with this repository:** playing any of these signals from a file or a stream. The signals themselves came from the programs named here or from lab code that is not included, see [what is not in the repository](#not-in-the-repository).

## Quality of direct samples

There are two ways to judge a signal, and their numbers do not compare. **Value by value** allows one gain, one delay and one frequency for the whole piece, and counts everything else as error. **A 5G receiver** first takes out what its reference signals show, the frequency response and the slow part of the phase, as every receiver of such a signal does. Its error is therefore smaller.

| Values per second | Start | Judged | Error | Basis |
|---|---|---|---|---|
| 5.33 million | clean | by a 5G receiver | −25 to −27 dB | 5G signal, 4.5 MHz wide |
| 5.33 million | noisy | by a 5G receiver | −19 to −24 dB | the same |
| 5.33 million | clean | value by value | −20.2 dB at 2437 MHz | noise, 4.5 MHz wide, [with the code in this repository](#with-the-code-in-this-repository) |
| 6.0 million | mixed | value by value | −18.6 to −21.2 dB at 2403 to 2481 MHz | noise, 5 MHz wide, one pass, seven frequencies |
| 6.0 million | mixed | value by value | −26.0 to −26.4 dB at 5180 to 5825 MHz | the same, 578 repetitions averaged. One pass: −13.3 to −14.9 dB |

- One frequency, 2455 MHz, gave −10.1 dB because of other Wi-Fi in the recording.
- Strength falls by 4 dB from the lower to the upper end of the 2.4 GHz band.
- The leftover carrier is 28 to 42 dB below the signal when the [null value](direct-iq.md#the-null-value) fits, and 18 dB below when it does not.
- The phase wobbles by 3 to 4 degrees rms, mostly at 30 to 90 kHz. How much of that is the receiver's is not known. It takes a better receiver to tell.

### With the code in this repository

Everything else on this page was sent by the lab's own host code. On December 29, 2026 the [host code here](../src/mt7921tx) drove the adapter for the first time, from a Mac at 2437 MHz and the lowest power. The adapter was warm and had received before. There were three plays: a second with the generator off, a second of a tone, and 5 s of noise 4.5 MHz wide with [`loopback.py`](../examples/README.md#play-record-and-compare). None had a fault or a gap, and every lap was there in time.

What `loopback.py` says about the noise:

| Compared with what was sent | Result |
|---|---|
| Value by value | −20.2 dB in each of the five seconds |
| After the filter that suits best, as an equalizer does it | −22.7 dB |
| Also without the slow part of the phase wobble | −23.4 dB |
| Receiver's own noise in the same band | −27.6 dB |
| Mirror image | −40.8 dB |
| Carrier, with a null value that did not fit | −17.7 dB |
| Best null value | −995.4 − 12.2j |
| [Kind of start](noisy-starts.md#telling-them-apart) | clean, 0.2 steps |

The phase wobbled by about 3.3 degrees rms, adapter and receiver together. That alone makes about −25 dB. With the receiver's own noise it adds up to −23 dB (calculated), nearly all that is left after the filter. How clean the adapter itself is, only a better receiver can show.

## Whole signals as direct samples

One minute each unless noted.

| Signal | Rate of the content | Received | Receiver |
|---|---|---|---|
| Digital TV, DVB-T, 64-QAM 2/3 in 5 MHz | 15.08 Mbit/s | 598,679 of 598,741 packets | ours |
| DVB-T, 64-QAM 3/4 | 17.0 Mbit/s | **669,590 of 669,744 packets (99.98 %)** | GNU Radio |
| | | 674,713 of 674,713, same recording | ours |
| DVB-T, 64-QAM 7/8 | 19.8 Mbit/s | 787,083 of 787,165 packets | ours. GNU Radio's got 76 to 81 % at best |
| American digital TV, ATSC 8-VSB in 6 MHz | 19.39 Mbit/s | **771,968 of 773,136 packets (99.85 %)** | GNU Radio |
| Satellite TV, DVB-S2 8PSK 8/9, 4.5 Msymbol/s | 11.6 Mbit/s | **453,831 packets, all right** once locked | gr-dvbs2rx |
| 4G cell, LTE 5 MHz, 64-QAM | 12.7 Mbit/s | **46,653 of 46,755 blocks (99.8 %)** | srsRAN 4G |
| | 14.7 Mbit/s | 45,209 of 46,560 (97.1 %) | srsRAN 4G, with a helper tone |
| LTE 5 MHz, 256-QAM | 15.9 Mbit/s | 45,365 of 47,914 (94.7 %) | srsRAN 4G, with a helper tone |
| | 17.1 Mbit/s | 39,309 of 47,916 (82 %) | srsRAN 4G, with a helper tone |
| 5G cell, NR 5 MHz, 256-QAM | 20.3 Mbit/s | 53,851 of 54,000 blocks (99.7 %) | srsRAN's library, own program around it |
| | 22.6 Mbit/s | 53,765 of 54,000 (99.6 %) | the same |
| | 24.0 Mbit/s | 51,697 of 54,000 (95.7 %) | the same |
| QPSK, 30 s, through SoapySDR | 1 Mbit/s | **no wrong bit in 29,916,271** | GNU Radio |

- The **helper tone** stands beside the signal, 8 dB weaker. The reader uses it to take out the phase wobble of transmitter and receiver. No ordinary phone or TV does that.
- **With repair blocks** (a Reed-Solomon code, 10 or 16 extra blocks in 255) a minute of HD video in the 5G signal arrived without one wrong byte in five plays of five, at 21.1 and 21.7 Mbit/s.
- A real 5G or 4G network sends lost blocks again. In this table nothing comes back, so the first try counts. The [two-way link](#two-way-link) repeats.
- No phone was involved. The cells had no list of services, and nothing was on the air.

## Two-way link

December 31, 2026. The EDUP sends a 5G signal, the ALFA receives it, and the HackRF sends confirmations back at the same time. Blocks that did not arrive are sent again. All over a cable, with lab programs that are not in this repository, because they link to srsRAN.

| Sent | Result |
|---|---|
| A file of 36 MB | identical, 16.7 Mbit/s, 159 blocks repeated |
| A file of 100 MB | identical, in 45.0 s, 17.8 Mbit/s, 2 blocks repeated |
| Live picture, 50 s | 167 ms behind in the median. 13 of 25,272 blocks came too late and were given up |

Seven runs. The first two read nothing, because of the [distance between the two clocks](receive-and-transmit.md#receiving). One was only a recording, and one broke off after 5.3 s because the video window failed.

## Live streams

The signal is made while it is sent.

| Chain | Delay | Received |
|---|---|---|
| ffmpeg, own DVB-T encoder, pipe | 1.5 to 1.6 s from drawing a picture to its place in the recording | 598,718 of 598,741 packets in 59.9 s, no gap |
| GNU Radio, SoapySDR, DVB-T | | 299,357 of 299,365 packets in 30 s |
| ffmpeg, 5G encoder, 24.0 Mbit/s with repair blocks, read and shown live | 0.4 to 0.5 s from the encoder to the player, 0.6 to 0.7 s to the screen | 22.3 Mbit/s of video for 54 s, byte for byte in five plays of six |

## Eight signals at once

One minute, 5.4 MHz wide, 5.76 million values per second, no gap. December 26, 2026.

| Signal | Receiver | Result |
|---|---|---|
| Digital radio DAB, six stations | welle.io | All six names and sound. 6 × 2,372 sound frames right, every frame after the start |
| Satellite TV, DVB-S2 QPSK 3/4, 1 Msymbol/s | gr-dvbs2rx | 56,213 packets, all right once locked. About 57,900 sent |
| FM stereo with station data, two stations | redsea | Names, texts, 681 groups each |
| LoRa, SF 8, 250 kHz | gr-lora_sdr | 29 of 29 messages |
| Pager, POCSAG 1200 | multimon-ng | 15 of 15 messages |
| APRS packets, 1200 baud | multimon-ng | 20 of 20 |
| Wireless thermometer | rtl_433 | 12 of 12 readings |

All names, texts and addresses in these signals are made up.

## Short packets

| Signal | Received | Receiver |
|---|---|---|
| Bluetooth LE advertising packets, 2 s | 1,675 of 1,677 | ours |
| Zigbee packets, 2 s | 1,676 of 1,676 | ours |
| Bluetooth LE advertising packets | 333 of 1,500 (22 %) | the Bluetooth app of a PortaPack. It looks at one moment per bit and misses many packets of any sender |

## Wi-Fi 6 frames

The vendor firmware sends them, see [signals inside Wi-Fi 6 frames](wifi-frames.md). All with 1024-QAM 5/6, power reported by the chip −14.5 dBm.

| Signal | Channel | Received | Receiver |
|---|---|---|---|
| 5G cell, 34 of 51 resource blocks, 32.1 Mbit/s, 1.0 s | 20 MHz | 1,709 of 1,900 blocks (89.9 %) | srsRAN's library |
| 5G cell, 40 of 51, 37.0 Mbit/s | 20 MHz | 87 of 95 | the same |
| 5G cell with live video, 30.2 Mbit/s, 5 s | 20 MHz | 9,434 of 9,500 blocks, 15.0 MB of video byte for byte after repair | the same |
| Satellite TV, one DVB-S2 carrier of 17 MHz, 8PSK 2/3, 25.5 Mbit/s, live, 5 s | 20 MHz | all 74,002 packets | gr-dvbs2rx |
| The same with 8PSK 3/5, 22.9 Mbit/s, 5 s and 10 s | 20 MHz | 67,917 of 68,022 and 124,929 of 125,087 packets | the same |
| 26 QPSK channels from GNU Radio, live, 5 s | 20 MHz | 99.65 % of 23.9 million symbols | ours |
| Two 5G cells, 75 Mbit/s together, 1.02 s | 40 MHz | 1,654 and 1,219 of 1,900 slots | srsRAN's library |
| Four 5G cells, 18.5 Mbit/s | 80 MHz | 16 of 16 slots | the same |

The losses of the 5G cells come mostly from other Wi-Fi in the recording: they come in groups, in the rhythm of an access point's beacons. For satellite TV a [quiet channel](wifi-frames.md#one-signal-across-the-whole-channel) was chosen first, and the pauses hide in the standard's dummy frames.

### Many protocols at once

In one Wi-Fi channel: 21 signals of eleven kinds, 12.5 MHz of bands spread over 17 MHz, made live by GNU Radio, 10 s, 2442 MHz. December 28 and 29, 2026. All 2,952 transmissions went out, with the signal present for 97.1 % of the time.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/band-dark.png">
  <img alt="Spectrum of one Wi-Fi channel as received: 21 signals, among them Bluetooth, FM radio, LoRa, a 4G cell, digital radio, satellite TV and Zigbee, and between them what the frame format adds." src="images/band-light.png">
</picture>

The averaged spectrum of 14 transmissions of 3.3 ms, from a short trial of the same signal ([`band-spectrum.csv`](../data/band-spectrum.csv)). A little more than half of the power lies in the 21 signals. The rest is what makes the waveform a valid Wi-Fi frame.

The chip listens before it sends. In the first run it waited 78 times, in the second, at a quieter hour, 40 times. After each wait everything comes later, and the receivers have to find their signal again. The fifth column shows the second recording with the waits cut out by our program, which no ordinary receiver can do. The last one shows what a quiet channel does instead: on 2432 MHz, chosen by listening first, the chip waited only 5 times, 1.0 ms in all, and nothing was cut out (measured, one run).

| Signal | Receiver | 78 waits | 40 waits | Waits taken out | 5 waits |
|---|---|---|---|---|---|
| FM with station data, seven stations | redsea | 12 of 14 names and texts | 14 of 14 | 14 of 14 | 14 of 14 |
| Digital radio DAB, six stations | welle.io | 91 % of sound frames | 79 % | 94 % | 90 % |
| Satellite TV, DVB-S2 QPSK 1/2 | gr-dvbs2rx, restarted after each wait | 872 of 8,250 packets | 1,249 of 8,249 | 7,356 | 4,664 of 4,706, behind a limiter |
| 4G cell, 1.1 MHz wide | srsRAN 4G, restarted after each wait | 48 % of blocks | 61 % | 83 % | 82 % |
| LoRa, SF 7 to 9, four channels | gr-lora_sdr | 163 of 248 messages | 189 of 248 | 243 of 248 | 243 of 248 |
| Bluetooth LE, two channels | ours, checked in Wireshark | 67 % of packets | 76 % | 76 % | 81 % |
| Zigbee | ours, checked in Wireshark | all 1,187 | all | all | all |
| Pager, POCSAG | multimon-ng | 9 of 9 | all | all | all |
| Morse code | multimon-ng | complete | complete | complete | complete |
| Thermometer | rtl_433 | 8 of 8 | all | all | all |
| QPSK, 250,000 symbols per second | GNU Radio | 89 % of symbols | | | |

**The small satellite TV signal needs a limiter in front of its receiver.** The header of each Wi-Fi frame is about 7 dB stronger than it, and that throws the receiver off. Cutting everything above 1.3 times the signal's own strength fixes it, shown on one recording with and without.

Most waits come in the rhythm of 102.4 ms in which access points announce themselves: 48 of 78 and 35 of 40. So for this route the choice of the channel matters more than anything in the signal.

## Tone hopping

[Tone hopping](tone-hopping.md#measured) has the table. In short: 3,119 of 3,120 Bluetooth LE packets on all 40 channels without retuning, 18 of 18 LoRa messages on three channels, and ten seconds of live video in 26,020 packets over ten channels, complete after repair. A later version did it on 12 channels, twice for 5 s, during noisy loads: all 13,000 packets arrived each time, 0.37 and 0.40 s behind. The sender can also skip busy channels, but all 12 were quiet, so that is untested.

## Sending and receiving in turn

[Receive and transmit](receive-and-transmit.md) has the times and the quality after each change of direction.

## What did not work

- **HydraSDR's transmit path** gave no signal on this board in three runs. Its receive side and its register sequences did work, and much of this project started from them.
- **The tone generator's register through the vendor firmware's debug interface** is too slow: about 1,000 values per second. It proved that the register works.
- **The copy engine as the player**: 2.1 million values per second at the usual bus clock, in short pieces.
- **19.8 Mbit/s of DVB-T with GNU Radio's receiver.** It needs about 1.5 dB more than we have.
- **Uninterrupted signals through Wi-Fi frames.** There is a pause of 17 μs or more after each transmission, 53 μs with joined frames, and the chip waits when it hears others. Only a format that can carry [dummy frames](wifi-frames.md#one-signal-across-the-whole-channel) hides the pauses. In 80 MHz the chip leaves gaps between joined frames.
- **More than 6.0 million clean values per second.** 6.8 million arrived with the bus overclocked and the generator off, 8.0 million exist in the emulator only.
- **Cancelling a neighbor's signal in the recording** helped, from 1,411 to 1,784 of 1,900 blocks of one 5G recording. A small neural network did worse than plain least squares: 14 against 373 of 489 blocks.

## Receivers

| Program | Version | License |
|---|---|---|
| [GNU Radio](https://www.gnuradio.org/) | 3.10.12, with SoapySDR 0.9.0 | GPL-3.0-or-later |
| [gr-dvbs2rx](https://github.com/igorauad/gr-dvbs2rx) | 130c3157 | GPL-3.0 |
| [gr-lora_sdr](https://github.com/tapparelj/gr-lora_sdr) | 862746dd | GPL-3.0 |
| [welle.io](https://github.com/AlbrechtL/welle.io) | 13563f4c | GPL-2.0-or-later |
| [redsea](https://github.com/windytan/redsea) | b16943e1 | MIT |
| [multimon-ng](https://github.com/EliasOenal/multimon-ng) | 4b396ad9 | GPL-2.0 |
| [rtl_433](https://github.com/merbanan/rtl_433) | 25.12 | GPL-2.0-or-later |
| [srsRAN 4G](https://github.com/srsran/srsRAN_4G) | 9d2aac7d | AGPL-3.0 |

Our LoRa and DAB encoders were checked against the source of gr-lora_sdr and welle.io while we wrote them. For these two, agreement with the receiver does not independently prove agreement with the standard.

## Not in the repository

- The lab's encoders for television, radio, 4G and 5G. The 4G and 5G programs link to srsRAN, which is under the AGPL. The others may follow if someone needs them.
- The recordings. They contain other people's traffic.
- The live encoder for wide Wi-Fi frames, and frames of 40 and 80 MHz.

## Repeat and extend

One adapter, one receiver, one lab. The most useful contribution is the same measurement somewhere else: another board, a better receiver, a shielded room. [Contributing](../CONTRIBUTING.md) says what a report needs.
