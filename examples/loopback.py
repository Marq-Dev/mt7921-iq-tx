# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""Plays noise 4.5 MHz wide, records it with a HackRF, and says how closely the recording follows it, whether it was a clean start, and which null
value suits the adapter best. The numbers suit a board report.

    python3 examples/loopback.py --tone --transmit                                        # first: does it arrive, and how loud is it?
    python3 examples/loopback.py --gain 16 24 --transmit
    python3 examples/loopback.py --gain 16 24 --moment 0 1 2 3 4 5 6 7 --times 3 --transmit      # which moment is clean?

Only over a cable with attenuators (docs/safety.md). All other options are those of `mt7921tx play`, such as --power or --cold. Without
--transmit everything happens except that the generator stays off. The HackRF only receives. Its recordings are deleted unless --keep says where to
put them, because they can hold other people's traffic."""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
from contextlib import contextmanager, redirect_stdout
import io
import json
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np

from mt7921tx import cli, compare, player, regs

HACKRF = ['hackrf_transfer']
BESIDE, RATE = 3, 12_800_000                         # the HackRF is tuned so many MHz lower, because it is deaf in its middle
SENT, WIDE = 5_760_000, 4.5e6                        # samples per second of the noise, and its width in Hz
TONE, TONE_LEVEL = 250_000, -20                      # Hz above the middle, dB
TARGET = -20.                                        # dBFS, for the noise. Its peaks are 13 dB higher
LOUDER = 6.                                          # dB, the noise at full strength against the tone
PIECE = .3                                           # seconds of the noise that are compared in each second


def noise(seconds, seed=1):
    """One second of it, over and over, as cs16."""
    x = np.fft.ifft(np.random.default_rng(seed).normal(size=(SENT, 2)) @ [1, 1j] * (abs(np.fft.fftfreq(SENT, 1 / SENT)) < WIDE / 2))
    x = np.stack((x.real, x.imag), 1)
    return np.tile(np.rint(x / abs(x).max() * 32000).astype('<i2'), (seconds, 1))


