#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 the mt7921-iq-tx contributors
# SPDX-License-Identifier: MIT
"""Draws the figures of the documentation from the tables in this folder, each for a light and a dark page.

    python3 data/draw.py                 # all of them, into docs/images
    python3 data/draw.py band starts     # some of them

Needs Matplotlib. README.md in this folder says where the numbers come from."""
import csv
from pathlib import Path
import sys

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
IMAGES = HERE.parent / 'docs' / 'images'
THEMES = {
    'light': {'surface': '#ffffff', 'text': '#1f2328', 'quiet': '#59636e', 'line': '#d1d9e0',
              'first': '#257de0', 'second': '#c8501b', 'filler': '#a3adb8', 'map': 'magma'},
    'dark': {'surface': '#0d1117', 'text': '#f0f6fc', 'quiet': '#9198a1', 'line': '#3d444d',
             'first': '#338ced', 'second': '#e76624', 'filler': '#656d76', 'map': 'magma'}}


def table(name):
    """The columns of a table, as numbers where they are numbers."""
    with open(HERE / name, newline='') as file:
        rows = list(csv.DictReader(file))
    columns = {key: [row[key] for row in rows] for key in rows[0]}
    for key, values in columns.items():
        try:
            columns[key] = np.array(values, float)
        except ValueError:
            columns[key] = np.array(values)
    return columns


def page(t, height, columns=1, **more):
    plt.rcParams.update({
        'font.size': 10, 'axes.titlesize': 11, 'axes.labelsize': 10, 'legend.fontsize': 10, 'xtick.labelsize': 9, 'ytick.labelsize': 9,
        'axes.titlelocation': 'left', 'axes.titlepad': 10, 'axes.spines.top': False, 'axes.spines.right': False, 'axes.axisbelow': True,
        'legend.framealpha': 1, 'legend.edgecolor': 'none', 'legend.facecolor': t['surface'], 'savefig.dpi': 200,
        'text.color': t['text'], 'axes.labelcolor': t['text'], 'axes.titlecolor': t['text'],
        'axes.edgecolor': t['quiet'], 'xtick.color': t['quiet'], 'ytick.color': t['quiet'], 'xtick.labelcolor': t['quiet'], 'ytick.labelcolor': t['quiet'],
        'figure.facecolor': t['surface'], 'axes.facecolor': t['surface'], 'savefig.facecolor': t['surface'], 'grid.color': t['line'], 'grid.linewidth': .6})
    return plt.subplots(1, columns, figsize=(9, height), layout='constrained', squeeze=False, **more)


def band(t):
    """The spectrum of 21 signals in one Wi-Fi channel, as received."""
    got, signals = table('band-spectrum.csv'), table('band-signals.csv')
    x, y = got['offset_mhz'], got['received_db']
    fig, ((ax,),) = page(t, 4.9)
    inside = np.zeros(len(x), bool)
    for middle, width in zip(signals['middle_mhz'], signals['width_mhz']):
        inside |= abs(x - middle) <= width / 2
    near = inside | np.roll(inside, 1) | np.roll(inside, -1)
    bottom, step = -33, 4.3
    ax.plot(x, np.where(near, y, np.nan), color=t['first'], lw=1.1, label='the 21 signals')
    ax.plot(x, np.where(~inside, y, np.nan), color=t['filler'], lw=.8, zorder=1.9, label='what the frame adds between them')
    ax.fill_between(x, bottom, np.where(near, y, np.nan), color=t['first'], alpha=.16, lw=0)
    ax.plot(x, got['receiver_noise_db'], color=t['filler'], lw=.8, ls=(0, (1.5, 1.5)), label='noise of the receiver')

    def flag(middle, words, level, side):
        """A line from the signal up to its name. Names to the left rise to the right and the other way round, so that no line crosses a name."""
        top = y[abs(x - middle) < .15].max() + 1
        height = 14.5 + step * level
        ax.plot([middle, middle], [top, height - (.7 if side == 'center' else -2.4)], color=t['quiet'], lw=.7)
        ax.text(middle + {'left': .08, 'right': -.08, 'center': 0}[side], height, words, ha=side, va='bottom', color=t['text'])

    def bracket(first, last, words):
        at = 13.2
        ax.plot([first, first, last, last], [at - 1.2, at, at, at - 1.2], color=t['quiet'], lw=.7)
        ax.text((first + last) / 2, 14.5, words, ha='center', va='bottom', color=t['text'])

    bracket(-8.65, -5.35, '2 × Bluetooth LE')
    for level, (middle, words) in enumerate(((-4.8, 'FM radio'), (-4.2, 'QPSK'), (-3.33, 'LoRa'), (-2.36, '4G cell')), 1):
        flag(middle, words, level, 'right')
    for level, (middle, words) in enumerate(((-.58, 'thermometer'), (-.86, 'LoRa'), (-1.13, 'pager'), (-1.32, 'Morse code'), (-1.54, 'LoRa')), 1):
        flag(middle, words, level, 'left')
    bracket(-.39, 1.63, '6 × FM radio')
    for middle, words in ((2.735, 'DAB'), (4.2, 'LoRa'), (5.95, 'satellite TV'), (8, 'Zigbee')):
        flag(middle, words, 0, 'center')
    ax.set(xlim=(-10.05, 10.05), ylim=(bottom, 41), xticks=range(-10, 11, 2), yticks=range(-30, 11, 10),
           xlabel='MHz from the middle of the channel at 2442 MHz',
           title='21 signals of eleven kinds in one Wi-Fi channel, as received')
    ax.set_ylabel('Power density (dB)', y=.29)
    ax.spines['left'].set_bounds(bottom, 10)
    ax.legend(loc='upper right', bbox_to_anchor=(1, 1.02), handlelength=1.6)
    return fig


