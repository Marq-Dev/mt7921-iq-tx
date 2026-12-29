# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""The port at which ordinary radio programs find the adapter, through soapy/mt7921au.cpp.

`mt7921tx serve` waits here. A program asks with one line of text, only from this computer:

    about                                      answer: ok mhz=2416 seconds=30.0 dry=0       and it goes on waiting
    send rate=2e6 hz=2416e6 gain=0 kind=cf32   answer: ok, or: no REASON (and it goes on waiting)

After "ok" the samples follow, until the program closes its side. The last line is a report. The program chooses the rate, a frequency
within the channel, and a gain of 0 dB or less. Channel, largest strength and time are those of the command line."""
import math
import socket
import sys

from .samples import LEAST_LEVEL

PORT, HALF = 7921, 2.9e6                             # Hz on each side of the middle


def wanted(line, mhz, level):
    """What a program asks for, as options of stream.Live."""
    word, *rest = line.split()
    said = dict(x.split('=', 1) for x in rest)
    if word != 'send' or set(said) != {'rate', 'hz', 'gain', 'kind'}:
        raise ValueError('not understood')
    rate, hz, gain = (float(said[x]) for x in ('rate', 'hz', 'gain'))
    if not all(map(math.isfinite, (rate, hz, gain))) or not 1000 <= rate <= 6e6:
        raise ValueError('1,000 to 6 million values per second')
    shift = hz - mhz * 1e6
    if abs(shift) + rate / 2 > max(HALF, 3e6 if not shift else 0):
        raise ValueError(f'the signal has to fit within 2.9 MHz of {mhz} MHz')
    if gain > 0 or level + gain < LEAST_LEVEL:
        raise ValueError('a gain of 0 dB or less, and not below -40 dB in all')
    if said['kind'] not in ('cf32', 'cs16', 'cs8'):
        raise ValueError('cf32, cs16 or cs8')
    return {'rate': rate, 'shift': shift, 'level': level + gain, 'kind': said['kind']}


def _line(link):
    out = b''
    while not out.endswith(b'\n') and len(out) < 200 and (c := link.recv(1)):
        out += c
    return out.decode('ascii', 'replace').strip()


def meet(port, mhz, level, seconds, dry):
    """Waits for a program that wants to send. The connection and what it asked for."""
    with socket.create_server(('127.0.0.1', port)) as server:
        print(f'waiting for a radio program (driver=mt7921au, port={server.getsockname()[1]})', file=sys.stderr, flush=True)
        while True:
            link, _ = server.accept()
            try:
                link.settimeout(2)
                asked = _line(link)
                if asked == 'about':
                    link.sendall(f'ok mhz={mhz} seconds={seconds} dry={int(dry)}\n'.encode())
                elif asked:
                    try:
                        out = wanted(asked, mhz, level)
                    except ValueError as e:
                        link.sendall(f'no {e}\n'.encode())
                    else:
                        link.sendall(b'ok\n')
                        link.settimeout(None)
                        return link, out
            except OSError:
                pass
            link.close()


def report(link, live, error=None):
    """The last line for the program."""
    said = f'error {error}' if error else f"sent={live['laps_sent']} missed={live['laps_missed']} cut={live['values_cut_off']} ended={live['ended']}"
    try:
        link.settimeout(1)
        link.sendall(said.replace('\n', ' ').encode() + b'\n')
    except OSError:                                  # it has gone already
        pass
    link.close()
