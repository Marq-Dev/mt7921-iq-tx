# Data

The tables behind the figures in the documentation, in small text files instead of raw recordings. [`draw.py`](draw.py) makes the figures from them:

```sh
pip install matplotlib
python3 data/draw.py                 # all four, for light and dark pages, into docs/images
```

All were measured on December 28 and 29, 2026, with an EDUP EP-AX1672 as the transmitter and a HackRF as the receiver, over a cable with 36 dB of attenuation.

## band-spectrum.csv and band-signals.csv

Figure: [21 signals in one Wi-Fi channel](../docs/results.md#many-protocols-at-once).

| Column | Meaning |
|---|---|
| `offset_mhz` | distance from the middle of the channel at 2442 MHz |
| `received_db` | averaged power density. 0 dB is the average of the 21 bands |
| `receiver_noise_db` | the receiver's noise before the transmissions, on the same scale. The spike at −2 MHz was there before we sent |
| `middle_mhz`, `width_mhz`, `signal` | the 21 signals, in the second file |

From 14 transmissions of 3.3 ms, received at 20 million values per second. The first 60 μs of each are left out, because there the frame's header is sent. Each transmission is scaled to the same power in the bands, since the first ones after a channel change are 5 dB stronger. The bands cover 12.49 MHz and hold 55 % of the power.

## starts.csv

Figure: [clean and noisy starts](../docs/noisy-starts.md#our-confirmation).

| Column | Meaning |
|---|---|
| `load` | number of the program load, 1 to 6 |
| `moment` | when the transmit path was armed, 0 to 7 CPU cycles |
| `noise_db` | noise just beside the signal at the receiver, 2.6 to 2.75 MHz from the middle. 0 dB is the power density of the signal at 0.3 to 2.1 MHz |
| `noisy_by_second_port` | what the adapter's second port heard: `yes`, `no`, or empty if it was not asked |

## ports.csv

Figure: [from one port to the other](../docs/receive-and-transmit.md#two-ports-one-oscillator).

| Column | Meaning |
|---|---|
| `mhz` | frequency of the oscillator |
| `pass` | 1 on the way up, 2 on the way back |
| `level_db`, `phase_deg` | the leak from port 0 to port 1 against the first point of the first pass. The figure takes out the phase of a delay of 3.16 ns |

## channels.png

Figure: [40 channels without retuning](../docs/tone-hopping.md#measured).

A picture as a table: 8-bit gray, 800 × 192 pixels. Four plays of 200 columns each, one column per 100 kHz, from 2401 to 2481 MHz. One row per 20 μs. The level in dB is `value / 4 − 63.75`, and 0 dB is the strongest point. Each pixel is the median over 76 repeats, which takes out the other traffic in the room. The leak of the oscillator at 2441 MHz lies on the edge between two plays, and the figure cuts it off.
