# Signals inside Wi-Fi 6 frames

An ordinary Wi-Fi 6 frame is 20, 40 or 80 MHz wide. If its payload bits are chosen well, the frame's waveform is a good copy of another signal. The adapter then transmits something else, with the vendor firmware and with frames that are valid Wi-Fi. This is the widest route we have: 18.8 MHz in a 20 MHz channel, against 5.4 MHz for [direct samples](direct-iq.md). It has pauses, and rules for where a signal may lie.

> [!NOTE]
> The idea is older than this project. WEBee (2017) sent Zigbee and BlueFi (SIGCOMM 2021) sent Bluetooth from Wi-Fi hardware, and there is a patent on the latter, US 12,671,618. We borrowed no code from them. [Related work](related-work.md) has the links.

## What makes it possible

**The scrambler is predictable.** Between payload and modulator a scrambler flips bits, and its start value changes with every frame. On this chip the register holds 127 when the vendor firmware is loaded and is never set again. Each frame goes on where the last one ended. Three runs with 128 readable frames and predictions written down before sending: 128 right (measured). With joined frames the register moves on by all data bits up to the last quarter symbol that is needed. [`joined.py`](../src/mt7921tx/frames/joined.py) counts them.

**The guard interval only hurts where somebody looks.** Each Wi-Fi symbol begins with a copy of its own end, and eight pilot carriers per 20 MHz are fixed. A signal that is read everywhere therefore keeps an error of about −7 to −8 dB. Most signals are not read everywhere. The encoder asks for the right waveform only inside the bands that count, and lets a least-squares solution fill the rest so that every symbol repeats its end by itself.

**The error correction leaves room.** With 1024-QAM and LDPC 5/6 a sixth of the bits are check bits. The encoder places them on carriers where they do little harm, one code word after the other, and solves the frame's own checksum along with them. Addresses are made up anyway, so 138 of their 144 bits shape the signal, too.

## Rules for a signal

These hold for [`mt7921tx.frames`](../src/mt7921tx/frames), which makes 20 MHz frames:

