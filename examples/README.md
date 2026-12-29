# Examples

Everything here transmits, so it belongs in a cable with attenuators, see [safety](../docs/safety.md). Without `--transmit` the generator stays off.

## Play, record and compare

[`loopback.py`](loopback.py) plays a test signal, records it with a HackRF and says how closely the recording follows it, all in one command:

```sh
python3 examples/loopback.py --tone --transmit          # does it arrive, and how loud is it?
python3 examples/loopback.py --gain 16 24 --transmit    # then noise 4.5 MHz wide for 5 s
```

The tone is weak on purpose. Its result says how many dB of gain the HackRF needs more or less for the noise (`more_gain_for_the_noise_db`), how strong the carrier and the mirror image are, and whether the adapter reported a fault. The noise then gives one error for each second, once as it is and once after an equalizer. On our adapter they were −20 and −23 dB. The field `start` says whether it was a clean or a [noisy start](../docs/noisy-starts.md#telling-them-apart), and `best_null` is the [null value](../docs/direct-iq.md#the-null-value) that would have left no carrier. Give it to the next play with `--null I Q`.

The next one is the test that tells which moment is clean on your board. It plays 24 times, 5 s each, and loads the program anew for every play:

```sh
python3 examples/loopback.py --gain 16 24 --moment 0 1 2 3 4 5 6 7 --times 3 --transmit
```

The options of `mt7921tx play` work here, too, for example `--cold`. The recordings are deleted at the end unless `--keep` names a folder, because they can hold other people's traffic. The numbers suit a [board report](https://github.com/Marq-Dev/mt7921-iq-tx/issues/new/choose).

## Bluetooth Low Energy in two ways

Two ways to send the same Bluetooth Low Energy packets. They are advertising packets that nobody can connect to, from the made-up sender `TEST`, with data under the company number that is reserved for tests.

**As direct samples**, one channel:

```sh
python3 examples/ble.py packets.cs16 --mhz 2426 --count 200
mt7921tx play packets.cs16 --rate 4e6 --mhz 2426 --transmit
python3 examples/ble_hop.py read recording.cs8 --mhz 2424 --rate 20e6
```

**As tones**, all 40 channels without retuning ([how it works](../docs/tone-hopping.md)):

```sh
python3 examples/ble_hop.py make hop.u32 --rounds 10
mt7921tx tones hop.u32 --mhz 2441 --transmit
python3 examples/ble_hop.py read recording.cs8 --mhz 2411 --rate 20e6
```

The second one spreads a fifth of its power over the whole band.

The reader is written for these examples and says how many packets were right on each channel that the recording covers. To let somebody else judge, open the packets in a Bluetooth sniffer behind the attenuators.
