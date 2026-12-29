# Examples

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

Over a cable with attenuators, see [safety](../docs/safety.md). The second one spreads a fifth of its power over the whole band and does not belong on an antenna.

The reader is written for these examples and says how many packets were right on each channel that the recording covers. To let somebody else judge, open the packets in a Bluetooth sniffer behind the attenuators.