| | |
|---|---|
| Input | Complex values, 20 million per second after conversion. The middle of the signal is the middle of the channel |
| Bands | Anywhere within 18.8 MHz. Each up to 1 MHz wide, or up to 1.8 MHz between two pilots, with at least 0.1 MHz between two bands |
| Keep away | 0.07 MHz from the middle and from the pilots at 1.72, 3.75, 7.03 and 9.06 MHz on both sides |
| Time | One transmission of 0.41 ms, then the signal is missing for 0.08 ms. With `--symbols 124` 1.64 ms and 0.09 ms. The signal goes on underneath, so nothing shifts |
| Waits | The chip listens before it sends. If it hears someone, it waits, and everything after that comes later |
| Error | −14 to −21 dB over a cable. The more the bands fill the channel, the larger. For one signal across the whole channel see [below](#one-signal-across-the-whole-channel) |

```sh
# Calculated, needs no adapter
python3 -m mt7921tx.frames make signal.cf32 signal.frames --rate 20e6 --bands=-5.4:1,2.7:1
# Channel and power table
python3 -m mt7921tx.frames ask
# Checks everything, sends nothing
python3 -m mt7921tx.frames send signal.frames --channel 4
# Sends
python3 -m mt7921tx.frames send signal.frames --channel 4 --transmit
```

## Joining frames without a partner

One frame holds at most about 7,900 bytes. Longer transmissions need joined frames (A-MPDU). Normally two stations agree on that first. On this chip the agreement exists only in the driver, and the hardware joins whatever its tables allow (measured). What it takes:

| Mechanism | Address | Setting |
|---|---|---|
| Descriptor | | no "fixed rate", no "HTC exists", no "no block ack", no "no acknowledgement" |
| Station table, entry 19 | `0x820d8000 \| 19 << 8` | rate, width and guard interval. Joining allowed for the traffic number. No request to send |
| Fetch ahead | `0x820c0284` `[22]` | `1`. Named `DIS_AUTORATE_TXP_REQ` in the vendor's header. Without it the chip fetches a frame only after the last one has ended and fills 60 to 142 μs with empty delimiters. SQ6EMM found this bit on the MT7996 |
| Response wait | `0x820e40cc` `[31:16]` | microseconds to wait for an answer that never comes, 56 at the start |
| Joining limit | `0x820e2028` `[15:8]` | frames in one transmission |
| Random wait | command `0x1d` | the driver's own "set EDCA parameters", with no random part |

The pause between two transmissions is then 35 μs after one frame, 44 μs after four and 53 μs after eight, with a response wait of 8 μs. Keeping the channel for a while (TXOP) shortens it to 16.7 μs, with up to 67 single frames in a row in 32 ms. For joined frames it changes nothing: 53.2 μs with and without (measured, one run). [`send.py`](../src/mt7921tx/frames/send.py) sets these registers, keeps the chip's memory full, checks rate, width and power as the radio reports them, and puts everything back.

## Power

The command `iw … set txpower` has no effect in monitor mode, although it returns no error (measured). The limit for radiation exposure (SAR) does reach the firmware: asked for −10 dBm the chip reports −8.5 dBm, asked for −16 it reports −14.5 dBm. These are the chip's own figures. `send` asks the firmware for its power table first and refuses to start if any rate that could go out is above `--most-dbm`, −14 by default. The first eight transmissions after each channel change go out before the power control acts, about 5 dB stronger at 2.4 GHz.

## Measured

| Signal | Width used | Result |
|---|---|---|
| Random signals in 48 frames | 5.0 of 8.6 MHz | error −20.6 dB, −22.5 dB calculated |
| The same with every part read | 8.6 MHz | −6.6 dB, as calculated |
| 38 channels of 200 kHz | 7.6 of 18.7 MHz | −18.6 dB |
| 26 QPSK channels, made live by GNU Radio, 5 s | 18 MHz | 10,253 of 10,253 transmissions, 99.65 % of 23.9 million symbols right |
| The same in longer transmissions | 18 MHz | signal present 94.9 % of the time, 99.55 % of 27.0 million symbols right |
| A 5G cell of 20 MHz, made live, 5 s | 40 of 51 resource blocks | 30.2 Mbit/s, 9,434 of 9,500 blocks right, 15.0 MB of video byte for byte |
| Two 5G cells in 40 MHz, 1.02 s | 34 MHz | 75 Mbit/s for both. 1,654 and 1,219 of 1,900 slots right |
| Four 5G cells in 80 MHz | | 18.5 Mbit/s. 16 of 16 slots right |
| Bluetooth LE packets on five channels beside a 5G cell | | 167 of 180 packets right |
| Satellite TV at 25.5 Mbit/s, made live by GNU Radio, 5 s | 17 MHz, one carrier | all 74,002 packets right |
| 21 signals of eleven kinds, live, 10 s | 12.5 MHz in all | each kind read by a receiver, most of them by programs that are not ours. [Results](results.md#many-protocols-at-once) has the table |

The 40 and 80 MHz runs, the 5G cells, satellite TV and the live encoder used lab programs that are not in this repository. The cells link to srsRAN, which is under the AGPL. The frame encoder, the joining and the sender here are the same method for 20 MHz.

### One signal across the whole channel

An error of −8 dB sounds useless, and for most signals it is. Satellite television is made for worse. DVB-S2 with 8PSK 2/3 needs 6.6 dB, and the receiver reported 8.3 to 8.4 dB. One carrier 17 MHz wide, 14.16 million symbols per second, came live from GNU Radio on December 29, 2026 at 2432 MHz:

| Kind | Length | Waits for others | Read by gr-dvbs2rx |
|---|---|---|---|
| 8PSK 3/5, 22.9 Mbit/s | 5 s | 4 | 67,917 of 68,022 packets (99.85 %) |
| 8PSK 3/5, 22.9 Mbit/s | 10 s | 6 | 124,929 of 125,087 (99.87 %), from 1.0 s on |
| 8PSK 2/3, 25.5 Mbit/s | 5 s | 1, of 8 μs | all 74,002 |

Counted from the first to the last right packet. Two ideas make it work:

- **The pauses hide in the standard's own dummy frames,** which every receiver throws away. The symbol rate is chosen so that two television frames and one dummy frame last exactly as long as from one transmission to the next. Each pause then falls into the dummy frame, with 66 μs to spare on both sides.
- **A quiet channel was chosen first,** by listening to each one for a while without sending. The chip's waits are what costs packets, 1.7 to 1.8 ms of signal each.

The weak spot is the receiver's start: it took 0.07 to 1.05 s to its first right packet, mostly because of the 34 kHz between the oscillators of the two radios.

## The hard part: getting the firmware to yourself

The sender talks to the vendor firmware directly over USB. For that the firmware has to run, set to the right channel, width and power, while no driver holds the adapter. We did this with a virtual machine:

1. Linux in the virtual machine loads the firmware and sets it up:

   ```sh
   iw phy phy0 set antenna 0x1 0x1
   iw dev wlan0 set type monitor
   ip link set wlan0 up
   iw dev wlan0 set channel 4 HT20
   iw phy phy0 set sar_specs 0 0:-64          # power limit for the 2.4 GHz range, in steps of 0.25 dBm: −16 dBm
   ```

   The lab made the last call with a small netlink program, because its `iw` had no such command. Version 6.7 has it. We have not tried that one.

2. The virtual machine loses the USB device while the interface is up. The driver has no chance to shut the firmware down.
3. The host opens the adapter, without the driver, and sends.

**On plain Linux this does not work as it stands.** When mt76 lets go of the adapter, `mt792xu_disconnect` stops the radio and resets the Wi-Fi subsystem (read from source). Ideas that nobody here has tried: a detour over `usbip` on the same machine, or a module that skips that reset. A patch that makes this simple would be a very welcome contribution.

Other things that cost us time:

- The adapter must go straight from the virtual machine to the host. After it had been plugged into a machine without a driver in between, the firmware gave no answers (seen once).
- If a receive or transmit program held the radio paths before, the vendor firmware sends without anything coming out. The paths have to be let go first, see [receive and transmit](receive-and-transmit.md#held-paths).
- The first transmission after switching the transmitter on is only 20 MHz wide, whatever is set. SQ6EMM saw the same on the MT7996.
- A frame of 11,218 bytes broke off after 30 μs, and the chip took no more frames until the firmware was loaded again. 7,790 bytes work.
- At 80 MHz the chip leaves gaps of empty delimiters behind joined frames, always the same number for the same sizes. It seems to need about 10 μs for each frame, plus 1 μs for every 82 bytes. A frame that is over sooner on the air is followed by filling. This fits the 17 gaps we measured within 5 μs.
- Guard interval code 3, reserved in the standard, gives 0.4 μs. Other receivers then stay silent longer, because the header announces another length.

## Good neighbors

Such frames are real transmissions in a Wi-Fi channel. The chip still listens before it sends and waits for others, and the sender never switches that off. But without random waits and with 97 % of the time on the air, nobody else gets a fair share of the channel. Keep it in a cable.
