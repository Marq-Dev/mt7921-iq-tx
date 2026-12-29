# Documentation

Start with [setup](setup.md) if you have an adapter, or with [direct I/Q samples](direct-iq.md) if you want to know how it works.

| Page | What it answers |
|---|---|
| [Setup](setup.md) | How do I get from an adapter in a drawer to a tone on a receiver? |
| [Safety](safety.md) | How do I connect it without breaking anything or disturbing anyone? |
| **How it works** | |
| [Direct I/Q samples](direct-iq.md) | How do arbitrary samples get out of a Wi-Fi chip, and how fast? |
| [Noisy starts](noisy-starts.md) | Why are some transmissions 9 dB noisier than others, and what cures it? |
| [Tone hopping](tone-hopping.md) | How does it reach all 40 Bluetooth channels without retuning? |
| [Signals inside Wi-Fi 6 frames](wifi-frames.md) | How does an ordinary Wi-Fi frame carry television, 5G or 21 signals at once? |
| [Receive and transmit](receive-and-transmit.md) | How does one adapter do both, and why does it fall silent after receiving? |
| [Registers](registers.md) | Which register does what? |
| **Findings** | |
| [Results](results.md) | What was sent, who read it, and how well? |
| [Flipper One](flipper-one.md) | What would it take on that device, and which tests tell the most? |
| [Open questions](open-questions.md) | What is not known, and what does it take to find out? |
| [Related work](related-work.md) | Who found what first, and what did we take from it? |

The tables behind the figures are in [`data/`](../data). Each code folder has a page of its own: [`firmware/`](../firmware), [`soapy/`](../soapy), [`integrations/birriasdr/`](../integrations/birriasdr), [`examples/`](../examples).

## How sure is it?

Every claim here says what it rests on:

| Word | Meaning |
|---|---|
| measured | Seen on our adapter, over a cable, with the receiver named beside it. If nothing else is said, a number is of this kind |
| reported by … | Measured by someone else, not checked by us |
| read from source | Found in published code, or in the chip's boot ROM |
| read in the vendor firmware | Found by reading the firmware that MediaTek publishes for this chip, and told in our own words. See the [firmware policy](../FIRMWARE-POLICY.md) |
| calculated | A simulation, the emulator or arithmetic. A simulation is not evidence of a radio signal |
| inferred | Our explanation of what we saw. It may be wrong |
| untested | Written down or built, but nobody has tried it on hardware |

Dates and times are in UTC. "Our adapter" is always the same EDUP EP-AX1672. The error of a signal is its error vector magnitude in dB: −20 dB means that a tenth of the amplitude is wrong.
