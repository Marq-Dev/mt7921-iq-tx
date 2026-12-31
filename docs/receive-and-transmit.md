# Receive and transmit

The program in [`firmware/`](../firmware) contains both directions: the I/Q player of this project and the receive program of BirriaSDR-research. One adapter can therefore send, receive and send again without a reset, without a second program and without being unplugged. For 1.6 ms at a time it can even do both at once, one port each.

This page covers the change of direction, the state that receiving leaves behind, and what two ports on one oscillator can measure.

## Changing direction

Measured over a cable with 5G as the signal: 2476 MHz for sending, 2424 MHz for receiving, one adapter, one load of the program.

| | Two programs, loaded in turn | One program | One program, short way |
|---|---|---|---|
| Receiving to sending | 0.15 to 0.22 s | 0.10 to 0.15 s | 0.09 to 0.11 s |
| Sending to receiving | 0.40 to 0.62 s | 0.30 to 0.39 s | 0.16 to 0.23 s |
| Pause between two plays, without the reception | 0.56 to 0.79 s | 0.40 to 0.54 s | 0.26 to 0.34 s |

In the last column 24 of 24 plays were clean, 18 with a second radio picking the load and 6 with the adapter alone. Everything received arrived without a gap.

The short way saves USB requests. The first reception sets up the whole radio in 2,512 requests and notes the 40 analog registers that sending changes, plus six that hold the state of the paths. Every later change writes only these and tunes, 700 requests in all. Most of the remaining time is spent opening and closing the USB device, since two programs on the host share it.

```sh
cmake -S integrations/birriasdr -B integrations/birriasdr/build
cmake --build integrations/birriasdr/build
mt7921tx turns signal.cf32 received --rate 2e6 --rounds 3 --transmit \
    --receiver integrations/birriasdr/build/iqtx_receive
```

[`integrations/birriasdr`](../integrations/birriasdr) builds the receiver from BirriaSDR-research's own files. The Linux driver must not be loaded, because it would grab the adapter between the two programs.

## Held paths

Each antenna port has a radio path in the analog chip, and register `0x250` of its bank shows what the path really does. The names follow notes on a related chip in w1700k-sdr:

| Register | Known use | Values seen |
|---|---|---|
| `0x1e4` | Mode that software asks for | the same codes as below |
| `0x1e8` `[31]` | Hold: the mode in `0x1e4` counts | `0` after plugging in |
| `0x250` | State, read only | `0x23c1` or `0x2301` standby, `0x3fbcb` and `0x3fb0b` receiving, `0x1f823c5` sending |
| `0x240`, `0x950` | Routes | `0` after plugging in and in our player. The vendor firmware and BirriaSDR set the same values: `0xa0000000` in `0x240` of bank 1, `0x60000000` and `0x20000000` in `0x950` of banks 0 and 1 |

After plugging in, both paths follow the transmitter by themselves. BirriaSDR's receive setup forces them and leaves them held. Two traps follow from that, both of them silent. The registers of the PHY read as usual, no error appears, and nothing comes out of the port.

1. **Direct samples after receiving.** The program must set the paths itself: standby with hold, sending during a play, then standby. `player.py` checks both paths before it transmits and says so if they are held.
2. **Wi-Fi frames after any of these programs.** The vendor firmware does not clear the hold. With both paths held in standby, as our tone player leaves them, 0 of 40 frames came out. After `0x1e8`, `0x1e4`, `0x240` and `0x950` had been set to 0 in both banks and the firmware loaded again, 40 of 40 did (measured, one run). The routes are probably not the reason, because the firmware sets them itself. A receive session holds port 1 in receiving instead. That case is not tested yet.

Clearing the hold alone is not enough for direct samples: both paths then report receiving (`0x3fbcb`), and the player's output stays silent. Unplugging the adapter always helps. A reset of the Wi-Fi subsystem or of the USB port does not reach the analog chip.

## The gain after receiving