@contextmanager
def recorder(path, mhz, gain):
    """The HackRF writes into `path` while this is open. Without its amplifier and without power on its antenna socket."""
    command = [*HACKRF, '-r', str(path), '-f', str(int((mhz - BESIDE) * 1e6)), '-s', str(RATE), '-b', '10000000', '-a', '0', '-p', '0',
               '-l', str(gain[0]), '-g', str(gain[1]), '-n', str(120 * RATE)]
    with open(path.with_suffix('.log'), 'wb') as log:
        try:
            child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        except FileNotFoundError as e:
            raise SystemExit(f'{HACKRF[0]} is missing (Debian, Ubuntu and Homebrew: package hackrf)') from e
    try:
        end = time.monotonic() + 8
        while not path.exists() or path.stat().st_size < RATE:                    # half a second
            if child.poll() is not None or time.monotonic() > end:
                raise SystemExit('The HackRF does not record:\n' + path.with_suffix('.log').read_text(errors='replace')[-600:])
            time.sleep(.05)
        yield
        time.sleep(.3)
        if child.poll() is not None:
            print('The HackRF stopped too early. The disk may be too slow.', file=sys.stderr)
    finally:
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            try:
                child.wait(5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def db(x):
    return round(float(10 * np.log10(x + 1e-20)), 1)


def loudness(path, start):
    """How much of the receiver's range a second of the recording uses."""
    raw = np.fromfile(path, np.int8, 2 * RATE, offset=2 * int((start + .05) * RATE)).astype(np.float32) / 128
    return {'recorded_dbfs': db(raw.reshape(-1, 2).var(0).sum()), 'largest_value': round(float(abs(raw).max()), 2)}


def tone(path, start, mhz):
    """Where the strongest line is, and how much weaker carrier and mirror image are."""
    rate = regs.TICKS / player.USUAL
    x = compare.cut(path, 'cs8', RATE, start + .2, .5, rate, -BESIDE * 1e6)
    power, hz = abs(np.fft.fftshift(np.fft.fft(x * np.hanning(len(x))))) ** 2, np.fft.fftshift(np.fft.fftfreq(len(x), 1 / rate))
    at = hz[int(np.argmax(power))]
    near = {k: power[abs(hz - f) < 2e3].sum() for k, f in (('tone', at), ('carrier', at - TONE), ('mirror', at - 2 * TONE))}
    return {'line_at_mhz': round(mhz + at / 1e6, 4), 'expected_at_mhz': mhz + TONE / 1e6, 'share_of_all_db': db(near['tone'] / power.sum()),
            'carrier_db': db(near['carrier'] / near['tone']), 'mirror_db': db(near['mirror'] / near['tone'])}


def follows(path, start, sent, seconds, mhz, null, how):
    """The beginning of every second against what the player made of it. how: the play's options for its values."""
    rate, found = regs.TICKS / player.USUAL, []
    parts = compare.played(sent.tobytes(), 'cs16', SENT, [(int(s * rate), int(PIECE * rate)) for s in range(seconds)], .9 * 32768 / abs(sent.astype(int)).max(),
                           mhz=mhz, **how)
    begin, long, search = max(0., start - .5), PIECE + 1, {'first': .8}
    for s, x in enumerate(parts):
        got = compare.fit(x, compare.cut(path, 'cs8', RATE, begin + s, long, rate, -BESIDE * 1e6), rate, mhz, null=null, **search)
        found.append(got or {})
        if got:                                      # from now on it is known where to look
            begin, long, search = begin + got['starts_at_s'] - .02, PIECE + .05, {'first': .04, 'ppm': got['ppm'], 'reach': 1.}
    there = [f for f in found if f]
    if not there:
        return {'heard': False}
    pulse = float(np.median([f['pulse_steps'] for f in there]))
    each = 'error_db', 'equalized_error_db'
    return {'start': 'noisy' if abs(pulse) > compare.NOISY else 'clean', **{f'{k}_each_second': [f.get(k) for f in found] for k in each},
            **{k: v for k, v in there[0].items() if k not in each}, 'pulse_steps': round(pulse, 1)}


def main():
    p = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    p.add_argument('--mhz', type=int, default=2437, choices=regs.FREQUENCIES, metavar='MHZ')
    p.add_argument('--tone', action='store_true', help=f'a second of a tone at {TONE_LEVEL} dB instead of the noise')
    p.add_argument('--seconds', type=int, default=5, choices=range(1, 31), metavar='S', help='of noise, 1 to 30 (default 5)')
    p.add_argument('--gain', type=int, nargs=2, default=(16, 20), metavar=('LNA', 'VGA'), help="the HackRF's, 0 to 40 in steps of 8 and 0 to 62 in steps of 2")
    p.add_argument('--moment', type=int, nargs='+', default=[player.MOMENT], choices=range(8))
    p.add_argument('--times', type=int, default=1, help='plays for each moment, and each one loads the program again')
    p.add_argument('--keep', type=Path, metavar='FOLDER', help='keep the recordings there')
    a, more = p.parse_known_args()
    asked = cli.parser().parse_args(['play', '-', *more])
    how, out = {k: getattr(asked, k) for k in ('shift', 'level', 'ppm', 'warm')}, []
    with tempfile.TemporaryDirectory() as folder:
        folder, bad = a.keep or Path(folder), 0
        folder.mkdir(parents=True, exist_ok=True)
        if not a.tone:
            sent = noise(a.seconds)
            sent.tofile(folder / 'noise.cs16')
        what = [f'tone:{TONE}', '--level', TONE_LEVEL, '--seconds', 1] if a.tone else [folder / 'noise.cs16', '--rate', SENT]
        for n, moment in enumerate(a.moment * a.times):
            path, told = folder / f'recording{n + 1}.cs8', io.StringIO()
            with recorder(path, a.mhz, a.gain), redirect_stdout(told):
                bad |= cli.main([str(v) for v in ('play', *what, '--mhz', a.mhz, '--moment', moment, *more)])
            got, start = json.loads(told.getvalue() or '{}'), compare.begins(path, 'cs8', RATE)
            out.append({'moment': moment, 'gain': a.gain, 'fault': got.get('play', {}).get('fault', 'did not play'), **loudness(path, start)})
            if not start:
                out[-1]['heard'] = False             # nothing got louder: generator off, another port, held paths, or too little gain
            elif a.tone:
                out[-1].update(tone(path, start, a.mhz), more_gain_for_the_noise_db=round(TARGET - LOUDER - out[-1]['recorded_dbfs']))
            else:
                out[-1].update(follows(path, start, sent, a.seconds, a.mhz, complex(*got['null']), how))
            out[-1]['adapter'] = got
            print(json.dumps({k: v for k, v in out[-1].items() if k != 'adapter'}), file=sys.stderr, flush=True)
            if not a.keep:
                path.unlink()
    print(json.dumps(out, indent=1))
    return bad


if __name__ == '__main__':
    sys.exit(main())
