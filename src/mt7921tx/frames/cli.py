# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Signals up to 20 MHz wide inside ordinary Wi-Fi 6 frames, with the vendor firmware (docs/wifi-frames.md).

`make` needs no adapter. `send` needs one whose vendor firmware runs, freshly loaded, on the right channel and at low power, without a driver.
Nothing is transmitted without --transmit. Read docs/safety.md first, and send into a cable with attenuators."""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from concurrent.futures import ProcessPoolExecutor
import json
from multiprocessing import get_context
import os
from pathlib import Path
import sys
import time

import numpy as np

from .. import realtime, samples, usb
from . import he, joined, ofdm, plan, send

MAGIC, AT_ONCE, MOST = 'mt7921tx frames 1', 16, 10.  # first word of a file, transmissions that a worker gets, seconds
_worker = {}


def bands_of(text):
    """-6:.5,2.8:1 in MHz as (middle, width) in Hz."""
    return [tuple(float(v) * 1e6 for v in b.split(':')) for b in text.split(',')]


def _begin(bands, symbols, factor):
    _worker.update(plan=plan.Plan(bands, symbols), factor=factor)


def _some(job):
    (first, parts), p, factor = job, _worker['plan'], _worker['factor']
    made = [p.frames(part, first + i, factor) for i, part in enumerate(parts)]
    return made, p.error(made[0], first, parts[0], factor)


def make(a):
    """Turns a signal into transmissions, and says how close they come to it. Calculated, no adapter."""
    path, kind, rate, _ = samples.about(a.signal.expanduser(), a.rate, a.kind)
    x = samples.numbers(path.read_bytes(), kind)[:int(a.seconds * rate)]
    if rate != plan.RATE:
        x = samples.resample(x, rate, plan.RATE)
    if a.shift:
        x = samples.turn(x, a.shift, plan.RATE)
    bands = bands_of(a.bands)
    for text in plan.rules(bands)[1]:
        print('note:', text, file=sys.stderr)
    p = plan.Plan(bands, a.symbols)
    count = p.count(len(x))
    if not count:
        raise ValueError(f'the signal is shorter than one transmission, {(p.span + plan.PREAMBLE) / plan.RATE * 1e3:.2f} ms')
    factor = p.strength(x)
    jobs = ((i, [p.carried(x, k).astype(np.complex64) for k in range(i, min(i + AT_ONCE, count))]) for i in range(0, count, AT_ONCE))
    os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')                           # for the workers. With more, they fight for the cores
    if a.out.exists():
        raise ValueError(f'{a.out} is there already')
    part = a.out.with_name(a.out.name + '.part')
    with ProcessPoolExecutor(a.workers, get_context('spawn'), _begin, (bands, a.symbols, factor)) as pool, part.open('wb') as f:
        about = {'format': MAGIC, 'mhz_wide': 20, 'sizes': p.sizes, 'count': count, 'seconds': round(count * p.pace / plan.RATE, 4), 'bands_hz': bands}
        f.write(json.dumps(about).encode() + b'\n')
        errors = []
        for made, error in pool.map(_some, jobs):
            f.write(b''.join(b''.join(frames) for frames in made))
            errors.append(error)
    part.rename(a.out)
    mean = 10 * np.log10(np.mean(10 ** (np.array(errors) / 10), 0))
    return {**about, 'signal_is_there': round(p.span / p.pace, 3), 'calculated_error_db': np.round(mean, 1).tolist()}


def stored(path):
    """What `make` wrote: (about, transmissions)."""
    with path.open('rb') as f:
        about = json.loads(f.readline(100_000))
        if about.get('format') != MAGIC:
            raise ValueError('not a file of `make`')
        out = [[f.read(size) for size in about['sizes']] for _ in range(about['count'])]
        if any(len(frame) != size for frames in out for frame, size in zip(frames, about['sizes'])):
            raise ValueError('the file is cut off')
    return about, out


def ask(a):
    """Asks the running vendor firmware for its channel and its power table. Sends nothing."""
    with usb.Port(where=a.adapter, detach=False) as port:
        channel, dbm = send.Vendor(port).power()
    return {'channel': channel, 'dbm': {'802.11b': dbm[:4], '802.11a/g': dbm[4:12], '20 MHz': dbm[12:24], '40 MHz': dbm[24:36], '80 MHz': dbm[36:]}}


def send_(a):
    """Sends what `make` wrote, one transmission directly behind the other. The first of them has to be the first since the firmware was loaded."""
    about, transmissions = stored(a.file)
    if about['seconds'] > MOST:
        raise ValueError(f'at most {MOST:.0f} s')
    with usb.Port(where=a.adapter, detach=False) as port:
        chip = send.Vendor(port)
        out = {'chip_dbm': chip.checked(a.channel, about['mhz_wide'], a.most_dbm)}
        if not a.transmit:
            print('Everything is as it should be. Add --transmit to send.', file=sys.stderr)
            return out
        real = realtime.scheduler()

        class Clock:
            sleep, monotonic = staticmethod(time.sleep), staticmethod(real.clock)
        try:
            out.update(send.stream(chip, transmissions, about['mhz_wide'], most_dbm=a.most_dbm, ready=real.start, clock=Clock))
        finally:
            real.stop()
    if out['error']:
        print('COULD NOT CONFIRM THAT THE TRANSMITTER IS OFF. UNPLUG THE ADAPTER.' if out['off'] is False else
              'The transmitter is off. Plug the adapter in again before anything else.', file=sys.stderr)
    return out


def read(a):
    """Finds our own Wi-Fi 6 frames of 20 MHz in a recording (.cs8, 20 million values per second, middle of the channel). Others are only counted."""
    beginnings = {b'\x08\0\0\0' + joined.TO: 'single', b'\x88\0': 'joinable'}
    ours, others = [], 0
    for f in he.frames(ofdm.load(a.recording), b'\x08\0\0\0' + joined.TO + joined.FROM + joined.FROM):
        whole = f['good'] and any(f['body'].startswith(b) for b in beginnings) and f['body'][4:10] == joined.TO
        mine = whole or f.get('match', 0) > max(.75, f.get('second', .7) + .1)
        others += not mine
        if mine:
            ours.append({k: f.get(k) for k in ('at', 'rate', 'ldpc', 'start', 'symbols', 'good', 'error_rms', 'offset_hz')})
    return {'ours': ours, 'others': others}


def main(arguments=None):
    p = ArgumentParser(prog='python3 -m mt7921tx.frames', description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, function):
        c = commands.add_parser(name, help=function.__doc__, description=function.__doc__)
        c.set_defaults(function=function)
        return c
    c = command('make', make)
    c.add_argument('signal', type=Path)
    c.add_argument('out', type=Path)
    c.add_argument('--bands', required=True, help='what counts, as middle:width in MHz from the middle of the channel, such as --bands=-5.4:1,2.7:.5')
    c.add_argument('--kind', choices=samples.KINDS)
    c.add_argument('--rate', type=float, metavar='HZ')
    c.add_argument('--shift', type=float, default=0., metavar='HZ')
    c.add_argument('--seconds', type=float, default=1.)
    c.add_argument('--symbols', type=int, default=31, help='in one transmission: 31 (default), or 124 for shorter gaps')
    c.add_argument('--workers', type=int)
    c = command('ask', ask)
    c.add_argument('--adapter', metavar='PLACE')
    c = command('send', send_)
    c.add_argument('file', type=Path)
    c.add_argument('--channel', type=int, required=True, help='the Wi-Fi channel that the driver has set')
    c.add_argument('--most-dbm', type=float, default=send.MOST_DBM, help=f'nothing goes out if a rate is above that (default {send.MOST_DBM:.0f})')
    c.add_argument('--adapter', metavar='PLACE')
    c.add_argument('--transmit', action='store_true', help='switch the transmitter on')
    c = command('read', read)
    c.add_argument('recording', type=Path)
    a = p.parse_args(arguments)
    try:
        out = a.function(a)
    except (OSError, RuntimeError, ValueError) as e:
        print(f'{type(e).__name__}: {e}', file=sys.stderr)
        return 1
    print(json.dumps(out, indent=1, default=lambda v: v.item()))                 # numbers from numpy
    return int(bool(out.get('error')))
