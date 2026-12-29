#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 the mt7921-iq-tx contributors
"""QPSK made and read by GNU Radio's own blocks, sent through the SoapySDR driver. Needs the Python that has GNU Radio.

    mt7921tx serve --mhz 2437 --seconds 20 --transmit                 # waits. Without --transmit nothing is sent
    python3 soapy/gnuradio_qpsk.py send --mhz 2437 --seconds 18
    python3 soapy/gnuradio_qpsk.py read recording.cs8 --rate 8e6      # counts the wrong bits in a recording at the same frequency

2 million samples and 1 Mbit per second, differential, about 0.7 MHz wide. The bits repeat a random sequence of 32,767.
This file is under the GPL because it uses GNU Radio. The rest of the repository is not.
"""
from argparse import ArgumentParser, RawDescriptionHelpFormatter
import json

from gnuradio import blocks, digital, filter, gr, soapy
from gnuradio.filter import firdes
import numpy as np

RATE, SPS = 2e6, 4


def sequence():
    state, out = 1, []
    for _ in range(32767):                           # x^15 + x^14 + 1
        out.append(state & 1)
        state = state >> 1 | ((state ^ state >> 1) & 1) << 14
    return np.array(out, np.uint8)


def shape():
    return {'constellation': digital.constellation_dqpsk().base(), 'differential': True, 'samples_per_symbol': SPS, 'excess_bw': .35}


def send(seconds, mhz, port):
    g = gr.top_block()
    data = np.packbits(np.tile(sequence(), 8)).tolist()
    out = soapy.sink(f'driver=mt7921au,port={port}', 'fc32', 1, '', '', [''], [''])
    out.set_sample_rate(0, RATE)
    out.set_frequency(0, mhz * 1e6)
    out.set_gain(0, 0.)
    g.connect(blocks.vector_source_b(data, True), digital.generic_mod(**shape()), blocks.multiply_const_cc(.3),
              blocks.head(gr.sizeof_gr_complex, int(seconds * RATE)), out)
    g.run()


def loud(x, piece):
    """The part of the recording in which the signal is on, in whole pieces."""
    power = np.array([np.mean(abs(p - p.mean()) ** 2) for p in x[:len(x) // piece * piece].reshape(-1, piece)])
    usual = np.quantile(power, .8)
    on = np.flatnonzero((power > usual / 2) & (power < usual * 2))
    return x[on[0] * piece:(on[-1] + 1) * piece]


def read(path, rate):
    if rate / RATE % 1:
        raise SystemExit(f'a multiple of {RATE:g} samples per second')
    x = loud(np.fromfile(path, np.int8).astype(np.float32).view(np.complex64), int(rate / 100))
    x = (x - x.mean()) / x.std()
    g, got = gr.top_block(), blocks.vector_sink_b()
    g.connect(blocks.vector_source_c(x, False), filter.fir_filter_ccf(int(rate / RATE), firdes.low_pass(1, rate, .5e6, .3e6)),
              digital.generic_demod(**shape(), freq_bw=.02, timing_bw=.02, phase_bw=.02), got)
    g.run()
    received, want = np.array(got.data(), np.uint8), sequence()
    n, wrong = len(want), []
    spectrum = np.conj(np.fft.fft(1. - 2 * want))
    for a in range(0, len(received) - n + 1, n):     # each stretch against the sequence at its best place
        like = np.fft.ifft(np.fft.fft(1. - 2 * received[a:a + n]) * spectrum).real
        wrong.append(round((n - like.max()) / 2))
    middle = wrong[1:-1]                             # the receiver settles in the first one, and the signal ends in the last
    print(json.dumps({'seconds': round(len(x) / rate, 2), 'bits': len(middle) * n, 'wrong': sum(middle), 'stretches': len(middle),
                      'without_a_wrong_bit': middle.count(0)}))


if __name__ == '__main__':
    p = ArgumentParser(description=__doc__, formatter_class=RawDescriptionHelpFormatter)
    commands = p.add_subparsers(dest='command', required=True)
    c = commands.add_parser('send')
    c.add_argument('--seconds', type=float, default=18.)
    c.add_argument('--mhz', type=float, default=2437.)
    c.add_argument('--port', type=int, default=7921)
    c = commands.add_parser('read')
    c.add_argument('file')
    c.add_argument('--rate', type=float, default=8e6)
    a = p.parse_args()
    if a.command == 'send':
        send(a.seconds, a.mhz, a.port)
    else:
        read(a.file, a.rate)
