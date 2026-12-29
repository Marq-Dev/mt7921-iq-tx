# Related work

This project stands on what others found and published, most of it in the last three months of 2026. This page says who found what and what we took from it. [NOTICE](../NOTICE) has the licenses of the code we built on.

> [!NOTE]
> Is your work missing here, or described wrongly? Please open an issue. We would rather correct this page than be right by accident.

## Transmitting with this chip family

In the order in which the projects published, as far as we can tell from their repositories:

| Project | Chip | What it showed |
|---|---|---|
| [n0p/mt7921-re](https://github.com/n0p/mt7921-re), October 16 | MT7921AU | The generator's constant is a live, linear I/Q converter. Tones from it at up to 1.45 million values per second, seen with a USRP. One write takes 238 ns |
| [mbound/hydraSDR](https://github.com/mbound/hydraSDR), November 26 | MT7921AU | Arbitrary I/Q from an open program, about 4.1 million values per second by its own account, on both ports |
| [snokvist/waybeam-sdr](https://github.com/snokvist/waybeam-sdr/tree/main/mediatek), `mediatek/`, from December 18 | MT7922, MT7921 on PCIe | Streams of any length from an open program. Up to 5.85 million values per second on the MT7921, more on the MT7922. The bus clock, the offset of 1,024, the cause of [noisy starts](noisy-starts.md), any frequency of both bands, and a two-way data link between the two chips |
| [sq6emm/w1700k-sdr](https://github.com/sq6emm/w1700k-sdr), December 20 | MT7996 | The same constant in a Wi-Fi 7 router, 16 million values per second. A transmitter for radio amateurs with its own web page. Wide waveforms through ordinary frames |
| [MtkWifiRev/Mtk79ICAP](https://github.com/MtkWifiRev/Mtk79ICAP), December 25 | MT7921AU | Pictures for a waterfall display, sent by a patch of the vendor firmware |

Our own measurements began on December 25, 2026, after all of these. Neither the register nor the idea of using it is ours.

## What we took

| From | What | Where it is here |
|---|---|---|
| waybeam-sdr | Start of the chip program, mailbox, timed player, aimed download agent. The order of the steps on the host. The pulse that ends the weak carrier. Settings of the analog chip from two other devices | [`firmware/`](../firmware), [`player.py`](../src/mt7921tx/player.py), [`generator.py`](../src/mt7921tx/generator.py), the values marked W and U in the [list for cold starts](../src/mt7921tx/data/general_settings.txt) |
| BirriaSDR | Loading a program through the boot ROM, the bridge to the analog chip, the synthesizer sequence, the capture | [`boot.py`](../src/mt7921tx/boot.py), [`analog.py`](../src/mt7921tx/analog.py), [registers](registers.md) |
| BirriaSDR-research | The receive program and its host side, without which one adapter could not do both | [`firmware/include/receive.inc`](../firmware/include/receive.inc), [`integrations/birriasdr`](../integrations/birriasdr) |
| hydraSDR | The start of the clocks, more settings, and proof that this was worth trying | [`settings.py`](../src/mt7921tx/settings.py), the values marked H and C in the [list for cold starts](../src/mt7921tx/data/general_settings.txt) |
| mt76, the Linux driver | USB requests, commands and descriptors of the vendor firmware | [`send.py`](../src/mt7921tx/frames/send.py), [`descriptor.py`](../src/mt7921tx/frames/descriptor.py) |
| gen4m, the vendor's Android driver | Names of registers and fields | [registers](registers.md) |
| w1700k-sdr, both versions | What the state word of a radio path means. The bit that lets the chip fetch the next frame early | [Held paths](receive-and-transmit.md#held-paths), [joined frames](wifi-frames.md#joining-frames-without-a-partner) |
| mt7921-re | Facts to compare with. The repository has no license, so we took no code and no text | [How fast](direct-iq.md#how-fast) |

## Receiving

[BirriaSDR](https://github.com/luigifcruz/BirriaSDR) by Luigi Cruz made the MT7921AU a receiver with 80 million values per second in October 2026. [BirriaSDR-research](https://github.com/Tangy-Soup/BirriaSDR-research) added both ports, a fast change of frequency and packet decoders on the same adapter model as ours. [mt7922-sdr](https://github.com/unstablerobotgf/mt7922-sdr) did the same for the MT7922 on PCIe, [Mtk79ICAP](https://github.com/MtkWifiRev/Mtk79ICAP) for the MT7921AU with the vendor firmware running, and [w1700k-sdr](https://github.com/h0m3us3r/w1700k-sdr) by h0m3us3r for the MT7996 at 320 million values per second. Waybeam-sdr receives with a freshly plugged-in MT7921AU too, [without a kernel module](https://github.com/snokvist/waybeam-sdr/tree/main/src/mt7921u). Its transmitter is for the PCIe cards so far. Flipper Devices keeps [a fork of BirriaSDR](https://github.com/flipperdevices/BirriaSDR/tree/flipper-devel) for the Flipper One.

Some articles about them: [Hackaday](https://hackaday.com/2026/10/18/turning-a-wi-fi-adapter-into-an-sdr/), [RTL-SDR blog on the Flipper One](https://www.rtl-sdr.com/flipper-one-update-built-in-wi-fi-chip-turned-into-an-sdr-with-birriasdr/), [CNX Software on the W1700K](https://www.cnx-software.com/2026/10/16/w1700k-sdr-turns-a-wi-fi-7-router-into-a-320-msps-software-defined-radio-receiver/).

## Signals inside Wi-Fi frames

| Work | Idea |
|---|---|
| [WEBee](https://tianhe.cs.umn.edu/CTC/), MobiCom 2017 | Payload bits of a Wi-Fi frame chosen so that a Zigbee receiver reads a packet |
| [BlueFi](https://rtcl.eecs.umich.edu/rtclweb/assets/publications/2021/sigcomm21-cho.pdf), SIGCOMM 2021 | The same for Bluetooth, on unchanged Wi-Fi hardware |
| [TransFi](https://pittisl.github.io/publication/2022-transfi), MobiSys 2022 | Custom waveforms from commodity Wi-Fi by adding up several antennas |
| [Unique word OFDM](https://arxiv.org/abs/1001.1298), 2010 | Redundant carriers chosen so that the end of each symbol takes a wanted value |

The last one is close to what our encoder does with the guard interval: it lets the parts of the band that nobody reads absorb the repetition. We have not seen that done with ordinary Wi-Fi frames before, but our search was not deep.

There are patents in this field. We know of [US 10,749,991](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/10749991) on emulation between radio technologies and [US 12,671,618](https://image-ppubs.uspto.gov/dirsearch-public/print/downloadPdf/12671618) on Bluetooth signals from Wi-Fi hardware. We have not studied them and cannot say what they cover. Whoever builds a product should.

## What seems to be new here

To the best of our knowledge, and with the same request for corrections:

- A minute of gapless samples over USB from a program on the host, a Mac in our case, with other people's receivers as judges.
- One program that receives, transmits and receives again without a reset, and what receiving leaves behind.
- The adapter as its own measuring device: one port hears the other, with a stable phase.
- Signals put together from the generator's tones, on any channel of the 2.4 GHz band without retuning.
- The start value of the frame scrambler on this chip, which makes long series of prepared frames predictable. And joined frames without a partner.
