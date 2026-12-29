# The program on the chip

About 1,900 lines of NDS32 assembly that run on the Wi-Fi MCU of the MT7921 in place of the vendor firmware. The chip's boot ROM loads the program over USB into RAM. Nothing is patched and nothing is stored, so unplugging the adapter removes it.

| Command | | What it does |
|---|---|---|
| 1 | registers | Up to 20 reads or read-modify-writes. All setup from the host goes through this |
| 8 | play I/Q | Values from the ring to the generator's constant `0x8308fc08`, each at its own CPU cycle, for as long as the host sends more |
| 9 | receive | Continuous I/Q to the host, from BirriaSDR-research |
| 10 | play and listen | Up to one lap of values on port 0, while the capture block records port 1 |
| 11 | arm | Switches the transmit path on at a given CPU cycle modulo 8, for [clean starts](../docs/noisy-starts.md) |
| 12 | loop | Up to one lap, up to 100 times, without the host |
| 13 | play tones | Like 8, but the values are [steps and levels](../docs/tone-hopping.md) of the tone generator |

No command switches the transmitter on by itself, the host sets it up first. When a transmit command ends, for whatever reason, the program switches generator and path off. A host that has died leaves nothing on the air.

## Build

```sh
firmware/toolchain.sh          # once, a few minutes: GNU binutils 2.44 for NDS32 into firmware/toolchain/
firmware/build.py --check      # firmware/build/iqtx.bin, and is it an image that has run on hardware?
```

The option `--check` compares the SHA-256 with [`images.json`](images.json), which lists every image that our results were measured with. The current one is `e7f1e85e…`, 27,504 bytes. There is [no binary here](../FIRMWARE-POLICY.md).

The image is the code, zero padding to 16 bytes and a trailer of 16 bytes. The last word makes the ROM's download checksum come out to 0.

## Files

| File | Contents |
|---|---|
| [`iqtx.S`](iqtx.S) | Start, command loop, commands 1 and 10 to 12 |
| [`include/player.inc`](include/player.inc) | The player for commands 8 and 13, with all rules for its timing |
| [`include/receive.inc`](include/receive.inc) | The receiver, command 9 |
| [`include/mailbox.inc`](include/mailbox.inc) | What host and program tell each other |
| [`include/registers.inc`](include/registers.inc) | Hardware addresses. The [register map](../docs/registers.md) says what is known about them |
| [`emulator.py`](emulator.py) | Runs the image instruction by instruction, together with the host code |

## Memory

| Address | Size | Use |
|---|---|---|
| `0x00915000` | 27.5 KB | The program. The ROM starts it here |
| `0x00407c00` | 1 KB | Mailbox. The host writes parameters, then the command to `0x03c`, and waits until `0x054` has counted up |
| `0x02038360` | | Mailbox of the receive command |
| `0x02043100` | | Private variables of the player |
| `0x02044000` to `0x02058000` | 80 KB | The ring: one lap of 20,480 values in data RAM |
| `0xe0200000` | 400 of 512 KB | Capture memory, the store for up to five more laps |

## Timing

**The timing depends on the layout.** A value that leaves one CPU cycle late is a small error, and an instruction in another place can cost a cycle. That is why the player begins at a fixed offset (`PLAYER_AT`), why the assembler may not relax branches, and why the version of binutils is pinned. [`player.inc`](include/player.inc) explains each rule at the place where it matters, and [direct I/Q samples](../docs/direct-iq.md#timing-on-the-chip) sums them up.

Two tables on the host belong to this image: [`player_timing.txt`](../src/mt7921tx/data/player_timing.txt) with the values that leave late, and `LATE` in [`tones.py`](../src/mt7921tx/tones.py). After a change of the player they have to be measured again.

## Emulator

```sh
firmware/emulator.py --laps 9.25 --period 6144      # period in 1/256 of a CPU cycle, 6144 is 24 cycles
```

It runs the real image and the real [`player.py`](../src/mt7921tx/player.py), counts cycles with what we measured about the bus, the copy engine and the download agent, and reports values that are wrong, missing or late. The [tests](../tests/test_firmware.py) use it.

It found mistakes that would have cost evenings. It also has limits: it knows only the delays that we taught it, and a run without a fault says nothing about how clean the signal is.

One thing that only the emulator has shown: periods of 25 cycles or more hang this image. The host refuses them.

## Changing it

1. Change the source, build, and look at the emulator's report.
2. Run `python -m unittest discover -s tests`. The tests of commands 8 and 10 to 13 run your image.
3. Play with the generator off (`mt7921tx check --image …`), then over a cable.
4. Add the image to `images.json` with an honest note on what has run.

## Origin

The start, the mailbox, the timed player and the aimed download agent come from `mediatek/firmware/sdr_fw.S` of [waybeam-sdr](https://github.com/snokvist/waybeam-sdr) (commit cfb55bc). The receiver comes from `firmware/iq_stream.S` of [BirriaSDR-research](https://github.com/Tangy-Soup/BirriaSDR-research) (commit 207af09). Both are under the MIT license. Our changes: a ring that fits the smaller data RAM of the MT7921, waits timed to the cycle, bookkeeping spread out between the values, the clean start, play and listen, the loop, the tones, and both directions in one image.