def starts(t):
    """The noise beside the signal in 72 short starts against the moment of the arm write."""
    got = table('starts.csv')
    fig, (axes,) = page(t, 3.7, 2, sharey=True)
    for ax, loads, words in zip(axes, ((1, 3, 4), (2, 5, 6)), ('Three loads: four of the moments are noisy', 'Three other loads: all moments are clean')):
        for moment in range(8):
            here = np.isin(got['load'], loads) & (got['moment'] == moment)
            noise = got['noise_db'][here]
            at = moment + (np.arange(len(noise)) - (len(noise) - 1) / 2) * .11
            for noisy, mark, colour in ((True, '^', t['second']), (False, 'o', t['first'])):
                these = (noise > -31) == noisy
                ax.plot(at[these], noise[these], mark, color=colour, ms=5.5, mew=.6, mec=t['surface'])
        ax.axvspan(3.5, 4.5, color=t['line'], alpha=.45, lw=0, zorder=0)
        ax.set(xlim=(-.6, 7.6), ylim=(-39, -23), xticks=range(8), yticks=range(-38, -23, 4), title=words, xlabel='Moment of the write (CPU cycles, modulo 8)')
        ax.grid(axis='y')
    axes[0].set_ylabel('Noise beside the signal (dB)')
    axes[0].text(6.5, -26.5, 'noisy', ha='center', va='center', color=t['text'])
    axes[0].text(2.5, -35.6, 'clean', ha='center', va='center', color=t['text'])
    axes[1].text(4, -28, 'moment 4\nis the\ndefault', ha='center', va='center', color=t['text'])
    return fig


def ports(t):
    """Level and phase from one port to the other, measured twice."""
    got = table('ports.csv')
    fig, (axes,) = page(t, 3.6, 2)
    one = got['pass'] == 1
    slope, start = np.polyfit(got['mhz'][one], got['phase_deg'][one], 1)
    for ax, y, words, label in ((axes[0], got['level_db'], 'Level', 'dB against the first point'),
                                (axes[1], got['phase_deg'] - slope * got['mhz'] - start, f'Phase, without a delay of {-slope / .36:.2f} ns', 'Degrees')):
        for number, mark, colour, name in ((1, 'o', t['first'], 'first pass'), (2, 's', t['second'], 'second pass')):
            these = got['pass'] == number
            full = {'mfc': colour, 'ms': 4.5} if number == 1 else {'mfc': 'none', 'ms': 7}
            ax.plot(got['mhz'][these], y[these], mark, color=colour, mew=1.2, label=name, **full)
        ax.set(title=words, xlabel='MHz', ylabel=label, xticks=range(2400, 2481, 20), xlim=(2398, 2486))
        ax.grid(axis='y')
    axes[0].set(ylim=(-4.4, .5), yticks=range(-4, 1))
    axes[1].set(ylim=(-3.2, 3.2), yticks=range(-3, 4))
    axes[0].legend(loc='upper right', handletextpad=.3)
    return fig


def channels(t):
    """One lap of 40 Bluetooth packets on 40 channels: time downwards, each of the four plays 20 MHz wide."""
    image = plt.imread(HERE / 'channels.png')
    level = (image if image.ndim == 2 else image[..., 0]) * 255 / 4 - 63.75
    fig, (axes,) = page(t, 4.6, 4, sharey=True)
    wide = level.shape[1] // 4
    for k, ax in enumerate(axes):
        left = 2401 + 20 * k
        seen = ax.imshow(level[:, wide * k + 2:wide * (k + 1) - 2], aspect='auto', extent=(left + .15, left + 19.75, 3.84, 0),
                         cmap=t['map'], vmin=-45, vmax=0, interpolation='nearest')
        ax.set(xticks=range(left + 1, left + 20, 6), yticks=(0, 1, 2, 3))
        ax.spines[:].set_visible(False)
        ax.tick_params(length=2.5)
    axes[0].set(ylabel='Time (ms)')
    fig.suptitle('Bluetooth LE packets on all 40 channels, while the oscillator stays at 2441 MHz', x=.045, ha='left', size=11, color=t['text'])
    fig.supxlabel('MHz', size=10, color=t['text'])
    bar = fig.colorbar(seen, ax=axes, pad=.012, aspect=28, ticks=(-40, -30, -20, -10, 0))
    bar.outline.set_visible(False)
    bar.set_label('dB below the strongest')
    return fig


FIGURES = {'band': band, 'starts': starts, 'ports': ports, 'channels': channels}


def main(names):
    IMAGES.mkdir(exist_ok=True)
    for name in names or FIGURES:
        for theme, colours in THEMES.items():
            fig, path = FIGURES[name](colours), IMAGES / f'{name}-{theme}.png'
            fig.savefig(path)
            plt.close(fig)
            Image.open(path).convert('RGB').quantize(256, dither=Image.Dither.NONE).save(path, optimize=True)       # a third of the size


if __name__ == '__main__':
    main(sys.argv[1:])
