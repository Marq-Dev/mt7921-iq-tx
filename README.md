# mt7921-iq-tx

**Arbitrary I/Q transmit on the MediaTek MT7921AU, the Wi-Fi 6E chip in common USB adapters and in the Flipper One.**

[BirriaSDR](https://github.com/luigifcruz/BirriaSDR) made this chip a receiver. This repository is about the other direction: an open program that runs on the chip, host tools, a register map, conducted measurements and a list of what is still unknown.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/band-dark.png">
  <img alt="Spectrum of one Wi-Fi channel as received: 21 signals, among them Bluetooth, FM radio, LoRa, a 4G cell, digital radio, satellite TV and Zigbee." src="docs/images/band-light.png">
</picture>

One adapter, one Wi-Fi channel, 21 signals at once, recorded over a cable. Other people's receivers, such as welle.io, gr-dvbs2rx, redsea and gr-lora_sdr, read [most of them](docs/results.md#many-protocols-at-once).

> [!IMPORTANT]
> This is research code for use over a cable. Only one adapter has transmitted so far, and most measurements were made with our lab tools. The host code here is a cleaned-up version of them. It has [played a tone and noise](docs/results.md#with-the-code-in-this-repository) on the real adapter. Cold starts, SoapySDR, receiving, tone lists and Wi-Fi frames have so far only run against a pretended one. Read [safety](docs/safety.md) before you transmit.

## Three ways to transmit

| | [Direct samples](docs/direct-iq.md) | [Tone hopping](docs/tone-hopping.md) | [Wi-Fi 6 frames](docs/wifi-frames.md) |
|---|---|---|---|
| Idea | The chip's CPU writes the constant of the PHY's test generator, up to 6 million times per second | The same generator's tones, a new one every 187.5 ns | Payload bits chosen so that the frame's waveform is another signal |
| Best for | anything up to 5 MHz wide | narrow signals that jump across the band | wide signals, or many at once |
| Width | 4.8 MHz at 5.33 million values per second, 5.4 MHz at 6.0 million | 1 MHz, anywhere in 78 MHz without retuning | up to 18.8 MHz in a 20 MHz channel |
| In time | no gaps, tested for a minute | no gaps, tested for ten seconds | pauses of about 0.1 ms after every 0.4 to 3.3 ms |
| Error | [−20 dB](docs/results.md#quality-of-direct-samples), or −25 to −27 dB as a 5G receiver sees it | −16 to −19 dB | −14 to −21 dB, −8 dB when one signal fills the channel |
| On the chip | open program in [`firmware/`](firmware) | open program in [`firmware/`](firmware) | vendor firmware |

The open program also contains BirriaSDR-research's receiver. One adapter can [change between sending and receiving](docs/receive-and-transmit.md) in 0.09 to 0.23 s, without a reset and without being unplugged.

## What came back

| Signal | Received | Receiver |
|---|---|---|
| Digital TV, DVB-T at 17.0 Mbit/s, one minute | 99.98 % of 669,744 packets | GNU Radio |
| American digital TV, ATSC at 19.39 Mbit/s, one minute | 99.85 % of 773,136 packets | GNU Radio |
| 5G cell, 5 MHz, 22.6 Mbit/s, one minute | 99.6 % of 54,000 blocks | srsRAN's library |
| QPSK, live from GNU Radio through SoapySDR, 30 s | no wrong bit in 29,916,271 | GNU Radio |
| Satellite TV, 17 MHz wide, 25.5 Mbit/s, live in Wi-Fi frames, 5 s | all 74,002 packets | gr-dvbs2rx |
| Bluetooth LE packets on all 40 channels, no retuning | 3,119 of 3,120 packets | ours |

[Results](docs/results.md) has all of them, with what did not work.

## Findings that may save you time

- **A few CPU cycles decide how clean a transmission is.** Many starts were 9 dB noisier than the others until the write that arms the transmit path got its own place in time. Waybeam-sdr found the cause, and we could confirm it: [noisy starts](docs/noisy-starts.md).
- **A cold start needs no vendor firmware.** Some 770 [register settings](docs/setup.md#cold-start) bring up the radio of an adapter that was just plugged in. The list is made for any adapter with this chip and has worked on ours.
- **There is no hidden fast way in, as far as software knows.** Nearly all of the boot ROM and the vendor firmware could be decoded, and nothing in them feeds the transmitter samples from memory. [Where we looked](docs/open-questions.md#another-way-into-the-transmitter).
- **After receiving, the adapter can fall silent.** The receiver leaves the radio paths held, and no reset clears that. What is sent afterwards goes nowhere. The vendor firmware does not clear it either. A few register writes [let go of them](docs/receive-and-transmit.md#held-paths).
- **The adapter can hear itself.** One port records what the other sends, on the same oscillator, with a phase stable to 0.4 degrees. That tells a clean start from a noisy one [without a second radio](docs/receive-and-transmit.md#listening-to-yourself).
- **The scrambler of this chip is predictable,** and joined frames need no partner. Together they make [long prepared transmissions](docs/wifi-frames.md#what-makes-it-possible) possible.

## Try it

Everything up to the last line works without a radio or leaves the transmitter off. [Setup](docs/setup.md) explains each step.

```sh
git clone https://github.com/Marq-Dev/mt7921-iq-tx && cd mt7921-iq-tx
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
python -m unittest discover -s tests                       # needs no adapter
firmware/toolchain.sh && firmware/build.py --check         # builds the chip program
mt7921tx check --cold                                      # starts it, generator off
mt7921tx play tone:250000 --level -20 --cold --transmit    # sends, over a cable
```

The option `--cold` is for an adapter that was just plugged in. Leave it out if the ordinary Wi-Fi driver has run since then.

GNU Radio and other programs that speak SoapySDR can send through [`soapy/`](soapy).

## What is where

| Folder | Contents |
|---|---|
| [`docs/`](docs) | How it works, results, registers, setup, open questions |
| [`firmware/`](firmware) | The program for the chip in NDS32 assembly, its build, and an emulator that counts cycles |
| [`src/mt7921tx/`](src/mt7921tx) | The host side in Python with a little C: USB, start, player, streams, tones, Wi-Fi frames |
| [`soapy/`](soapy) | SoapySDR module and a GNU Radio example |
| [`integrations/birriasdr/`](integrations/birriasdr) | A receiver built from BirriaSDR-research that shares the chip with the player |
| [`examples/`](examples) | A test that plays, records with a HackRF and compares. Bluetooth LE packets, as samples and as tones |
| [`data/`](data) | The numbers behind the figures |
| [`tests/`](tests) | Offline tests against a pretended adapter |
| [`site/`](site) | One page for the web, with the figure above to explore |

There is no vendor firmware here, and no compiled image either. The [firmware policy](FIRMWARE-POLICY.md) says why.

## Taking part

The most useful thing is a second adapter. What we know comes from one, and a [board report](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose) takes an evening. Four of its seven tests transmit nothing.

If you work on the **Flipper One**, start with [its own page](docs/flipper-one.md): what is the same, what is not, and how this could fit into BirriaSDR. [Open questions](docs/open-questions.md) lists everything else, sorted by effort. [Contributing](CONTRIBUTING.md) says what makes a result useful to others.

## Standing on shoulders

This work builds on [waybeam-sdr](https://github.com/snokvist/waybeam-sdr) and mt7922-sdr, on [BirriaSDR](https://github.com/luigifcruz/BirriaSDR), [BirriaSDR-research](https://github.com/Tangy-Soup/BirriaSDR-research) and [hydraSDR](https://github.com/mbound/hydraSDR), and on the Linux driver [mt76](https://github.com/openwrt/mt76). The transmit register was published first in [mt7921-re](https://github.com/n0p/mt7921-re). [Related work](docs/related-work.md) says who found what and what we took from whom.

## License

[MIT](LICENSE), with parts under BSD-3-Clause-Clear and one example under GPL-3.0-or-later. Every file names its license, and [NOTICE](NOTICE) has the credits.

This project is independent of MediaTek and Flipper Devices. The names belong to their owners. What may be transmitted, where and with which license is your responsibility.
