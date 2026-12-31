# Flipper One

The Flipper One has this chip built in. Its SDR receiver, a fork of BirriaSDR, already works on it. This page collects what transmitting would take, and which tests would tell the most.

> [!IMPORTANT]
> We do not have a Flipper One. Nothing on this page has been tried on one. What is said about the device is read from [Flipper's documentation](https://docs.flipper.net/one/hardware/wifi-bluetooth) and from the [`flipper-devel` branch](https://github.com/flipperdevices/BirriaSDR/tree/flipper-devel) of their BirriaSDR fork (commit ac0fb84). This project is independent of Flipper Devices.

## What is the same and what is not

| | Our adapter | Flipper One |
|---|---|---|
| Chip | MT7921AU | MT7921AUN in a Gaoshengda WXT2AM2101 module |
| USB ID | `0e8d:7961` | `0e8d:7961` |
| Wi-Fi interface | 0 on the EDUP, 3 on the ALFA with Bluetooth | 3 (from their kernel log). The host code finds it by its endpoints |
| Connection | USB 3 | USB 3 lanes through an SL6341 hub to the RK3576 |
| Host | Mac with fast cores | RK3576, four Cortex-A72 and four Cortex-A53 |
| Unplugging | by hand | by software: the module's power is switched through `rfkill` |
| Antennas | two RP-SMA sockets, cable attached | two internal antennas on I-PEX connectors |

The second adapter model that we started the program on has the same USB layout as the Flipper One, and the program received on it without a change. That is the best reason to expect that it starts there, too.

## Two things to know first

**Anything sent goes on the air.** The ports lead to the internal antennas. For a first transmission, open the device, take both I-PEX plugs off the module and connect a cable with attenuators instead. The copies of the signal at multiples of the value rate, and the wide spectrum of the tone route, have no business on an antenna. `mt7921tx check` is different: it keeps the generator off and is safe to run as the device is.

**Power cycling clears the analog chip.** `mt7921-sdr-hold` switches the module off and on without its drivers. After that the radio settings of the vendor firmware are gone. That is a [cold start](setup.md#cold-start), and it needs settings from somewhere. There are three ways:

1. Take the chip warm. Wi-Fi is running, the driver lets go, and the open program starts without a power cycle in between. This is what `mt7921tx` does when it is started on a device with working Wi-Fi.
2. Start cold with `--cold`, with the [settings](../src/mt7921tx/data/general_settings.txt) that come with this repository. They are meant for any adapter with this chip and have transmitted on ours. Waybeam-sdr receives with most of the same values on a freshly plugged-in MT7921AU.
3. Save the settings twice with `mt7921tx save` while Wi-Fi works, then start cold with these [copies](setup.md#cold-start).

The power switch is also an advantage. A receiver leaves the radio paths [held](receive-and-transmit.md#held-paths), and no reset clears that. A few register writes do, or a loss of power. On an adapter somebody has to pull the plug. On a Flipper One it is one line in a script.

## Tests that would tell the most

In this order. The first four transmit nothing.

| | Test | What it shows |
|---|---|---|
| 1 | `mt7921tx list` | The interface is found. Opens nothing |
| 2 | `mt7921tx check` with Wi-Fi running before | The open program starts, chip and analog version, whether the clocks are as expected, whether the RK3576 feeds the player in time |
| 3 | Power cycle, then `mt7921tx check --cold`. If that does not work, `mt7921tx save` twice, power cycle and `check --copies` | Cold start on this module |
| 4 | `check` again after a session with BirriaSDR, with and without a power cycle | Whether the paths are held as on our adapter, and whether `rfkill` clears it |
| 5 | Cable instead of antennas: `play tone:250000 --level -20 --transmit` | Which connector is port 0, and how strong it is |
| 6 | A signal 5 MHz wide with `--moment 0` to `--moment 7`, several times each | Which moment is [clean](noisy-starts.md) on this board |
| 7 | A minute of the same while the device is busy | Whether real-time priority holds up on this kernel |

The [board report](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose) form asks for exactly these. Partial reports are welcome.

Open questions about the host: the converter and the feeder need one core each. The player takes 21 MB/s, about a fifteenth of what the receiver at 80 million values per second moves. The converter is plain C without vector instructions. On one core of a 2.3 GHz Xeon server it runs four to five times faster than the player needs. Whether one A72 core is enough is the first number we would like to see.

## How it could fit into BirriaSDR

The program in [`firmware/`](../firmware) already contains a receive command, which is BirriaSDR-research's continuous I/Q capture. So one image can serve both directions. What an integration needs:

1. **Attach instead of load.** BirriaSDR's host library resets the chip and loads its own program each time it opens the device. [`integrations/birriasdr/attach.c`](../integrations/birriasdr/attach.c) replaces that step: it finds the running program and uses it.
2. **Let go of the paths.** Its receive setup leaves both radio paths held. Before sending they have to be set, as [`analog.py`](../src/mt7921tx/analog.py) does.
3. **A transmit stream in the SoapySDR module.** [`soapy/`](../soapy) has one that talks to `mt7921tx serve`. In BirriaSDR itself it could drive the player directly.

Both projects are under the MIT license, so code can move in either direction. BirriaSDR's 80 million values per second need a patch of the boot ROM. We have not tried our program together with it.

## Ideas for the device

None of these has been tried.

- **A self-test of the radio.** One port hears the other through the [leak inside the module](receive-and-transmit.md#listening-to-yourself). Level and phase of that leak are stable to 0.4 dB and 0.9 degrees on our adapter. On a finished device the coupling between the two antennas adds to it. A loose antenna plug should change it.
- **A signal source for the bench.** With the antenna plugs off, the device is a small generator for testing receivers: 5 MHz of anything, or narrow signals on any channel of the band.
- **Both at once.** The first 1.6 ms of a transmission can already be recorded on the other port. Continuous full duplex is an [open question](open-questions.md).

## Contact

If you work on the Flipper One's radio and want to know something that is not here, open an issue or a discussion in this repository. Corrections are as welcome as results.
