# Firmware policy

What this repository contains of the software that runs on the chip, and what it leaves out on purpose.

## Not in this repository

- **Vendor firmware**, in whole or in part, also not as a hex dump, a patch or an extracted table. The [Wi-Fi frame route](docs/wifi-frames.md) uses the firmware that your operating system already has.
- **Disassembly or decompiled code** of the vendor firmware or of the boot ROM. The docs describe what a register or a function does, in our words, with its address.
- **Values that we know only by reading them from our adapter under the vendor firmware.** The [published settings](src/mt7921tx/data/published_settings.txt) contain only values from projects that published them under an open license. The 46 and 47 that are missing are named by address in the [open questions](docs/open-questions.md#cold-start), without their values.
- **Calibration data, serial numbers and MAC addresses** of any adapter.
- **Compiled images**, not even of our own program.

The file `.gitignore` keeps the usual file types out, and a [check](.github/workflows/tests.yml) looks for binary files in every pull request.

## Why there is no image of our own program

A binary in a repository has to be trusted. This one runs with full access to a radio, so it should be possible to read what it does. [`firmware/build.py`](firmware/build.py) builds it from the assembly source with a pinned release of GNU binutils, and `--check` compares the result with the checksums in [`firmware/images.json`](firmware/images.json). Those are the images that were measured. The build gave the same bytes on macOS and on Linux, and the automatic checks repeat it for every change.

A release may carry the image as a download later. Its checksum will be the one in `images.json`.

## For contributors

- Do not post vendor binaries, disassembly or register dumps of whole banks in issues or pull requests. An address, a field and what you saw it do is enough, and more useful.
- If you add values from another project, name the project, the file and its license in the file and in [NOTICE](NOTICE).
- Leaked documents and code are not welcome here in any form, also not as a hint.
