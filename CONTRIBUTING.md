# Contributing

Thank you for looking at this. You do not need to know NDS32 assembly or radio engineering to help. The most valuable contribution is an ordinary adapter that is not ours.

## What helps most

1. **A [board report](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose)** from any adapter with the MT7921AU, and above all from a Flipper One. Seven short tests, four of them without transmitting. Partial reports are welcome, and so is "it did not work".
2. **An answer to an [open question](docs/open-questions.md).** They are sorted by effort. Say in an issue that you are working on one.
3. **A correction.** If a statement in the docs is wrong, or work of yours is missing or described wrongly in [related work](docs/related-work.md), open an issue. You do not need a proof, a doubt with a reason is enough.
4. **The same measurement with better equipment.** One HackRF was our only judge.

## What makes a measurement useful

| Say | Because |
|---|---|
| Adapter model and what is printed on the board | Amplifiers and antenna switches differ |
| The output of `mt7921tx check` | It has the chip versions and contains no serial numbers |
| Which image, as `build.py` prints it | Timing depends on the image |
| Wiring, with every attenuator | The difference between 30 and 36 dB explains many surprises |
| The exact commands | |
| Receiver, its rate, its gain, its amplifier on or off | |
| How often you tried, and how often it worked | One success in five tries is a different finding than five in five |
| What was measured and what is a guess | The [words](docs/README.md#how-sure-is-it) that this repository uses for that |

A failed attempt that is described this way is as good as a success.

## Rules

- **Cable first.** Do not send us results that were obtained by transmitting where you were not allowed to. See [safety](docs/safety.md).
- **Nothing that is made to disturb or deceive.** No jamming, no sweeping noise, no imitation of other people's networks or devices, no attacks on receivers. Such contributions and requests are closed.
- **No permanent changes.** Code here never writes to the chip's permanent memory or to calibration data, and never blocks the way back to an ordinary Wi-Fi adapter.
- **No vendor binaries, disassembly or leaks.** The [firmware policy](FIRMWARE-POLICY.md) has the details.
- **No recordings of the band.** They contain other people's traffic. Numbers, spectra and decoded text of your own signal are fine.

## Changing code

```sh
pip install -e . ruff reuse
python -m unittest discover -s tests     # about a minute, no adapter needed
ruff check .
reuse lint                               # every file names its license
firmware/build.py --check                # if you touched firmware/
```

- Tests run against a [pretended adapter](tests/fake.py) that answers like the real one and keeps a list of every request. A change to the order of requests shows up there. Please add a test for what you change.
- A new version of the chip program needs a new entry in [`images.json`](firmware/images.json), with a note on whether it has run on hardware. Its timing changes with every instruction. The [emulator](firmware/README.md#emulator) shows by how much.
- Python code uses only NumPy and the standard library. C is for what Python is too slow for, and is compiled on first use.
- Say in the pull request what you tried on hardware and what you did not. Untested code is welcome if it says so.

Contributions come under the license of the file they change, MIT for new files unless something else is needed. Add yourself to the copyright line if you like.

## Questions

Open an issue or start a discussion. If something should not be public, use a [private report](SECURITY.md).
