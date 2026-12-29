# Receiver from BirriaSDR-research

The program `iqtx_receive` records with the same adapter that transmits, while [our program](../../firmware) stays on the chip. It is BirriaSDR's own recorder with one part exchanged: instead of resetting the chip and loading a program, [`attach.c`](attach.c) uses the receive command of the one that already runs.

## Build

```sh
cmake -S integrations/birriasdr -B integrations/birriasdr/build
cmake --build integrations/birriasdr/build
ctest --test-dir integrations/birriasdr/build
```

CMake fetches BirriaSDR-research at commit 207af09. Its files are not part of this repository. `-DBIRRIASDR_DIR=/path/to/it` uses a copy that you have.

It needs libusb and a C compiler. The tests also need NumPy, but no adapter.

## Use

The command `mt7921tx turns` runs it for you, between two transmissions:

```sh
mt7921tx turns signal.cf32 received --rate 2e6 --rounds 3 --transmit \
    --receiver integrations/birriasdr/build/iqtx_receive
```

By itself it takes the same options as BirriaSDR's `birria_rx`. It starts, says `ready`, and opens the adapter only when it reads a line from its input. That saves time, since only one of two programs can hold the adapter.

With the environment variable `MT7921TX_KEEP=FILE` the second reception and those after it take a [short way](../../docs/receive-and-transmit.md#changing-direction): only the settings that sending has changed are written. `turns` does that by default.

## Limits

- The Linux driver `mt7921u` must not be loaded. It would take the adapter in the moment between the two programs.
- Receiving at 80 million values per second needs a patch of the boot ROM in BirriaSDR. That does not go together with our program so far.
- After receiving the radio paths are [held](../../docs/receive-and-transmit.md#held-paths). `mt7921tx` lets go of them, other programs do not. When in doubt, unplug the adapter.

[`test_attach.c`](test_attach.c) replaces libusb and checks that every setting is written, that the digital registers are put back, and that nothing is opened too early.