After receiving, the transmit gain index of port 0 (bank 0, `0x60c` `[23:16]`) reads 79 instead of 96. The signal is about 8 dB weaker, and the best null value for the carrier is another one: −1,024 + 0j on December 27 instead of −985.6 − 15.9j. With the wrong null value the carrier stood 7.7 dB above the signal and a 5G receiver read 338 of 5,344 blocks. With the right one it read 5,327 of 5,334. On December 29 the best value at the same gain was −995.4 − 12.2j, so it is worth [measuring](direct-iq.md#the-null-value).

The field only shows the gain. A value written there is replaced at once. What sets it is not known, and a way to choose it would be useful, because no other analog gain control for transmitting is known.

## Listening to yourself

Mailbox command 10 plays up to one lap of values on port 0 while the chip's capture block records port 1. The two ports leak into each other enough: the second path hears the first about 60 dB weaker than it is sent, 16 dB above its own noise. Both numbers are estimates from the receiver's noise, good to about 5 dB.

What the hearing needs:

| Mechanism | Address | Setting |
|---|---|---|
| MAC receiver | `0x820e3000` `[9]` | `0`. With the MAC's receiver off the capture block delivers only zeros |
| Path 1 | bank 1 `0x1e4`, `0x1e8` | receive mode `0x3fb0b`, held. For port 0 it is `0x3fbc3` |
| Capture block | `0x80021090`, `0x800210b4` | control, and write cursor in units of four bytes |
| Receive filters and chain | `0x830a3008`, `0x830a1000` to `0x830a1008`, `0x830ad440`, `0x830ad448`, `0x83088200` | as BirriaSDR sets them for a capture |

**A clean start can be told from a [noisy one](noisy-starts.md) this way, without a second radio.** The converter's noise itself is too weak to see. But the signal is known, so it can be subtracted, and the rest can be compared with single bits of I and Q arriving late. In 78 starts of 3.8 ms the share explained by late bits was at most 0.00014 in clean starts and at least 0.0059 in noisy ones. A HackRF on the same cable gave the same verdict in all 78, of which 23 were noisy. The last 30 were judged with a limit fixed beforehand.

This check is not part of the repository's host code, because the right moment of the arm write has replaced it for the default rate. The command is in the program and in the [emulator tests](../tests/test_firmware.py). Someone who wants to bring it to a Flipper One would have a self-test for the whole transmit chain.

## Two ports, one oscillator

Both paths run on the same synthesizer. That makes the adapter a small vector measuring device: send a known signal on one port, record it on the other, and compare.

- The frequency difference is 0.3 Hz in the median, the resolution of a 1.6 ms capture.
- The phase stayed within 0.4 degrees (0.13 degrees rms) over nine loads, nine tunings and two runs 17 minutes apart.
- **A sweep of 17 frequencies from 2403 to 2481 MHz and back** gave the same answer twice: within 0.9 degrees (0.32 rms) and 0.4 dB at every frequency. The path delay came out as 3.16 and 3.14 ns. The difference of 0.019 ± 0.008 ns corresponds to about 4 mm of cable.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/ports-dark.png">
  <img alt="Level and phase between the ports at 17 frequencies from 2403 to 2481 MHz, two passes. The level falls by 3.8 dB. The phase, without a delay of 3.16 ns, stays within minus 1.2 and 2 degrees. Both passes lie on top of each other." src="images/ports-light.png">
</picture>

The leak from port 0 to port 1 over the 2.4 GHz band, measured twice ([`ports.csv`](../data/ports.csv)).

What was measured there is only the leak inside the adapter. Nothing connected the ports. A cable, a filter or an antenna between them has not been measured yet. That experiment needs attenuators between the ports and is one of the [open questions](open-questions.md).

## Receiving

The receive part is the work of others, see [related work](related-work.md). What we can add are measurements on this adapter:

| Test | Result |
|---|---|
| 40 million values per second for 60 s, one port | 2.4 billion values, none missing |
| Runs of exact zeros in the data | none with the packet detectors off (`0x83088200` `[22:21]`). BirriaSDR-research reports 0.5 to 1.4 % zeros with them on |
| Both ports at once, 320 MB/s, USB 3 | 55 s without a gap. With other heavy work on the computer one gap of 80 ms |
| A 5G cell of 5 MHz sent by a HackRF, 18.0 Mbit/s, recorded | 8,979 of 9,000 blocks right |
| A minute of video over that 5G cell, decoded live | 53,040 of 53,093 blocks right |
| The same with encoding, sending and receiving all live | 53,054 of 53,100 blocks right. From a byte going in to coming out: 89 ms in the median, 99 % within 93 ms |

A second adapter model with the same chip, an ALFA AWUS036AXM, also starts the program cold and receives with it: 55 s on both ports at 2424 MHz, 2.2 billion values, no gap. Its chip and crystal registers read the same as those of the EDUP. It has also been the receiving end of a [two-way link](results.md#two-way-link). Its clock is 8 to 9 ppm away from the EDUP's, about 20 kHz at 2.4 GHz, more than our 5G reader copes with (18 kHz), so the link takes that off first. Nothing was sent with it, and its sensitivity was not measured.

## Not possible yet

- **Sending and receiving at the same time for longer than 1.6 ms.** The capture block and the player use the same memory. With three laps instead of five both would fit (calculated). One CPU would then have to serve both, and the player is timed to the cycle.
- **Sending and receiving on different frequencies at once.** The analog chip has two synthesizers that tune independently (reported by hydraSDR). Whether one can transmit while the other receives is open.
