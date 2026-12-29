# Setup

From an adapter in a drawer to a test tone on a receiver. Read [safety](safety.md) before the first transmission. Nothing here writes to permanent memory: after unplugging, the adapter is an ordinary Wi-Fi adapter again.

> [!IMPORTANT]
> Most measurements in this repository were made with the lab's own host code. The host code here is a cleaned-up version of it. On the real adapter it has so far done a silent check, a tone and 5 s of noise after a warm start, [without a fault](results.md#with-the-code-in-this-repository). Everything else has only run on a [pretended adapter](../tests/fake.py). There both versions start the chip, tune, play and receive with the same USB writes. Only one write at the start comes earlier, and one check at the end is gone. If you are among the first to try it, a [board report](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose) helps, also when everything works.

## What you need

| Part | What we use | Notes |
|---|---|---|
| Adapter with an MT7921AU | EDUP EP-AX1672 | USB ID `0e8d:7961`. Others with this ID should work, see [boards](#other-boards) |
| Port | USB 3 | The stream of 21 MB/s would fit USB 2, which is untested |
| Receiver | HackRF One | Anything that covers 2.4 GHz and 10 MHz |
| Attenuators | 36 dB between adapter and receiver | More for a more sensitive receiver. [Safety](safety.md#wiring) has the calculation |
| Computer | Linux or macOS, Python 3.10 or newer, NumPy, libusb 1.0, a C compiler | Measured on a Mac. The Linux side of the host code is untested with an adapter |

## Install

```sh
git clone https://github.com/Marq-Dev/mt7921-iq-tx
cd mt7921-iq-tx
sudo apt install libusb-1.0-0 build-essential curl xz-utils   # macOS: brew install libusb
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
python -m unittest discover -s tests                          # needs no adapter
```

Then build the program for the chip. There is no binary in this repository, for the reasons in the [firmware policy](../FIRMWARE-POLICY.md).

```sh
firmware/toolchain.sh       # once, a few minutes: assembler and linker for NDS32
firmware/build.py --check   # builds iqtx.bin and compares it with the measured image
```

The option `--check` fails unless the result is byte for byte an image from [`images.json`](../firmware/images.json). The program's timing depends on its layout, so another assembler version can give another result on the air.

## Access on Linux

Let your user open the adapter, in `/etc/udev/rules.d/70-mt7921.rules`:

```
SUBSYSTEM=="usb", ATTR{idVendor}=="0e8d", ATTR{idProduct}=="7961", MODE="0660", TAG+="uaccess"
```

Let it use real-time priority and lock memory, in `/etc/security/limits.d/90-mt7921.conf`, with your name instead of `you`:

```
you  -  rtprio   50
you  -  memlock  262144
```

Reload the rules with `sudo udevadm control --reload`, plug the adapter in again and log in again. Without the second file everything runs, only with less room for a busy computer. The result of each play says whether the system agreed (`real_time`, `memory_locked`).

The kernel driver `mt7921u` may stay loaded. The host code takes the adapter from it and gives it back at the end. The exception is `mt7921tx turns`, which needs `sudo modprobe -r mt7921u` first.

macOS has no driver for the adapter and needs none of this.

## Warm start

The analog chip needs several hundred settings before it can transmit. The vendor firmware writes them when it starts, and they stay when the open program takes over. So the simplest start is to let the ordinary driver run first:

1. Plug the adapter in on Linux, with the driver and firmware of your distribution.
2. Bring the interface up on a channel in the band you want: `sudo ip link set wlan0 up`, then for example `sudo iw dev wlan0 set channel 6`.
3. Run `mt7921tx check`.

In the lab, step 1 and 2 happened in a virtual machine and step 3 on a Mac. On one Linux system they are untested. When the driver lets go of the adapter it resets the Wi-Fi subsystem (read from source). The open program makes the same reset itself, and it does not reach the analog chip, so we expect this to work.

## Cold start

Without the vendor firmware, for example on a Mac, the settings have to come from somewhere else. These two ways start an adapter that was just plugged in:

| Option | Settings | Status |
|---|---|---|
| `--cold` | the [list in this repository](../src/mt7921tx/data/general_settings.txt), for any adapter with this chip | Measured with the lab's version on one adapter: 4 of 4 plays at 2416 and 5180 MHz, as strong and as clean as with its own settings. Later whole minutes, too |
| `--copies COPY COPY` | saved from the same adapter with `mt7921tx save` after a warm start | Measured with the lab's version: 11 of 11 plays, as clean as a warm start |

So the shortest way from a new adapter to a running program is `mt7921tx check --cold`.

**The list** has 774 values for 2.4 GHz and 779 for 5 GHz, each with its source. Other projects have published 728 and 732 of them. More than half are from waybeam-sdr, which starts a freshly plugged-in MT7921AU with them for receiving. We read the other 46 and 47 from our own adapter while the vendor firmware ran on it, and they were the same after every ordinary start that we copied, two for 2.4 GHz and seven for 5 GHz. Values that differed between starts are left out. Nobody has tried the list on a second adapter yet, and which of its values are needed is an [open question](open-questions.md#cold-start).

**Copies** are the way if the list does not work on your adapter. There have to be at least two, each after another start of the vendor firmware, because the difference between them tells settings from status values:

```sh
mt7921tx save copy1.json       # after a warm start
# unplug, plug in, let the driver start the firmware again
mt7921tx save copy2.json
# from now on, on any computer:
mt7921tx check --copies copy1.json copy2.json
```

One pair of copies from 2.4 GHz serves the whole band (measured from 2403 to 2481 MHz). At 5 GHz we used copies from the same frequency.

Both ways refuse an analog chip of another version than the one the values are from.

## First contact

```sh
mt7921tx list    # opens nothing
mt7921tx check   # loads the program, tunes, plays one second with the generator off
```

The command `check` never transmits. Its output has the chip's version, the state of the radio paths, the gain index, and the timing of the practice play. In `practice` look for `"fault": null` and few late values.

## First transmission

Wire it up as described in [safety](safety.md#wiring), start the receiver with low gain, then:

```sh
mt7921tx play tone:250000 --mhz 2437 --level -20 --transmit
```

That is a tone at 2437.25 MHz for 5 s, 20 dB below full strength. Without `--transmit` everything happens except that the generator stays off. When the tone is where you expect it, go to `--level 0` and to your own signal:

```sh
mt7921tx play signal.cf32 --rate 2e6 --transmit                    # a file: cf32, cs16, cs8 or cu8
some_program | mt7921tx play - --kind cf32 --rate 2e6 --transmit   # a live stream
mt7921tx compare signal.cf32 recording.cs8 --rate 2e6 --recorded-rate 10e6 --recorded-mhz 2434
```

With a HackRF, [`examples/loopback.py`](../examples/README.md#play-record-and-compare) plays a test signal, records it and compares, all in one command. For your own recordings there is `compare`. It says how closely a recording follows the file. For noise 4.5 MHz wide and a clean start we got an `error_db` of −20 and an `equalized_error_db` of −23, with a HackRF. Give `compare` the same options as `play`. With `--null` and the null value that `play` printed, it also tells a [noisy start](noisy-starts.md#telling-them-apart) from a clean one and names the null value that would have left no carrier.

GNU Radio and everything else that speaks SoapySDR can use the adapter through [`soapy/`](../soapy).

## Other boards

The program has no board support in it. But boards may differ in which port is which, in amplifiers and in antenna switches. What we know:

| Board | Program starts | Receives | Transmits |
|---|---|---|---|
| EDUP EP-AX1672 | yes | yes | yes, port 0 |
| ALFA AWUS036AXM (with Bluetooth, Wi-Fi is USB interface 3) | yes | yes | not tried |
| Flipper One | [expected](flipper-one.md) | with BirriaSDR (their report) | not tried |

The host code finds the Wi-Fi interface by its endpoints and says so if the USB layout is not the one that was measured.

## If something does not work

| Symptom | Probable cause | What helps |
|---|---|---|
| `the vendor patch survived the reset` | The ROM patch is still active | Unplug the adapter and plug it in again |
| `The clocks are not as the vendor firmware leaves them` | No warm start since the adapter was plugged in | Start the driver once, or use `--cold` |
| Everything runs, no error, nothing on the receiver | A receive program ran before and left the [paths held](receive-and-transmit.md#held-paths). Or it is the other port | Unplug the adapter and plug it in again. Swap the ports |
| A strong carrier in the middle | The null value belongs to our adapter, and it moves | `loopback.py` or `compare` finds the best one, `--null I Q` uses it. See [the null value](direct-iq.md#the-null-value) |
| 9 dB more noise in some plays | [Noisy start](noisy-starts.md) | Try `--moment 0` to `--moment 7`, and tell us which one is clean |
| The play ends early with a fault | The host was late | A larger `--store`, the limits file above, fewer programs |
| Frequency is off by some 10 kHz and creeps | The crystal, and warming up | `--ppm`, `--warm 0`, or let it play for a minute |
