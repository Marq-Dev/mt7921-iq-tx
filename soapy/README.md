# SoapySDR module

Makes the adapter a transmitter for GNU Radio and every other program that speaks [SoapySDR](https://github.com/pothosware/SoapySDR). The module is small: it passes the program's samples to `mt7921tx serve`, which holds the adapter and does the timing.

## Build

```sh
sudo apt install cmake g++ libsoapysdr-dev soapysdr-tools        # Debian and Ubuntu. On macOS: brew install cmake soapysdr
cmake -S soapy -B soapy/build
cmake --build soapy/build
sudo cmake --install soapy/build
SoapySDRUtil --info                                              # lists the module mt7921au
```

Without installing it: `export SOAPY_SDR_PLUGIN_PATH=soapy/build`.

## Use

Start the server first. It practices with the generator off for about 20 s and then waits for a program:

```sh
mt7921tx serve --mhz 2437 --seconds 20 --transmit
```

Then connect with the device string `driver=mt7921au,port=7921`. An example with GNU Radio, QPSK at 1 Mbit/s:

```sh
python3 soapy/gnuradio_qpsk.py send --mhz 2437 --seconds 18
python3 soapy/gnuradio_qpsk.py read recording.cs8 --rate 8e6     # what the receiver got
```

## Who decides what

| Setting | By |
|---|---|
| Channel, longest time, greatest strength, transmitter on or off | the command line of `serve`. A program cannot change these |
| Sample rate | the program |
| Frequency | the program, within 2.9 MHz of the channel's middle. The host shifts the samples |
| Gain | the program, 0 dB and less. It scales the samples |

During the practice GNU Radio prints `Soapy sink error: TIMEOUT` a few times. That is harmless. At the end of the time the module reports how many laps were sent and missed, and then raises an error on purpose, because GNU Radio would otherwise try again forever.

## Not there

Receiving, time stamps, bursts, and changes of rate, frequency or gain while it sends. For receiving with the same adapter see [`integrations/birriasdr`](../integrations/birriasdr).

## Tested with

GNU Radio 3.10.12 and SoapySDR 0.9.0 in the lab, with the lab's server: 30 s of QPSK without a wrong bit and 30 s of DVB-T, see [results](../docs/results.md). The module and the server in this repository talk to each other in the offline tests, and have not driven an adapter yet.

[`mt7921au.cpp`](mt7921au.cpp) is under the MIT license, [`gnuradio_qpsk.py`](gnuradio_qpsk.py) under GPL-3.0-or-later, because it uses GNU Radio.
