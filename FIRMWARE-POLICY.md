# Firmware policy

What this repository contains of the software that runs on the chip, and what it leaves out on purpose.

## Not in this repository

- **Vendor firmware**, in whole or in part, also not as a hex dump, a patch or an extracted table. The [Wi-Fi frame route](docs/wifi-frames.md) uses the firmware that your operating system already has.
- **Disassembly or decompiled code** of the vendor firmware or of the boot ROM.
- **Calibration data, serial numbers and MAC addresses** of any adapter.
- **Compiled images**, not even of our own program.

The file `.gitignore` keeps the usual file types out, and a [check](.github/workflows/tests.yml) looks for binary files in every pull request.

## What we learned from the vendor firmware

Two kinds of things in this repository come from it, and both are marked:

- **Settings.** The [list for cold starts](src/mt7921tx/data/general_settings.txt) has 46 values for 2.4 GHz and 47 for 5 GHz that we read from the registers of our adapter while the vendor firmware ran on it. They are marked `A`. Each was the same after every ordinary start of the firmware that we copied, two for 2.4 GHz and seven for 5 GHz. None is an address or a serial number. Right after plugging in, our two adapters of different makers hold the same values in all 50 of these registers. Whether the firmware then writes the same into both is not measured. All other values are from projects that published them under an open license.
- **Findings.** Where the docs say "read in the vendor firmware", we looked at what the firmware that MediaTek publishes for this chip does with the hardware. We say it in our own words, without its code, addresses inside it or tables from it.

The docs treat the boot ROM in the same way. The one address in it that is named is that of the function that our program calls to switch the PHY on.

## Why there is no image of our own program

A binary in a repository has to be trusted. This one runs with full access to a radio, so it should be possible to read what it does. [`firmware/build.py`](firmware/build.py) builds it from the assembly source with a pinned release of GNU binutils, and `--check` compares the result with the checksums in [`firmware/images.json`](firmware/images.json). Those are the images that were measured. The build gave the same bytes on macOS and on Linux, and the automatic checks repeat it for every change.

A release may carry the image as a download later. Its checksum will be the one in `images.json`.

## For contributors

- Do not post vendor binaries, disassembly or register dumps of whole banks in issues or pull requests. An address, a field and what you saw it do is enough, and more useful.
- If you read vendor firmware yourself, tell us what it says about the hardware, in your own words. What you may do with it depends on its license and on the law where you live.
- If you add values from another project, name the project, the file and its license in the file and in [NOTICE](NOTICE).
- Leaked documents and code are not welcome here in any form, also not as a hint.
