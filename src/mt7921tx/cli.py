# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Arbitrary I/Q through a MediaTek MT7921AU.

Nothing is transmitted without --transmit. Without it everything else happens as usual, but the generator stays off.
Read docs/safety.md first, and send into a cable with attenuators."""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

import numpy as np

from . import compare, player, regs, samples, server, settings, stream, tones, turnaround, usb
from .session import Session

ROOT = Path(__file__).resolve().parents[2]           # of the repository, if this runs from one
IMAGE = ROOT / 'firmware/build/iqtx.bin'
MOST = 63.9                                          # seconds in one play. The program's own clocks are good for a little more
TONE_RATE = 1e6                                      # of stream's test tone


def say(text):
    print(text, file=sys.stderr, flush=True)


def tell(result):
    print(json.dumps(result, indent=1, default=str))


def image_of(a):
    path = a.image or os.environ.get('MT7921TX_IMAGE') or IMAGE
    try:
        data = Path(path).expanduser().read_bytes()
    except OSError as e:
        raise SystemExit(f'No program for the chip: {e}. Build it with firmware/build.py, or name it with --image') from e
    known, digest = ROOT / 'firmware/images.json', sha256(data).hexdigest()
    if known.is_file() and not any(i['sha256'] == digest for i in json.loads(known.read_text())['images']):
        say('This program is not one of those in firmware/images.json, which have run on hardware.')
    return data


def session(a):
    if a.copies:
        wanted = settings.kept([json.loads(p.expanduser().read_text()) for p in a.copies])
    else:
        wanted = settings.general(a.mhz) if a.cold else None
    return Session(image_of(a), a.mhz, wanted, port=usb.Port(where=a.adapter), log=say)


def power(a):
    """For the play: None keeps the generator off."""
    if not a.transmit:
        say('The generator stays off. Add --transmit to send.')
    return a.power if a.transmit else None


def facts(s):
    """What is worth knowing about the adapter, without serial numbers or addresses. For issues, see .github/ISSUE_TEMPLATE."""
    chip = s.chip
    return {'usb': {k: v for k, v in s.port.identity.items() if k != 'where'},
            'chip': [hex(chip.read(a)) for a in (regs.CHIP_ID, regs.CHIP_ID + 4)], 'analog_chip': hex(chip.analog.get('top', 0x02c)),
            'crystal': hex(chip.analog.get('1', 0xe1c)), 'start': 'cold' if s.wanted else 'warm', 'clocks_as_expected': settings.set_up(chip),
            'transmit_gain': s.gain(), 'paths': {b: [hex(v) for v in p] for b, p in chip.paths.state().items()}, 'tuned': s.started['tuned']}


def list_(a):
    """Shows the adapters that are plugged in. Opens nothing."""
    found = usb.adapters()
    for one in found:
        print(f"{one['where']}  0e8d:7961  version {one['version']}")
    if not found:
        raise SystemExit('No adapter with 0e8d:7961 found')


def check(a):
    """Loads the program, tunes, compares the clocks and plays a second with the generator off. Never transmits. The output suits a board report."""
    with session(a) as s:
        got = s.practise()
        tell({**facts(s), 'practice': got})


def save(a):
    """Saves the radio settings that the vendor firmware has left in this adapter, for cold starts. Changes nothing in it."""
    if a.file.exists() or a.cold or a.copies:
        raise SystemExit('Name a new file, and start the vendor firmware before this: --cold and --copies do not go with it')
    with session(a) as s:
        if not settings.set_up(s.chip):
            raise SystemExit('The vendor firmware has not set the radio up since the adapter was plugged in. There is nothing to save')
        a.file.write_text(json.dumps(settings.snapshot(s.chip)))
    say(f'{a.file} is saved. A cold start with --copies needs at least two, each after another start of the vendor firmware.')


def _live(a, s, source, kind, rate, seconds, shift, level, gain):
    """Practice first, then the source. Ctrl-C ends the signal in order."""
    level_power = power(a)
    s.practise()                                     # the first one after a start may need a new start, and the null value depends on the gain
    null = complex(*a.null) if a.null else s.null(a.power)
    with stream.Live(source, kind, rate, s.image, seconds, a.store, shift=shift, mhz=a.mhz, ppm=a.ppm, offset=null, level=level, warm=a.warm,
                     gain=gain) as live:
        live.wait()
        before = signal.signal(signal.SIGINT, live.source.stop)
        try:
            say('sending' if a.transmit else 'playing, generator off')
            got = s.play(live.source, power=level_power, lag=live.lag, moment=a.moment)
        finally:
            signal.signal(signal.SIGINT, before)
        return {**facts(s), 'null': [round(null.real, 1), round(null.imag, 1)], 'source': live.source.report(), 'play': got}


def play(a):
    """Plays a file, or what another program writes. - is standard input, tcp:PORT a local connection, tone:HZ a test tone."""
    source, kind, rate, gain, seconds = a.source, a.kind, a.rate, 1., a.seconds
    if source.startswith('tone:'):
        kind, rate, seconds = 'cf32', TONE_RATE, seconds or 5.
    elif source == '-' or source.startswith('tcp:'):
        if not kind or not rate:
            raise SystemExit('--kind and --rate are needed for a stream')
    else:
        path, kind, rate, middle = samples.about(Path(source).expanduser(), rate, kind)
        gain, source = .9 / samples.loudest(path, kind), str(path)              # the loudest value stays a little below full strength
        length = path.stat().st_size / (2 * np.dtype(samples.KINDS[kind]).itemsize) / rate
        seconds = seconds or length + .1
        if length > MOST - .1:
            say(f'The file is {length:.1f} s long. Only the first {min(seconds, MOST):.1f} s are played.')
        if middle:
            say(f'It was recorded at {middle / 1e6} MHz and is played around {a.mhz} MHz.')
    with session(a) as s:
        got = _live(a, s, source, kind, rate, min(max(seconds or 30., 1.), MOST), a.shift, a.level, gain)
    tell(got)
    return bool(got['play']['fault'])


def serve(a):
    """Waits for a program that uses SoapySDR, such as GNU Radio, and plays what it sends (soapy/)."""
    link, asked = server.meet(a.port, a.mhz, a.level, a.seconds, not a.transmit)
    got = error = None
    try:
        with session(a) as s:
            got = _live(a, s, f'fd:{link.fileno()}', asked['kind'], asked['rate'], min(max(a.seconds, 1.), MOST), asked['shift'], asked['level'], 1.)
        tell(got)
        error = got['play']['fault']
    except BaseException as e:
        error = repr(e)
        raise
    finally:
        server.report(link, got and got['source'], error)
    return bool(error)


def turns(a):
    """Sends a file, receives, sends it again and so on, without loading anything in between (docs/receive-and-transmit.md)."""
    path, kind, rate, _ = samples.about(a.source.expanduser(), a.rate, a.kind)
    if len(found := usb.adapters()) != 1:            # the receiver takes the first one it finds
        raise SystemExit(f'exactly one adapter has to be plugged in, and there are {len(found)}')
    if Path('/sys/module/mt7921u').exists():
        raise SystemExit('The kernel driver mt7921u is loaded, and would take the adapter in between: sudo modprobe -r mt7921u')
    with session(a) as s:
        got = turnaround.run(s, path.read_bytes(), kind, rate, a.receiver.expanduser().resolve(), a.folder, a.rounds, a.send, a.listen, a.listen_mhz, power(a),
                             a.shift, a.level, a.gain)
        tell({**facts(s), **got})


def tones_(a):
    """Plays a file of words for the tone generator, which can be a narrow signal anywhere within 39 MHz (docs/tone-hopping.md)."""
    words = tones.Tones(np.fromfile(a.file, '<u4'))
    if words.count * tones.EVERY > MOST:
        raise SystemExit(f'at most {MOST} s')
    with session(a) as s:
        level_power = power(a)
        s.practise()
        got = s.play(words, power=level_power, tones=True, step=tones.COPY, quiet=tones.quiet())
        got = {**facts(s), 'play': got}
    tell(got)
    return bool(got['play']['fault'])


def compare_(a):
    """Says how closely a recording follows the file that was played: error, mirror image, carrier, frequency. Needs no adapter."""
    path, kind, rate, _ = samples.about(a.sent.expanduser(), a.rate, a.kind)
    new = regs.TICKS / player.USUAL
    sent, = compare.played(np.memmap(path, 'u1', 'r'), kind, rate, [(0, int(a.seconds * new))], .9 / samples.loudest(path, kind), a.warm,
                           shift=a.shift, mhz=a.mhz, ppm=a.ppm, level=a.level)
    path, kind, rate, middle = samples.about(a.recording.expanduser(), a.recorded_rate, a.recorded_kind)
    middle = a.recorded_mhz * 1e6 if a.recorded_mhz else middle or a.mhz * 1e6
    start = max(0., compare.begins(path, kind, rate) - compare.BEFORE)
    got = compare.cut(path, kind, rate, start, a.seconds + 2, new, middle - a.mhz * 1e6)
    out = compare.fit(sent, got, new, a.mhz, null=complex(*a.null) if a.null else None)
    if not out:
        raise SystemExit('The signal is not in the recording')
    tell({**out, 'starts_at_s': round(start + out['starts_at_s'], 4)})


def parser():
    p = ArgumentParser(prog='mt7921tx', description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest='command', required=True, metavar='COMMAND')

    def command(name, function, radio=True):
        c = commands.add_parser(name, help=function.__doc__, description=function.__doc__)
        c.set_defaults(function=function)
        if radio:
            c.add_argument('--image', type=Path, help='the program for the chip. Else MT7921TX_IMAGE, or firmware/build/iqtx.bin')
            c.add_argument('--adapter', metavar='PLACE', help='which one, as `mt7921tx list` shows it, if there are several')
            c.add_argument('--mhz', type=int, default=2437, choices=regs.FREQUENCIES, metavar='MHZ',
                           help='any whole one from 2403 to 2481, or 5180, 5240, 5745, 5785, 5825 (default 2437)')
            how = c.add_mutually_exclusive_group()
            how.add_argument('--cold', action='store_true', help='start without the vendor firmware, with the radio settings that come with this package')
            how.add_argument('--copies', type=Path, nargs='+', metavar='COPY', help='the same with settings of this adapter, from `mt7921tx save`')
        return c

    def values(c, null):
        """What decides which values a file becomes."""
        c.add_argument('--level', type=float, default=0., metavar='DB', help='0 to -40 dB (default 0)')
        c.add_argument('--ppm', type=float, default=0., help='millionths to add to the frequency, if the crystal is that much slow (default 0)')
        c.add_argument('--warm', type=float, default=1., metavar='PART',
                       help='how much of the usual drift while the adapter warms up is taken off, 0 for none (default 1)')
        c.add_argument('--null', type=float, nargs=2, metavar=('I', 'Q'), help=null)

    def sending(c, samples_=True):
        c.add_argument('--transmit', action='store_true', help='switch the transmitter on')
        c.add_argument('--power', type=int, default=0, choices=range(81), metavar='STEPS', help='0 to 80, about 0.13 dB stronger per step (default 0)')
        if samples_:
            values(c, 'the I/Q value at which no carrier is left, as examples/loopback.py finds it (default: that of our adapter)')
            c.add_argument('--store', type=float, default=.5, metavar='S', help='seconds that wait ready to play (default 0.5)')
            c.add_argument('--moment', type=int, default=player.MOMENT, choices=range(8),
                           help=f'when the transmit path is switched on: makes a start clean or noisy (default {player.MOMENT}, docs/noisy-starts.md)')

    command('list', list_, False)
    command('check', check)
    c = command('save', save)
    c.add_argument('file', type=Path)
    c = command('play', play)
    c.add_argument('source')
    c.add_argument('--kind', choices=samples.KINDS, help='how the samples are written, if the name of the file does not say it')
    c.add_argument('--rate', type=float, metavar='HZ', help='samples per second, 1,000 to 10 million')
    c.add_argument('--seconds', type=float, help=f'at most so long, up to {MOST}')
    c.add_argument('--shift', type=float, default=0., metavar='HZ', help='so far above the middle')
    sending(c)
    c = command('serve', serve)
    c.add_argument('--port', type=int, default=server.PORT)
    c.add_argument('--seconds', type=float, default=30., help=f'at most so long, up to {MOST} (default 30)')
    sending(c)
    c = command('turns', turns)
    c.add_argument('source', type=Path)
    c.add_argument('folder', type=Path, help='for what is received: received1.cs16 and so on, 40 million samples per second')
    c.add_argument('--receiver', type=Path, required=True, help='iqtx_receive (integrations/birriasdr)')
    c.add_argument('--kind', choices=samples.KINDS)
    c.add_argument('--rate', type=float, metavar='HZ')
    c.add_argument('--rounds', type=int, default=3, help='plays, with a reception between them (default 3)')
    c.add_argument('--send', type=float, default=1., metavar='S', help='seconds of each play (default 1)')
    c.add_argument('--listen', type=float, default=1., metavar='S', help='seconds of each reception (default 1)')
    c.add_argument('--listen-mhz', type=int, default=2437)
    c.add_argument('--gain', type=int, nargs=3, metavar=('LNA', 'FILTER', 'DIGITAL'), help='a fixed receive gain. Without it the chip chooses')
    c.add_argument('--shift', type=float, default=0., metavar='HZ')
    sending(c, False)
    c.add_argument('--level', type=float, default=0., metavar='DB')
    c = command('compare', compare_, False)
    c.add_argument('sent', type=Path, help='the file that was played')
    c.add_argument('recording', type=Path)
    c.add_argument('--kind', choices=samples.KINDS)
    c.add_argument('--rate', type=float, metavar='HZ')
    c.add_argument('--recorded-kind', choices=samples.KINDS)
    c.add_argument('--recorded-rate', type=float, metavar='HZ')
    c.add_argument('--recorded-mhz', type=float, help='where the receiver was tuned, if not to --mhz')
    c.add_argument('--mhz', type=int, default=2437)
    c.add_argument('--shift', type=float, default=0., metavar='HZ', help='as for `play`, like the next four')
    values(c, 'as `play` printed it. Then the best one is worked out, and whether the start was a noisy one (docs/noisy-starts.md)')
    c.add_argument('--seconds', type=float, default=.3, help='how much of the file, from its beginning (default 0.3)')
    c = command('tones', tones_)
    c.add_argument('file', type=Path)
    sending(c, False)
    return p


def main(arguments=None):
    a = parser().parse_args(arguments)
    try:
        return int(a.function(a) or 0)
    except (OSError, RuntimeError, ValueError) as e:
        say(f'{type(e).__name__}: {e}')
        return 1


if __name__ == '__main__':
    sys.exit(main())
