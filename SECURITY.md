# Security

## What to report privately

- A way in which this code could damage an adapter for good, or write to its permanent memory.
- A way in which it transmits although `--transmit` was not given, or does not stop.
- A problem in how the host code treats untrusted input, for example a stream on its TCP port.
- Anything else that should not be public at once, also about people's behavior.

Use GitHub's private form: **Security**, then **Report a vulnerability**, in this repository. Please do not open a public issue for these.

This is a spare-time research project without guarantees. We try to answer within two weeks.

## What is not a vulnerability here

- That the boot ROM starts any program that arrives over USB. It is how the chip is made and what this project rests on. It needs access to the USB device, and unplugging undoes it.
- That a radio can receive and send. What you may send is a matter of law, see [safety](docs/safety.md).

If you find a security problem in the vendor's firmware, report it to the vendor and not here.

## Network access of the host code

The commands `mt7921tx play tcp:PORT` and `mt7921tx serve` open a TCP port. It listens on 127.0.0.1 only. Samples are treated as numbers and nothing else.
