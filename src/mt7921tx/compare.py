# SPDX-License-Identifier: MIT
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""How closely a recording follows the values that were sent (docs/setup.md, "Record and compare").

The adapter's carrier and its sample clock come from one crystal, so one error in frequency explains both. In every millisecond the recording is taken
as the signal, its mirror image, the leaking carrier and the receiver's own steady offset, plus the rest. The rest is the error, noise included."""
import numpy as np

from . import player, stream
from .samples import KINDS, iq, numbers, resample, turn

REACH = 25.                                          # ppm that the two crystals may be apart
STEP, CALM = 1e-3, 100                               # seconds, and so many of them together, to find where a recording gets louder
BEFORE = .6                                          # seconds that `fit` gets from before that
SHORT = 64                                           # values over which the phase counts as steady
NOISY = 4.                                           # steps. The mean pulse was 0 in clean starts and 8 to 34 in noisy ones (docs/noisy-starts.md)


def played(data, kind, old, parts, gain=1., warm=1., **how):
    """What `mt7921tx play` makes of the samples in a file's bytes, as if every value left on time, and without the null value.

    parts: which values, as (first, how many). gain, warm, how: as for stream.Live. The player takes off how the adapter's frequency usually falls
    while it warms up. So on air the signal moves away from the leaking carrier, and only with that in the values does one crystal explain both."""
    convert, made, out = stream.Converter(old, player.USUAL, offset=0, warm=warm, late=np.zeros(stream.LAP), **how), 0, [[] for _ in parts]
    for a in range(0, len(data) + stream.READ, stream.READ):         # as the player reads them, because the frequency changes with every piece
        x = data[a:a + stream.READ]
        values = iq(convert(numbers(x, kind) * np.float32(gain)) if len(x) else convert.rest()).astype(np.complex64)
        for (first, count), got in zip(parts, out):
            got.append(values[max(0, first - made):max(0, first + count - made)])
        made += len(values)
        if not len(x) or made >= max(first + count for first, count in parts):
            break
    return [np.concatenate(got) for got in out]


