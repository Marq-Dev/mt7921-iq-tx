# Safety

This is a transmitter without a certificate and without a filter. Everything in this repository was measured over a cable, and that is where the software belongs until you know what your adapter sends.

> [!WARNING]
> Do not connect an antenna. Not for a quick test either. What may be sent on the air is a question of law, and [below](#on-the-air) are the technical reasons.

## Wiring

```mermaid
flowchart LR
    port0["Adapter, port 0"] --> pad1["20 dB"] --> pad2["10 dB"] --> pad3["6 dB"] --> receiver["HackRF One<br/>receives only"]
    port1["Adapter, port 1"] --> small["3 + 2 + 1 dB"] --> open["open end"]
```

The attenuators protect the receiver. The calculation for a HackRF One:

| | |
|---|---|
| Strongest signal the receiver can take | −5 dBm (its documentation) |
| Attenuators, nominal | 36 dB |
| The same at worst, with tolerances and mismatch, in any order | 35.5 dB |
| Power that would reach the limit | 30.5 dBm, or 1.1 W, from one port |
| What the adapter is rated for | 19 to 20 dBm |
| At the receiver at 20 dBm | −15.5 dBm, 10 dB below the limit |

Before the first transmission:

1. Find out what your receiver can take. For one that takes less than −5 dBm, add attenuation.
2. Look at the power rating of the first attenuator. It gets everything the adapter sends, up to 0.1 W.
3. Screw everything together before you plug the adapter in. Close the second port with attenuators or a 50 Ω termination, because the vendor firmware can send on both.
4. On a HackRF switch the RF amplifier and the antenna power off, and begin with low gain.
5. Begin with `--level -20`.

If nothing arrives, swap the two ports. Do not take attenuators out to find a missing signal. Raise the receiver's gain instead.

A cable is not a shielded room. The adapter's case and thin cables let a little out, so stay at low power and in a band where a little does no harm.

## On the air

What leaves the adapter is more than the signal you asked for:

| Route | What else goes out |
|---|---|
| [Direct samples](direct-iq.md) | Copies of the signal at every multiple of the value rate, the first ones 14 to 19 dB weaker. A weak carrier. No listening before sending |
| [Tone hopping](tone-hopping.md) | About a fifth of the power, anywhere within 80 MHz. No listening before sending |
| [Wi-Fi frames](wifi-frames.md) | A whole Wi-Fi channel, up to 97 % of the time. The chip listens before it sends, but nobody else gets a fair share |

The adapter's approval covers it with the vendor's firmware and Wi-Fi signals. It does not cover this. In most countries the Wi-Fi bands are free of licenses only for approved equipment. Television, 4G and 5G signals are not allowed on the air without a license for the spectrum at any power, and phones nearby would see such a cell. Radio amateurs may use parts of these bands under the rules of their country. We cannot give legal advice.

Never use any of this to disturb others or to imitate somebody's network or device. We do not accept contributions made for that, see [contributing](../CONTRIBUTING.md).

## For the adapter

- Nothing here writes to permanent memory. The program lives in RAM, and all registers it sets are volatile. After unplugging, the adapter is as before. The controls of the chip's permanent memory (`0x130` to `0x148` in the bank that both ports share) are never written, and [a test](../tests/test_session.py) watches over that.
- If the chip hangs, unplug it and plug it in again. That always helped so far.
- While it plays, the program runs the chip's bus at 160 MHz, twice its clock at rest. That is no overclock: the vendor firmware chooses the same setting for captures 80 MHz wide (read there), and the MT7922 rests at it (reported by waybeam-sdr). Faster settings are one. We ran them for a few seconds with the transmitter off, and nobody can promise that they do no harm.
- One minute of continuous transmission is the longest we tried.

## For other people's privacy

A recording of the 2.4 GHz band contains the traffic of everybody around you, even through a cable. Do not attach raw recordings to an issue. Numbers, spectra and decoded text of your own signal are enough. `mt7921tx check` leaves out serial numbers and addresses, so its output can be shared as it is.