def begins(path, kind, rate):
    """The second at which a recording gets louder and stays so for a while. 0 if it doesn't."""
    raw, n = np.memmap(path, KINDS[kind], 'r'), 2 * max(1, round(rate * STEP))
    raw = raw[:len(raw) // n * n]
    loud = [raw[a:a + 256 * n].reshape(-1, n // 2, 2).astype(np.float32).var(1).sum(1) for a in range(0, len(raw), 256 * n)]
    if len(raw) < 2 * CALM * n:
        return 0.
    calm = np.median(np.lib.stride_tricks.sliding_window_view(np.concatenate(loud), CALM), 1)       # single bursts don't count
    low, high = calm.min(), calm.max()
    return (int(np.argmax(calm > np.sqrt(low * high))) + CALM // 2) * STEP if high > 2 * low else 0.


def cut(path, kind, rate, start, seconds, new, hz=0.):
    """A part of a recording without its steady offset, moved by `hz` and then at the rate `new`."""
    size = np.dtype(KINDS[kind]).itemsize
    raw = np.fromfile(path, KINDS[kind], 2 * int(seconds * rate), offset=2 * int(start * rate) * size)
    got = numbers(raw[:len(raw) // 2 * 2].tobytes(), kind)
    got -= got.mean()
    return resample(turn(got, hz, rate) if hz else got, rate, new)       # in this order, as `new` can be too low for where it was


def _part(u, a, block, delay):
    """`block` values of `u` from `a` on as the receiver gets them: held, and a fraction of a value late."""
    side = 64
    v = u[max(0, a - side):a + block + side]
    v = np.pad(v, (side - min(a, side), max(0, a + block + side - len(u))))
    f = np.fft.fftfreq(len(v))
    return np.fft.ifft(np.fft.fft(v) * np.sinc(f) * np.exp(-2j * np.pi * f * (delay + .5)))[side:-side]


def _strengths(parts, r):
    """Of the columns of `parts` in `r`, by least squares. Also if two columns are the same."""
    back = np.conj(parts.T)
    return np.linalg.lstsq(back @ parts, back @ r, rcond=1e-12)[0]


def _lines(x, rate, low, high, count=8, width=6.):
    """Frequencies of the strongest steady tones between `low` and `high` Hz."""
    size = 1 << int(np.ceil(np.log2(len(x))))
    n = max(1, round(width * size / rate))
    f = np.arange(int(low * size / rate), int(high * size / rate))
    power = np.convolve(abs(np.fft.fft(x, size)[f]) ** 2, np.ones(n), 'same')
    out = []
    for _ in range(count):
        k = int(np.argmax(power))
        out.append(f[k] * rate / size)
        power[max(0, k - 2 * n):k + 2 * n + 1] = 0
    return out


def fit(sent, got, rate, mhz=2437, reach=REACH, first=1.5, ppm=0., null=None):
    """Both at `rate`, the recording centred on the frequency that the adapter was tuned to. Searched within `reach` ppm of `ppm` (how much too low
    the adapter's frequency is) and the `first` seconds. None if the signal is not there.

    Returns decibels against the signal: error_db (all that is left), equalized_error_db (after the filter that suits best, which is what most
    receivers do), phase_corrected_error_db (with the phase wobble taken out as well), receiver_noise_db (what the recording holds in the same band
    before the start, if it begins early enough), mirror_db, carrier_db. And phase_wobble_deg, ppm as found, starts_at_s, compared_s.

    null: the null value of that play, if `sent` is in the generator's steps. Then there are also best_null, at which no carrier would have been
    left, and pulse_steps, the mean pulse where the I word passes the generator's zero upwards. It tells a noisy start (more than NOISY)."""
    block = 1 << round(np.log2(rate * 1e-3))
    blocks = min(len(sent), int(rate / 2)) // block
    if not blocks:
        raise ValueError('too short')
    # The stretch to look for: up to 16 ms in the first half second, strong and wide, so that its place in time is clear.
    spectra = np.array([abs(np.fft.fft(sent[a * block:(a + 1) * block])) ** 2 for a in range(blocks)])
    many = min(16, blocks)
    sums = np.array([spectra[a:a + many].sum(0) for a in range(0, blocks - many + 1, max(1, many // 2))])
    loud, strong = spectra.sum(1).max(), sums.sum(1)
    score, every = np.where(strong > strong.max() / 4, np.sqrt(sums).sum(1) ** 2 / strong, 0), max(1, many // 2)
    stretches = []                                   # the best one, and others in case it looks alike in several places
    while len(stretches) < 4 and score.max() > 0:
        n = int(np.argmax(score))
        stretches.append(n * every * block)
        score[max(0, n - 3):n + 4] = 0
    band = spectra.sum(0)
    band = band > band.max() * 1e-3
    look, long = got[:max(stretches) + int(first * rate)], many * block
    if len(look) < 2 * long:
        return None
    # Every frequency the signal uses counts the same here. Else a steady tone in it decides, which says nothing about time.
    size, step = 1 << int(np.ceil(np.log2(len(look) + long))), rate / block
    heard = sum(abs(np.fft.fft(look[a:a + block])) ** 2 for a in range(0, len(look) - block + 1, block))
    around = int(np.ceil(reach * mhz / step))
    used = np.any([np.roll(band, round(-ppm * mhz / step) + k) for k in range(-around, around + 1)], 0)
    weight = np.repeat(np.sqrt(used / (heard + heard.max() * 1e-12)), size // block)
    weight = np.roll(weight, -(size // block // 2))
    spectrum = np.fft.fft(look, size) * weight
    total = np.concatenate(([0], np.cumsum(abs(np.fft.ifft(spectrum)[:len(look)]) ** 2)))
    level = total[long:] - total[:-long]
    level = np.sqrt(np.maximum(level, level.max() / 4))  # that stretch is a strong one, so silence doesn't count
    lines = _lines(look, rate, (-ppm - reach) * mhz, (-ppm + reach) * mhz)         # one of them is the leaking carrier

    def alike(at):
        """Where the stretch at `at` could be, and with which frequency."""
        part, best, places = _part(sent, at, long, 0), [], {}
        for hz in lines:
            this = np.fft.fft(turn(part, hz, rate), size) * weight
            like = abs(np.fft.ifft(spectrum * np.conj(this)))[:len(level)] / level
            for _ in range(4):                       # a melody looks alike in several places
                n = int(np.argmax(like))
                best.append((float(like[n]), n, float(hz)))
                like[max(0, n - 16):n + 17] = 0
        for _, n, hz in sorted(best, reverse=True):
            if not any(abs(n - k) < 17 for k in places) and len(places) < 6:
                places[n] = hz
        return places.items()

    def parts_at(a, where, hz, phase=0.):
        """The signal at `a`, its mirror image, the carrier and the receiver's offset. And what was received."""
        b = int(np.floor(where))
        s = _part(sent, a, block, where - b)
        back = np.exp(-1j * (phase + 2 * np.pi * hz / rate * np.arange(block)))
        return np.stack((s, np.conj(s), np.ones(block), back), 1), got[b:b + block] * back             # `back` is also where the HackRF's own offset ends up

    def look_at(*where):
        """How strong each of them is, the parts themselves, and what is left."""
        parts, r = parts_at(*where)
        c = _strengths(parts, r)
        return c, parts, r - parts @ c

    def unexplained(where, hz, at, places):
        left = [(1e-30, 1e-30)]
        for a in places:
            now = where + (a - at) * (1 - hz / mhz / 1e6)
            if 0 <= now < len(got) - block:
                c, parts, rest = look_at(a, now, hz)
                left.append((np.linalg.norm(rest) ** 2, np.linalg.norm(c[0] * parts[:, 0]) ** 2))
        rest, signal = np.sum(left, 0)
        return rest / signal

    def settle(where, hz, at):
        """Time and frequency there, closer and closer. Then how much of the file stays unexplained."""
        here, wide, near = range(at, at + long, max(1, many // 4) * block), 16., 30.
        for _ in range(10):
            where = min(where + wide * np.linspace(-1, 1, 5), key=lambda v: unexplained(v, hz, at, here))
            hz = min(hz + near * np.linspace(-1, 1, 5), key=lambda v: unexplained(where, v, at, here))
            wide, near = wide / 2, near / 1.6
        return unexplained(where, hz, at, range(0, blocks * block, max(1, blocks // 16) * block)), where, hz

    found = []
    for at in stretches:                             # a rough fit can be a few us beside the right place
        left, where, hz = min(settle(float(n), hz, at) for n, hz in alike(at))
        found.append((left, where - at * (1 - hz / mhz / 1e6), hz))
        if left < .05:
            break
    left, where, hz = min(found)
    if left > .5:
        return None

    def follow(where, hz):
        """From the front, following only the phase. The powers in every block, and where it was with which frequency."""
        rows, path, phase, before, old = [], [], 0., None, 0
        for a in range(0, len(sent) - block + 1, block):
            now = where + a * (1 - hz / mhz / 1e6)
            b = int(np.floor(now))
            if b < 0:
                continue
            if b + block > len(got):
                break
            phase, old = phase + 2 * np.pi * hz / rate * (b - old), b
            c, parts, rest = look_at(a, now, hz, phase)
            power = (abs(parts[:, 0]) ** 2).sum()
            if power < loud / block / 100:
                before = None
                continue
            if before is not None:
                change = .3 * np.angle(c[0] * np.conj(before)) / (2 * np.pi) * rate / block
                hz, where = hz + change, where + a * change / mhz / 1e6
            before = c[0]
            path.append((a, now, hz, phase))
            rows.append((abs(c[0]) ** 2 * power, abs(c[1]) ** 2 * power, abs(c[2]) ** 2 * block, (abs(np.fft.fft(rest)[band]) ** 2).sum() / block))
        return rows, path

    rows, path = follow(where, hz)
    if len(rows) > 8:                                # the time once more, now that the frequency is known everywhere
        some = path[4::max(1, len(path) // 32)]
        off, wide = 0., .5
        for _ in range(6):
            off = min(off + wide * np.linspace(-1, 1, 5), key=lambda v: sum(
                np.linalg.norm(look_at(a, now + v, hz)[2]) ** 2 for a, now, hz, _ in some if 0 <= now + v < len(got) - block - 1))
            wide /= 2
        where, hz = where + off, path[0][2]
        rows, path = follow(where, hz)

    def equalized(path):
        """The same blocks as a receiver sees them that evens out its channel and follows the phase."""
        window = np.hanning(block + 1)[:-1, None]
        zero = -1024 - null.real if null is not None else 0.
        up = np.concatenate(([False], (sent.real[1:] >= zero) & (sent.real[:-1] < zero))).astype(np.complex64)
        spectra, carrier = [], []
        for a, now, hz, phase in path:
            parts, r = parts_at(a, now, hz, phase)
            r = np.stack((r, _part(up, a, block, now % 1)), 1)
            c = _strengths(parts, r)
            r = r - parts[:, 1:] @ c[1:]             # what is left are the signal, the error, and the places where I passes zero
            turned = np.exp(-1j * np.angle(c[0, 0]))
            spectra.append(np.fft.fft(np.concatenate((parts[:, :1], r[:, :1] * turned, r[:, 1:]), 1) * window, axis=0).T)
            carrier.append(c[2, 0] * turned)
        power = (abs(np.array(spectra)[:, 0]) ** 2).sum(0)
        used = power > power.max() * 1e-3            # the window keeps this from reaching beyond the signal, unlike `band`
        s, r, p = np.swapaxes(spectra, 0, 1) * used
        power = np.where(used, power, 1)
        channel = (r * np.conj(s)).sum(0) / power
        p = np.fft.ifft((p - (p * np.conj(s)).sum(0) / power * s) * channel)
        s, r = np.fft.ifft(s * channel), np.fft.ifft(r)
        signal = (abs(s) ** 2).sum()
        out = {'equalized_error_db': (abs(r - s) ** 2).sum() / signal * len(path) / (len(path) - 1)}
        cross, weight = ((v).reshape(len(path), -1, SHORT).sum(2) for v in (r * np.conj(s), abs(s) ** 2))
        r = r * np.exp(-1j * np.repeat(np.angle(cross), SHORT, 1))
        out['phase_corrected_error_db'] = left = (abs(r - s) ** 2).sum() / signal
        out = {k: round(float(10 * np.log10(v)), 1) for k, v in out.items()}
        wobble = (weight * np.angle(cross) ** 2).sum() / weight.sum() - left / 2 / SHORT / used.mean()          # noise looks like a little wobble
        out['phase_wobble_deg'] = round(float(np.degrees(np.sqrt(max(0, wobble)))), 1)
        if null is not None:
            middle = used & (abs(np.fft.fftfreq(block)) < .01)
            best = null - np.mean(carrier) / channel[middle if middle.any() else used].mean()
            out['best_null'] = [round(float(best.real), 1), round(float(best.imag), 1)]
            out['pulse_steps'] = round(float((np.conj(p) * (r - s)).sum().real / (abs(p) ** 2).sum()), 1)
        return out

    start = where / rate
    if len(rows) < 2:
        return None
    # The receiver's own noise in the same band, from before the start. The adapter's carrier comes on a little earlier.
    quiet = [got[a:a + block] for a in range(0, int((start - .15) * rate) - block, 4 * block)]
    noise = np.mean([(abs(np.fft.fft(q - q.mean())[np.roll(band, round(hz / step))]) ** 2).sum() / block for q in quiet]) * len(rows) if quiet else np.nan
    signal, mirror, carrier, rest = np.array(rows).sum(0)
    db = lambda v: round(float(10 * np.log10(v / signal + 1e-12)), 1)
    return {'error_db': db(rest), **equalized(path), 'receiver_noise_db': db(noise) if quiet else None, 'mirror_db': db(mirror), 'carrier_db': db(carrier),
            'ppm': round(float(-hz / mhz), 2), 'starts_at_s': round(float(start), 4), 'compared_s': round(len(rows) * block / rate, 3)}


def on_air(sent, rate, out=8e6, mhz=2437, ppm=0., start=.42, carrier_db=0., mirror_db=-30., noise_db=-25., seed=1, fine=4):
    """What a receiver would record: every value held, the crystal's error on both clocks, carrier, mirror image, noise.

    Calculated `fine` times finer and filtered, as a receiver does before it samples. For short pieces."""
    rng, n = np.random.default_rng(seed), int(out * (len(sent) / rate + .02))
    strength = np.sqrt(np.mean(abs(sent) ** 2))
    t = np.arange(n * fine) / (out * fine) - .01
    step = rate / (out * fine)
    now = t * (1 - ppm * 1e-6) * rate - step / 2
    index = np.floor(now).astype(int)
    on = (index >= 0) & (index < len(sent))
    held = np.concatenate((sent / strength, np.zeros(2))).astype(np.complex64)      # the last two stand for the time before and after
    later = np.clip((now + step - index - 1) / step, 0, 1)       # the share of the next value in this step
    x = held[np.where(on, index, -1)] * (1 - later) + held[np.where((index >= -1) & (index < len(sent)), index + 1, -1)] * later
    x = resample(x.astype(np.complex64), out * fine, out)
    on = on[::fine]
    x = (x + 10 ** (mirror_db / 20) * np.conj(x) + 10 ** (carrier_db / 20) * on) * np.exp(-2j * np.pi * ((mhz * ppm * t[::fine]) % 1))
    x = np.concatenate((np.zeros(round((start - .01) * out)), x))
    return (x + 10 ** (noise_db / 20) / np.sqrt(2) * (rng.normal(size=len(x)) + 1j * rng.normal(size=len(x)))).astype(np.complex64)
